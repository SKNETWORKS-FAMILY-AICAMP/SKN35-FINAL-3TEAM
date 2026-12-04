# -*- coding: utf-8 -*-
"""사내 문서 벡터 검색: 질문 → KURE-v3 질문 벡터 → 팀 DB chunk 표(pgvector)에서 코사인 거리 순.

    from knowledge.retrieval import search_chunks, search_for_principal
    hits = await search_for_principal(session, "연체되면 언제 알려줘야 해?", principal, embedder=embedder, k=5)

권한(사용자가 볼 수 있는 청크만) — tools/read_doc.can_read_chunk 와 같은 규칙, DB 값 이름에 맞춤:
  - 보안등급: 사용자 security_grade ≥ 청크 security_grade
  - 공개 범위: scope = 'company' 이면 누구나, 'dept' 이면 owner_dept_id = 사용자 dept_id (하네스 can_read_chunk 와 같은 값),
    'job' 이면 문서 업무 분류(doc.domain) = 사용자 직무(job) (0024, 2026-12-03 문서 중심 권한)
  - 에이전트 고정 문서: doc_ids 를 주면 그 문서 안에서만 (검색 범위 = 고정 문서 ∩ 볼 수 있는 문서)
문서 상태: 현재 버전(doc_version.is_current) · 처리 끝남(status = 'ready') · 문서 사용 중(doc.status = 'active')만.

pgvector HNSW 는 거리 순으로 후보를 뽑은 뒤 WHERE 조건을 거르므로, 권한 조건이 많이 걸러내면 결과가 k개보다 적을 수 있다.
그래서 pgvector 0.8 의 반복 탐색(hnsw.iterative_scan = strict_order)을 이 트랜잭션에서만 켠다(SET LOCAL).
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import NamedTuple

from sqlalchemy import and_, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import Chunk, Doc, DocVersion

JOBS = ("여신", "수신", "외환", "준법", "감사", "경영지원")  # 직무 (2026-12-03 팀 결정, 마이그레이션 0024 와 같게)


class Access(NamedTuple):
    """사용자가 문서를 볼 수 있는지 정하는 속성 (Principal.attributes 에서)."""
    dept_id: int | None
    security_grade: int
    job: str | None = None


def _scope(model, *, dept_id: int | None, job: str | None):
    allowed = [model.scope == "company"]
    if dept_id is not None:
        allowed.append(and_(model.scope == "dept", model.owner_dept_id == dept_id))
    if job is not None:
        allowed.append(and_(model.scope == "job", Doc.domain == job))
    return or_(*allowed)


def doc_conditions(*, dept_id: int | None, security_grade: int, job: str | None = None,
                   doc_ids: Iterable[int] | None = None) -> list:
    """사용자가 볼 수 있는 문서 조건 (권한 + 문서 상태). doc_ids 를 주면 그 문서 안에서만."""
    conditions = [DocVersion.is_current.is_(True), DocVersion.status == "ready", Doc.status == "active",
                  Doc.security_grade <= security_grade, _scope(Doc, dept_id=dept_id, job=job)]
    if doc_ids is not None:
        conditions.append(Doc.id.in_(list(doc_ids)))
    return conditions


def readable_conditions(*, dept_id: int | None, security_grade: int, job: str | None = None,
                        doc_ids: Iterable[int] | None = None) -> list:
    """사용자가 볼 수 있는 청크 조건 (권한 + 문서 상태). 검색과 원문 열람이 같은 조건을 쓴다."""
    return [*doc_conditions(dept_id=dept_id, security_grade=security_grade, job=job, doc_ids=doc_ids),
            Chunk.security_grade <= security_grade, _scope(Chunk, dept_id=dept_id, job=job)]


def _base_select(*extra):
    return (select(Chunk.id, Chunk.doc_version_id, Chunk.chunk_index, Chunk.page, Chunk.content, Chunk.heading_path,
                   Doc.id.label("doc_id"), Doc.title, DocVersion.file_name, *extra)
            .join(DocVersion, Chunk.doc_version_id == DocVersion.id)
            .join(Doc, DocVersion.doc_id == Doc.id))


def build_query(qvec: list[float], *, dept_id: int | None, security_grade: int, k: int, job: str | None = None,
                doc_ids: Iterable[int] | None = None):
    """검색 SQL (권한·문서 상태 조건 포함). 테스트에서 SQL 모양을 확인할 수 있게 따로 둔다."""
    dist = Chunk.embedding.cosine_distance(qvec).label("distance")
    conditions = readable_conditions(dept_id=dept_id, security_grade=security_grade, job=job, doc_ids=doc_ids)
    return (_base_select(dist)
            .where(Chunk.embedding.is_not(None), *conditions)
            .order_by(dist)
            .limit(k))


def _row(r, score: float | None = None) -> dict:
    out = {"chunk_id": r["id"], "doc_id": r["doc_id"], "doc_version_id": r["doc_version_id"], "title": r["title"],
           "file_name": r["file_name"], "chunk_index": r["chunk_index"], "page": r["page"],
           "heading_path": list(r["heading_path"] or []), "content": r["content"]}
    if score is not None:
        out["score"] = score
    return out


async def search_chunks(session: AsyncSession, query: str | list[float], *, dept_id: int | None, security_grade: int,
                        k: int = 5, embedder=None, iterative_scan: bool = True, job: str | None = None,
                        doc_ids: Iterable[int] | None = None) -> list[dict]:
    """질문(글 또는 이미 만든 벡터) → 볼 수 있는 청크 상위 k개. score = 1 - 코사인 거리.
    doc_ids: 에이전트에 고정한 문서 (None 이면 볼 수 있는 문서 전체)."""
    if isinstance(query, str):
        if embedder is None:
            raise ValueError("질문이 글이면 embedder 가 필요함 (KureEmbedder)")
        qvec = embedder.embed_query(query)
    else:
        qvec = list(query)
    if iterative_scan:
        await session.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
    query_sql = build_query(qvec, dept_id=dept_id, security_grade=security_grade, k=k, job=job, doc_ids=doc_ids)
    rows = (await session.execute(query_sql)).mappings().all()
    return [_row(r, 1.0 - float(r["distance"])) for r in rows]


async def search_for_principal(session: AsyncSession, query: str, principal, **kw) -> list[dict]:
    """contracts.permission.Principal 의 attributes(dept_id, security_grade, job)로 검색. 등급이 없으면 아무것도 안 보여 줌."""
    access = principal_access(principal)
    if access is None:
        return []
    return await search_chunks(session, query, **access._asdict(), **kw)


async def get_chunk(session: AsyncSession, chunk_id: int, *, dept_id: int | None, security_grade: int,
                    job: str | None = None, doc_ids: Iterable[int] | None = None) -> dict | None:
    """청크 하나를 같은 권한 조건으로 읽는다. 없거나 볼 수 없으면 None (둘을 구분하지 않음)."""
    conditions = readable_conditions(dept_id=dept_id, security_grade=security_grade, job=job, doc_ids=doc_ids)
    q = _base_select().where(Chunk.id == chunk_id, *conditions)
    r = (await session.execute(q)).mappings().first()
    return _row(r) if r is not None else None


def principal_access(principal) -> Access | None:
    """Principal.attributes → Access(dept_id, security_grade, job). 등급이 정수가 아니면 None (아무것도 못 봄).
    직무는 정해진 6개 중 하나일 때만 쓴다 (모르는 값이면 직무 한정 문서를 보지 못한다)."""
    grade = principal.attributes.get("security_grade")
    dept = principal.attributes.get("dept_id")
    job = principal.attributes.get("job")
    if type(grade) is not int:
        return None
    return Access(dept if type(dept) is int else None, grade, job if job in JOBS else None)
