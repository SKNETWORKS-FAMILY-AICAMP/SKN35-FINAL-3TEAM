"""사내 문서 목록: 플랫폼에 어떤 문서가 들어 있는지 사용자에게 보여 준다 (화면 '사내 문서').

지금은 1단계로 **전사 공개(scope='company') 문서만** 보여 준다 (2026-11-23).
부서 전용(scope='dept') 문서는 목록에 넣지 않는다 (검색에서는 그 부서 사람에게 그대로 나온다).

검색(knowledge/retrieval.py)과 같은 조건을 쓴다. 목록에는 있는데 검색은 안 되는 일이 없도록:
  - 보안등급: 사용자 security_grade ≥ 문서 security_grade
  - 문서 사용 중(doc.status = 'active'), 현재 버전(is_current) · 처리 끝남(status = 'ready')
"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import Chunk, Doc, DocVersion


def build_company_docs_query(*, security_grade: int):
    """전사 공개 문서 목록 SQL. 문서마다 현재 버전 하나와 그 조각 수."""
    chunks = func.count(Chunk.id).label("chunks")
    return (select(Doc.id, Doc.title, Doc.category, DocVersion.file_name, DocVersion.registered_at, chunks)
            .join(DocVersion, DocVersion.doc_id == Doc.id)
            .outerjoin(Chunk, Chunk.doc_version_id == DocVersion.id)
            .where(Doc.status == "active", Doc.scope == "company", Doc.security_grade <= security_grade,
                   DocVersion.is_current.is_(True), DocVersion.status == "ready")
            .group_by(Doc.id, DocVersion.id)
            .order_by(Doc.title))


async def list_company_docs(session: AsyncSession, *, security_grade: int) -> list[dict]:
    rows = (await session.execute(build_company_docs_query(security_grade=security_grade))).mappings().all()
    return [{"doc_id": r["id"], "title": r["title"], "category": r["category"], "file_name": r["file_name"],
             "registered_at": r["registered_at"], "chunks": int(r["chunks"])} for r in rows]


# ── 에이전트 문서 고정 (2026-12-03 문서 중심 권한) ─────────────────────
# 검색(knowledge/retrieval.py)과 같은 문서 조건(doc_conditions)을 쓴다: 고정 목록에 보이는 문서 = 검색되는 문서.

def build_readable_docs_query(access, doc_ids=None):
    from knowledge.retrieval import doc_conditions

    return (select(Doc.id, Doc.title, Doc.category, Doc.domain, Doc.scope, Doc.security_grade)
            .join(DocVersion, DocVersion.doc_id == Doc.id)
            .where(*doc_conditions(**access._asdict(), doc_ids=doc_ids))
            .distinct()
            .order_by(Doc.title, Doc.id))


def _doc(r) -> dict:
    return {"doc_id": str(r["id"]), "title": r["title"], "category": r["category"], "domain": r["domain"],
            "scope": r["scope"], "security_grade": r["security_grade"]}


class DbDocCatalog:
    """에이전트에 고정할 수 있는 문서, 고정한 문서의 등급 (팀 DB). DOC_STORE=db 일 때 쓴다."""

    def __init__(self, session_factory=None) -> None:
        if session_factory is None:
            from db.engine import session_scope as session_factory
        self._sessions = session_factory

    async def readable(self, principal, doc_ids: list[str] | None = None) -> list[dict]:
        """이 사람이 볼 수 있는 문서 (doc_ids 를 주면 그중에서만)."""
        from knowledge.retrieval import principal_access

        access = principal_access(principal)
        ids = None if doc_ids is None else [int(d) for d in doc_ids if str(d).isdigit()]
        if access is None or ids == []:
            return []
        async with self._sessions() as session:
            rows = (await session.execute(build_readable_docs_query(access, ids))).mappings().all()
        return [_doc(r) for r in rows]

    async def grades(self, doc_ids: list[str]) -> dict[str, int]:
        """문서 → 보안등급 (보는 사람과 상관없이. 에이전트 필요 등급 계산용)."""
        ids = [int(d) for d in doc_ids if str(d).isdigit()]
        if not ids:
            return {}
        async with self._sessions() as session:
            rows = (await session.execute(select(Doc.id, Doc.security_grade).where(Doc.id.in_(ids)))).all()
        return {str(r.id): r.security_grade for r in rows}


class MemoryDocCatalog:
    """테스트·파일 모드용: 같은 규칙(등급·전사/부서/직무 범위)을 파이썬으로 본다."""

    def __init__(self, docs: list[dict]) -> None:
        self.docs = {str(d["doc_id"]): {"category": "내규", "domain": None, "scope": "company", "owner_dept_id": None,
                                        **d, "doc_id": str(d["doc_id"])} for d in docs}

    async def readable(self, principal, doc_ids: list[str] | None = None) -> list[dict]:
        from knowledge.retrieval import principal_access

        access = principal_access(principal)
        if access is None:
            return []
        wanted = None if doc_ids is None else {str(d) for d in doc_ids}

        def ok(d: dict) -> bool:
            if d["security_grade"] > access.security_grade:
                return False
            return (d["scope"] == "company"
                    or (d["scope"] == "dept" and access.dept_id is not None and d["owner_dept_id"] == access.dept_id)
                    or (d["scope"] == "job" and access.job is not None and d["domain"] == access.job))

        keys = ("doc_id", "title", "category", "domain", "scope", "security_grade")
        return [{k: d[k] for k in keys} for d in sorted(self.docs.values(), key=lambda d: (d["title"], d["doc_id"]))
                if (wanted is None or d["doc_id"] in wanted) and ok(d)]

    async def grades(self, doc_ids: list[str]) -> dict[str, int]:
        return {str(d): self.docs[str(d)]["security_grade"] for d in doc_ids if str(d) in self.docs}
