# -*- coding: utf-8 -*-
"""사내 문서 벡터 검색: 질문 → KURE-v3 질문 벡터 → 팀 DB chunk 표(pgvector)에서 코사인 거리 순.

    from knowledge.retrieval import search_chunks, search_for_principal
    hits = await search_for_principal(session, "연체되면 언제 알려줘야 해?", principal, embedder=embedder, k=5)

권한(사용자가 볼 수 있는 청크만) — tools/read_doc.can_read_chunk 와 같은 규칙, DB 값 이름에 맞춤:
  - 보안등급: 사용자 security_grade ≥ 청크 security_grade
  - 공개 범위: scope = 'company' 이면 누구나, 'dept' 이면 owner_dept_id = 사용자 dept_id (하네스 can_read_chunk 와 같은 값)
  - 에이전트 고정 문서: doc_ids 를 주면 그 문서 안에서만 (검색 범위 = 고정 문서 ∩ 볼 수 있는 문서)
  - 개인 문서(scope 'personal'): 실행자가 볼 수 있는 것만 (personal = 그 조건 SQL, app/services/attachments.knowledge_docs:
    내가 '내 문서'에 올린 것 + 나에게 공유가 열린 것). 고정했으면 고정한 것 안에서, 고정하지 않았으면 사내 문서와 함께 찾는다.
문서 상태: 현재 버전(doc_version.is_current) · 처리 끝남(status = 'ready') · 문서 사용 중(doc.status = 'active')만.

pgvector HNSW 는 거리 순으로 후보를 뽑은 뒤 WHERE 조건을 거르므로, 권한 조건이 많이 걸러내면 결과가 k개보다 적을 수 있다.
그래서 pgvector 0.8 의 반복 탐색(hnsw.iterative_scan = strict_order)을 이 트랜잭션에서만 켠다(SET LOCAL).

하이브리드 검색(hybrid_search): 벡터 순위 + 낱말(BM25) 순위를 RRF 로 합친다 (knowledge.keyword).
낱말 색인은 서버 메모리에 두고, 청크가 바뀌면(개수·최대 id·사용 중인 청크 수) 다시 만든다.
낱말 후보도 같은 권한 조건 SQL 을 거쳐서만 결과에 들어간다. 점수(score)는 두 방식 모두 코사인 점수.
"""
from __future__ import annotations

import asyncio
import re
from collections.abc import Iterable
from typing import NamedTuple

from sqlalchemy import and_, case, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from core.safeguard import hide_flagged
from db.models import Chunk, Doc, DocVersion
from knowledge.keyword import KeywordIndex, rrf


class Access(NamedTuple):
    """사용자가 문서를 볼 수 있는지 정하는 속성 (Principal.attributes 에서)."""
    dept_id: int | None
    security_grade: int
    dept_ids: tuple[int, ...] = ()
    dept_grades: tuple[tuple[int, int], ...] = ()


def _scope(model, *, dept_id: int | None, dept_ids: Iterable[int] = ()):
    allowed = [model.scope == "company"]
    ids = tuple(dict.fromkeys(([dept_id] if dept_id is not None else []) + list(dept_ids)))
    if ids:
        allowed.append(and_(model.scope == "dept", model.owner_dept_id.in_(ids)))
    return or_(*allowed)


def _live() -> list:
    """사용 중인 사내 문서: 현재 버전 · 처리 끝남 · 문서 사용 중. 채팅 첨부(personal)는 app/services/attachments.py 로만 읽는다."""
    return [Doc.scope != "personal", DocVersion.is_current.is_(True), DocVersion.status == "ready", Doc.status == "active"]


def _department_grade_conditions(model, *, dept_id: int | None, security_grade: int,
                                 dept_ids: Iterable[int] = (), dept_grades: Iterable[tuple[int, int]] = ()):
    ids = tuple(dict.fromkeys(([dept_id] if dept_id is not None else []) + list(dept_ids)))
    grades = dict(dept_grades)
    return [and_(model.scope == "dept", model.owner_dept_id == value,
                 model.security_grade <= grades.get(value, security_grade)) for value in ids]


def _company(*, dept_id: int | None, security_grade: int, dept_ids: Iterable[int] = (),
             dept_grades: Iterable[tuple[int, int]] = ()):
    allowed = [and_(Doc.scope == "company", Doc.security_grade <= security_grade)]
    allowed.extend(_department_grade_conditions(Doc, dept_id=dept_id, security_grade=security_grade,
                                                dept_ids=dept_ids, dept_grades=dept_grades))
    return and_(*_live(), or_(*allowed))


def _personal(personal):
    """실행자가 볼 수 있는 개인 문서의 지금 버전 (볼 수 있는지는 personal 조건이, 등급은 공유 판단이 정한다)."""
    return and_(personal, DocVersion.is_current.is_(True), DocVersion.status == "ready")


def doc_conditions(*, dept_id: int | None, security_grade: int,
                   doc_ids: Iterable[int] | None = None, personal=None, dept_ids: Iterable[int] = (),
                   dept_grades: Iterable[tuple[int, int]] = ()) -> list:
    """사용자가 볼 수 있는 문서 조건 (권한 + 문서 상태). doc_ids 를 주면 그 문서 안에서만.
    personal(개인 문서 조건)을 주면 그 개인 문서도 넣는다."""
    allowed = _company(dept_id=dept_id, security_grade=security_grade, dept_ids=dept_ids, dept_grades=dept_grades)
    if personal is not None:
        allowed = or_(allowed, _personal(personal))
    return [allowed, *([Doc.id.in_(list(doc_ids))] if doc_ids is not None else [])]


def readable_conditions(*, dept_id: int | None, security_grade: int,
                        doc_ids: Iterable[int] | None = None, personal=None, dept_ids: Iterable[int] = (),
                        dept_grades: Iterable[tuple[int, int]] = ()) -> list:
    """사용자가 볼 수 있는 청크 조건 (권한 + 문서 상태). 검색과 원문 열람이 같은 조건을 쓴다."""
    chunk_scopes = [and_(Chunk.scope == "company", Chunk.security_grade <= security_grade)]
    chunk_scopes.extend(_department_grade_conditions(Chunk, dept_id=dept_id, security_grade=security_grade,
                                                     dept_ids=dept_ids, dept_grades=dept_grades))
    allowed = and_(_company(dept_id=dept_id, security_grade=security_grade, dept_ids=dept_ids,
                            dept_grades=dept_grades), or_(*chunk_scopes))
    if personal is not None:
        allowed = or_(allowed, _personal(personal))
    return [allowed, *([Doc.id.in_(list(doc_ids))] if doc_ids is not None else []),
            *([Chunk.flagged.is_(None)] if hide_flagged() else [])]  # 적재 때 지시문 판정에 걸린 청크 (core/safeguard.py)


def plain_name(text: str) -> str:
    """이름 견주기용: 띄어쓰기·기호를 빼고 소문자로."""
    return re.sub(r"[^0-9a-z가-힣]", "", text.casefold())


async def has_document(session: AsyncSession, name: str, **scope) -> bool:
    """볼 수 있는 문서(doc_conditions 와 같은 조건) 가운데 이 이름으로 부를 만한 문서가 있는지.
    줄여 부른 이름(여비규정 → 여비지급규정)과 뒤에 말을 붙인 이름(여비지급규정 별표)도 같은 문서로 본다."""
    asked = plain_name(name)
    if not asked:
        return False
    title = func.regexp_replace(func.lower(Doc.title), "[^0-9a-z가-힣]", "", "g")
    query = (select(Doc.id).join(DocVersion, DocVersion.doc_id == Doc.id)
             .where(*doc_conditions(**scope), title != "",
                    or_(title.like(f"%{'%'.join(asked)}%"), func.strpos(asked, title) > 0)).limit(1))
    return (await session.scalar(query)) is not None


def _base_select(*extra):
    return (select(Chunk.id, Chunk.doc_version_id, Chunk.chunk_index, Chunk.page, Chunk.content, Chunk.heading_path,
                   Doc.id.label("doc_id"), Doc.title, Doc.scope, DocVersion.file_name, *extra)
            .join(DocVersion, Chunk.doc_version_id == DocVersion.id)
            .join(Doc, DocVersion.doc_id == Doc.id))


def build_query(qvec: list[float], *, dept_id: int | None, security_grade: int, k: int,
                doc_ids: Iterable[int] | None = None, personal=None, dept_ids: Iterable[int] = (),
                dept_grades: Iterable[tuple[int, int]] = ()):
    """검색 SQL (권한·문서 상태 조건 포함). 테스트에서 SQL 모양을 확인할 수 있게 따로 둔다."""
    dist = Chunk.embedding.cosine_distance(qvec).label("distance")
    conditions = readable_conditions(dept_id=dept_id, security_grade=security_grade, doc_ids=doc_ids,
                                     personal=personal, dept_ids=dept_ids, dept_grades=dept_grades)
    return (_base_select(dist)
            .where(Chunk.embedding.is_not(None), *conditions)
            .order_by(dist)
            .limit(k))


def _row(r, score: float | None = None) -> dict:
    out = {"chunk_id": r["id"], "doc_id": r["doc_id"], "doc_version_id": r["doc_version_id"], "title": r["title"],
           "file_name": r["file_name"], "scope": r["scope"], "chunk_index": r["chunk_index"], "page": r["page"],
           "heading_path": list(r["heading_path"] or []), "content": r["content"]}
    if score is not None:
        out["score"] = score
    return out


async def search_chunks(session: AsyncSession, query: str | list[float], *, dept_id: int | None, security_grade: int,
                        k: int = 5, embedder=None, iterative_scan: bool = True,
                        doc_ids: Iterable[int] | None = None, personal=None, dept_ids: Iterable[int] = (),
                        dept_grades: Iterable[tuple[int, int]] = ()) -> list[dict]:
    """질문(글 또는 이미 만든 벡터) → 볼 수 있는 청크 상위 k개. score = 1 - 코사인 거리.
    doc_ids: 에이전트에 고정한 문서 (None 이면 볼 수 있는 문서 전체). personal: 실행자가 볼 수 있는 개인 문서 조건."""
    if isinstance(query, str):
        if embedder is None:
            raise ValueError("질문이 글이면 embedder 가 필요함 (KureEmbedder)")
        qvec = embedder.embed_query(query)
    else:
        qvec = list(query)
    if iterative_scan:
        await session.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
    query_sql = build_query(qvec, dept_id=dept_id, security_grade=security_grade, k=k, doc_ids=doc_ids,
                            personal=personal, dept_ids=dept_ids, dept_grades=dept_grades)
    rows = (await session.execute(query_sql)).mappings().all()
    return [_row(r, 1.0 - float(r["distance"])) for r in rows]


VECTOR_POOL = 50    # 합치기 전 벡터 후보 수
KEYWORD_POOL = 50   # 합치기 전 낱말 후보 수 (권한 거르기 전이라 넉넉히)
# 낱말 순위의 무게 (벡터 = 1). 2026-12-04(문서 10개, 34문항)에는 1.0 이 1등 적중이 가장 높았다.
# 2026-12-09 문서 51개로 늘어난 뒤 다시 잼 (검색만, 정답이 상위 5개 안 / 1위, 1.0 → 0):
#   holdout 39: 37/28 → 39/35 · more 100: 100/84 → 100/90 · variants 28: 25/19 → 27/19 · 바꿔 쓴 base 23: 23/18 → 23/21.
#   낱말 순위가 "서류를 받는다" 같은 흔한 말이 겹치는 다른 조항을 올려 정답을 밀어냈다 (H06 양도 서류 → 외화예금 개설 서류).
#   0.5·0.3 은 그 사이. 0 에서 잃은 것은 "예금규정 제37조가 뭐야?" 같은 조 번호 질문 2개뿐이라,
#   그 경우와 드문 낱말은 순위와 따로 후보에 꼭 넣는다 (아래 guaranteed). 낱말 색인은 그 두 가지에만 쓴다.
KEYWORD_WEIGHT = 0.0


class _KeywordCache:
    """낱말 색인을 한 번 만들어 두고, 청크가 바뀌었을 때만 다시 만든다 (프로세스마다 하나)."""

    def __init__(self) -> None:
        self.key: tuple | None = None
        self.index: KeywordIndex | None = None
        self._lock: asyncio.Lock | None = None

    async def get(self, session: AsyncSession) -> KeywordIndex:
        live = case((and_(*_live()), 1), else_=0)
        key = tuple((await session.execute(
            select(func.count(Chunk.id), func.max(Chunk.id), func.coalesce(func.sum(live), 0))
            .select_from(Chunk).join(DocVersion, Chunk.doc_version_id == DocVersion.id)
            .join(Doc, DocVersion.doc_id == Doc.id))).one())
        if self.index is not None and key == self.key:
            return self.index
        self._lock = self._lock or asyncio.Lock()
        async with self._lock:
            if self.index is None or key != self.key:
                rows = (await session.execute(_base_select().where(*_live()))).mappings().all()
                self.index = KeywordIndex((r["id"], r["doc_id"], index_text(r), r["title"] or "", r["heading_path"] or [])
                                          for r in rows)
                self.key = key
        return self.index


keyword_cache = _KeywordCache()


def index_text(row) -> str:
    """낱말 색인에 넣는 글: 문서 제목 + 장·조 경로 + 본문 ("여신규정 제14조" 처럼 묻는 질문도 맞게)."""
    return "\n".join([row["title"] or "", " ".join(row["heading_path"] or []), row["content"] or ""])


async def hybrid_search(session: AsyncSession, query: str, qvec: list[float], *, dept_id: int | None,
                        security_grade: int, k: int = 5, iterative_scan: bool = True,
                        doc_ids: Iterable[int] | None = None, personal=None, dept_ids: Iterable[int] = (),
                        dept_grades: Iterable[tuple[int, int]] = ()) -> list[dict]:
    """벡터 순위와 낱말 순위를 합친 상위 k개. 낱말 색인은 사내 문서만 담는다 (개인 문서는 벡터 순위로만). 결과 모양·권한 조건·score(코사인)는 search_chunks 와 같다."""
    doc_ids = list(doc_ids) if doc_ids is not None else None
    vector_rows = await search_chunks(session, qvec, dept_id=dept_id, security_grade=security_grade,
                                      k=max(k, VECTOR_POOL), iterative_scan=iterative_scan, doc_ids=doc_ids,
                                      personal=personal, dept_ids=dept_ids, dept_grades=dept_grades)
    index = await keyword_cache.get(session)
    # 무게가 0 이면 낱말 순위는 합쳐도 영향이 없으니 찾지 않는다 (낱말로만 찾은 청크를 DB 에서 다시 읽는 일도 줄어든다)
    keyword_ids = ([chunk_id for chunk_id, _ in index.search(query, KEYWORD_POOL, doc_ids=doc_ids)]
                   if KEYWORD_WEIGHT else [])
    # 순위와 따로 다루는 청크: 문서 이름 + 조 번호로 콕 집어 물은 그 조(맨 앞에 둔다), 드문 낱말이 글자 그대로 든 청크(상위 k 안에 넣는다)
    article_ids = index.article_exact(query, doc_ids=doc_ids)
    rare_ids = index.rare_exact(query, doc_ids=doc_ids)
    guaranteed = list(dict.fromkeys(article_ids + rare_ids))
    keyword_ids += [c for c in guaranteed if c not in keyword_ids]
    by_id = {r["chunk_id"]: r for r in vector_rows}
    missing = [c for c in keyword_ids if c not in by_id]
    if missing:   # 낱말로만 찾은 청크: 같은 권한 조건으로 다시 읽고 코사인 점수도 붙인다
        dist = Chunk.embedding.cosine_distance(qvec).label("distance")
        conditions = readable_conditions(dept_id=dept_id, security_grade=security_grade, doc_ids=doc_ids,
                                         personal=personal, dept_ids=dept_ids, dept_grades=dept_grades)
        rows = (await session.execute(_base_select(dist).where(Chunk.id.in_(missing), *conditions))).mappings().all()
        for r in rows:
            by_id[r["id"]] = _row(r, 1.0 - float(r["distance"]) if r["distance"] is not None else 0.0)
    readable_keywords = [c for c in keyword_ids if c in by_id]
    fused = rrf([r["chunk_id"] for r in vector_rows], readable_keywords, weights=[1.0, KEYWORD_WEIGHT])
    # 조 번호로 콕 집은 조는 맨 앞에 둔다 (2026-12-09 E06 "예금규정 제37조가 뭐야?": 후보 5위에 넣기만 했더니
    # 근거를 고르는 LLM 이 2위의 「입출금이자유로운예금규정」 제37조(삭제)를 골랐다). 사용자가 조항을 직접 말한 경우라 1위가 맞다.
    lead = [c for c in article_ids if c in by_id][:k]   # 권한으로 못 보는 청크는 빼고
    top = (lead + [c for c in fused if c not in lead])[:k]
    # 드문 낱말 청크가 상위 k 밖이면 뒤에서부터 자리를 내준다 (순위는 그대로 두고 후보에 드는 것만 보장).
    # 맨 앞에 올리면 그 낱말이 든 다른 조항이 정답을 밀어내 1등 적중이 떨어졌다 (2026-12-09 more 84% → 74%)
    outside = [c for c in rare_ids if c in by_id and c not in top][: max(k - len(lead) - 1, 0)]
    if outside:
        top = top[: k - len(outside)] + outside
    return [by_id[c] for c in top]


async def search_for_principal(session: AsyncSession, query: str, principal, **kw) -> list[dict]:
    """contracts.permission.Principal 의 attributes(dept_id, security_grade)로 검색. 등급이 없으면 아무것도 안 보여 줌."""
    access = principal_access(principal)
    if access is None:
        return []
    return await search_chunks(session, query, **access._asdict(), **kw)


async def get_chunk(session: AsyncSession, chunk_id: int, *, dept_id: int | None, security_grade: int,
                    doc_ids: Iterable[int] | None = None, personal=None, dept_ids: Iterable[int] = (),
                    dept_grades: Iterable[tuple[int, int]] = ()) -> dict | None:
    """청크 하나를 같은 권한 조건으로 읽는다. 없거나 볼 수 없으면 None (둘을 구분하지 않음)."""
    conditions = readable_conditions(dept_id=dept_id, security_grade=security_grade, doc_ids=doc_ids,
                                     personal=personal, dept_ids=dept_ids, dept_grades=dept_grades)
    q = _base_select().where(Chunk.id == chunk_id, *conditions)
    r = (await session.execute(q)).mappings().first()
    return _row(r) if r is not None else None


def principal_access(principal) -> Access | None:
    """Principal.attributes → Access(dept_id, security_grade). 등급이 정수가 아니면 None (아무것도 못 봄)."""
    grade = principal.attributes.get("security_grade")
    dept = principal.attributes.get("dept_id")
    if type(grade) is not int:
        return None
    dept_ids = principal.attributes.get("dept_ids", ())
    if not isinstance(dept_ids, (tuple, list)):
        dept_ids = ()
    dept_grades = principal.attributes.get("dept_grades", {})
    if not isinstance(dept_grades, dict):
        dept_grades = {}
    return Access(dept if type(dept) is int else None, grade,
                  tuple(value for value in dept_ids if type(value) is int),
                  tuple((key, value) for key, value in dept_grades.items()
                        if type(key) is int and type(value) is int and 1 <= value <= 5))
