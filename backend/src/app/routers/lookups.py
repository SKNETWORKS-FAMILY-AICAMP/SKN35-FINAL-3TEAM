"""화면이 고를 거리를 묻는 조회: 내 화면 권한, 지식으로 고를 수 있는 문서."""

from fastapi import APIRouter
from sqlalchemy import select

from app.routers.auth import CurrentUser, Database
from app.services.page_permissions import my_permissions
from db.models import Dept, Doc, DocVersion
from knowledge.retrieval import doc_conditions

router = APIRouter(prefix="/api", tags=["lookups"])

DOCUMENT_LIMIT = 50  # 한 번에 보여 줄 문서 수 (검색어로 좁힌다)


@router.get("/page-permissions")
async def page_permissions(user: CurrentUser, session: Database) -> dict[str, bool]:
    """키 → 쓸 수 있는지. 기능은 그 화면도 허용돼야 true."""
    return await my_permissions(session, user)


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


@router.get("/documents")
async def documents(user: CurrentUser, session: Database, q: str = ""):
    """빌더 지식 고르기: 내가 읽을 수 있는 문서만."""
    return await readable_documents(session, user, q)
