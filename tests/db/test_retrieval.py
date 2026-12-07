"""벡터 검색(knowledge.retrieval) 확인.

- SQL 모양 테스트: DB 없이 항상 돈다 (권한·문서 상태 조건이 빠지지 않았는지).
- 실제 DB 테스트: .env 의 DATABASE_URL + 마이그레이션 끝난 DB 일 때만. 트랜잭션 안에서 하고 되돌린다.
임베딩은 가짜(test_indexer 의 FakeEmbedder), 가상 글만 쓴다.
"""

from __future__ import annotations

import json

from types import SimpleNamespace

from sqlalchemy import text
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import EMBEDDING_DIM
from knowledge.ingestion.indexer import index_doc_version
from knowledge.retrieval import build_query, search_for_principal
from tests.db.test_indexer import COUNT, FakeEmbedder, parsed_law
from tests.db.test_schema import _user, conn  # noqa: F401


def _sql(**kw) -> str:
    q = build_query([0.0] * EMBEDDING_DIM, **kw)
    return str(q.compile(dialect=postgresql.dialect()))


def test_query_has_permission_and_status_filters():
    s = _sql(dept_id=7, security_grade=3, k=5)
    for part in ("chunk.security_grade <=", "chunk.scope =", "chunk.owner_dept_id =", "doc_version.is_current IS true",
                 "doc_version.status =", "doc.status =", "<=>", "LIMIT"):
        assert part in s, part


def test_job_and_pinned_docs_in_query():
    s = _sql(dept_id=7, security_grade=3, k=5, job="여신", doc_ids=[11, 12])
    assert "doc.domain =" in s and "doc.id IN" in s
    assert "doc.domain" not in _sql(dept_id=7, security_grade=3, k=5)  # 직무 없으면 직무 한정 문서 조건도 없다


def test_principal_access_ignores_unknown_job():
    from knowledge.retrieval import principal_access
    p = SimpleNamespace(attributes={"dept_id": 1, "security_grade": 2, "job": "여신"})
    assert principal_access(p).job == "여신"
    p.attributes["job"] = "모르는 직무"
    assert principal_access(p).job is None


def test_no_dept_means_company_only():
    s = _sql(dept_id=None, security_grade=3, k=5)
    assert "chunk.owner_dept_id" not in s and "chunk.scope =" in s


async def test_principal_without_grade_sees_nothing():
    p = SimpleNamespace(attributes={"dept_id": 1})
    assert await search_for_principal(None, "아무거나", p, embedder=FakeEmbedder()) == []


class QueryEmbedder(FakeEmbedder):
    def embed_query(self, t):
        return self.embed_docs([t])[0]


async def _doc(conn, uid, dept, scope, grade, current=True):  # noqa: F811
    doc_id = await conn.scalar(text(
        "INSERT INTO doc (owner_user_id, owner_dept_id, title, category, scope, security_grade) "
        "VALUES (:u, :d, '가상 규정', '내규', :s, :g) RETURNING id"), {"u": uid, "d": dept, "s": scope, "g": grade})
    return await conn.scalar(text(
        "INSERT INTO doc_version (doc_id, version, is_current, file_name, mime_type, storage_path, sha256) "
        "VALUES (:d, 1, :c, '가상.hwpx', 'application/hwp+zip', 'docs/가상.hwpx', :h) RETURNING id"),
        {"d": doc_id, "c": current, "h": "0" * 64})


async def test_search_respects_permissions_in_real_db(conn):  # noqa: F811
    uid = await _user(conn)
    dept = await conn.scalar(text("SELECT dept_id FROM users WHERE id = :u"), {"u": uid})
    other = await conn.scalar(text("INSERT INTO dept (name) VALUES ('다른 부서') RETURNING id"))
    emb = QueryEmbedder()
    async with AsyncSession(bind=conn, join_transaction_mode="create_savepoint") as session:
        mine = await _doc(conn, uid, dept, "dept", 2)          # 내 부서 문서
        theirs = await _doc(conn, uid, other, "dept", 2)       # 다른 부서 문서 → 안 보여야 함
        secret = await _doc(conn, uid, dept, "company", 5)     # 등급 5 → 등급 2 사용자에게 안 보여야 함
        old = await _doc(conn, uid, dept, "company", 1, current=False)   # 옛 버전 → 안 보여야 함
        for v in (mine, theirs, secret, old):
            await index_doc_version(session, v, parsed_law(), embedder=emb, count_tokens=COUNT)
        # 청크 벡터는 content 가 아니라 embed_text("문서 > 장 > 조" + 본문)로 만든다 → 저장된 벡터 그대로 질문으로 쓴다
        tid, tvec = (await session.execute(text("SELECT id, embedding FROM chunk WHERE doc_version_id = :v "
                                                "ORDER BY chunk_index LIMIT 1"), {"v": mine})).one()
        p = SimpleNamespace(attributes={"dept_id": dept, "security_grade": 2})
        hits = await search_for_principal(session, json.loads(tvec), p, k=50)   # 글자 '[…]' 로 옴
        made = {mine, theirs, secret, old}                     # DB 에 이미 등록된 다른 문서는 빼고 본다
        assert hits and {h["doc_version_id"] for h in hits} & made == {mine}
        assert hits[0]["chunk_id"] == tid and hits[0]["score"] > 0.99      # 같은 청크가 1등 (halfvec 오차 감안)


def _parsed_with(word: str) -> dict:
    el = lambda t, s: {"type": t, "text": s, "page": 1, "pages": [1], "bbox": None, "heading_path": []}  # noqa: E731
    return {"status": "ok", "file_name": "가상_서식규정.hwpx",
            "elements": [el("title", "가상 서식규정"), el("text", f"제1조(서식) 상속 때에는 {word}를 받는다."),
                         el("text", "제2조(보관) 받은 서류는 5년 동안 보관한다.")]}


async def test_hybrid_search_finds_exact_word_within_permissions(conn):  # noqa: F811
    """하이브리드 검색: 낱말이 정확히 맞는 청크를 찾되, 권한 밖 문서의 같은 낱말은 내보내지 않는다."""
    from knowledge.retrieval import hybrid_search

    word = "가상검인조서칠칠"   # 다른 문서에 없는 말
    uid = await _user(conn)
    dept = await conn.scalar(text("SELECT dept_id FROM users WHERE id = :u"), {"u": uid})
    other = await conn.scalar(text("INSERT INTO dept (name) VALUES ('다른 부서') RETURNING id"))
    emb = QueryEmbedder()
    async with AsyncSession(bind=conn, join_transaction_mode="create_savepoint") as session:
        mine = await _doc(conn, uid, dept, "dept", 2)
        theirs = await _doc(conn, uid, other, "dept", 2)       # 다른 부서 → 낱말이 맞아도 안 보여야 함
        for v in (mine, theirs):
            await index_doc_version(session, v, _parsed_with(word), embedder=emb, count_tokens=COUNT)
        question = f"{word}는 언제 받아?"
        hits = await hybrid_search(session, question, emb.embed_query(question), dept_id=dept, security_grade=2, k=5)
        # 가짜 벡터는 뜻과 무관해 벡터 순위로는 못 찾는다 → 5위 안에 든 것은 낱말 순위 덕분
        assert any(word in h["content"] and h["doc_version_id"] == mine for h in hits)
        assert theirs not in {h["doc_version_id"] for h in hits}
        assert all(isinstance(h["score"], float) for h in hits)
