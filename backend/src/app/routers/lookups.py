"""빌더 지식 단계: 에이전트에 고정할 수 있는 사내 문서 (팀 DB doc). 내 문서함(/api/documents)과는 다르다."""

from fastapi import APIRouter
from sqlalchemy import select

from app.routers.auth import CurrentUser, Database
from db.models import Dept, Doc, DocVersion
from knowledge.retrieval import doc_conditions

router = APIRouter(prefix="/api", tags=["lookups"])

DOCUMENT_LIMIT = 50  # 한 번에 보여 줄 문서 수 (검색어로 좁힌다)


async def readable_documents(session, user, q: str = "", limit: int = DOCUMENT_LIMIT) -> list[dict]:
    """직원이 읽을 수 있는 사용 중인 문서 (검색 툴과 같은 등급·공개 범위 조건). 최근 등록 순."""
    # doc_conditions 는 현재 버전(doc_version.is_current) 조건을 포함한다
    query = (select(Doc.id, Doc.title, Doc.category, Doc.security_grade, Dept.name, DocVersion.registered_at)
             .join(DocVersion, DocVersion.doc_id == Doc.id).join(Dept, Dept.id == Doc.owner_dept_id)
             .where(*doc_conditions(dept_id=user.dept_id, security_grade=user.security_grade, job=user.job)))
    if q.strip():
        query = query.where(Doc.title.contains(q.strip(), autoescape=True))
    rows = await session.execute(query.order_by(DocVersion.registered_at.desc(), Doc.id.desc()).limit(limit))
    return [{"id": doc_id, "title": title, "category": category, "security_grade": grade, "owner_dept": dept,
             "updated_at": at} for doc_id, title, category, grade, dept, at in rows]


@router.get("/knowledge/documents")
async def documents(user: CurrentUser, session: Database, q: str = ""):
    """빌더 지식 고르기: 내가 읽을 수 있는 문서만."""
    return await readable_documents(session, user, q)
