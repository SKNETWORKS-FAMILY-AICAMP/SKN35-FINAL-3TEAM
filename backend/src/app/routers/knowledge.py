"""사내 문서(팀 DB doc): 목록(빌더 '지식' 단계)과 등록. 등록할 때 공개 범위를 꼭 고른다.

내 문서함(에이전트가 만든 양식·보고서)은 /api/documents (routers/documents.py) 로 따로 있다."""

from typing import Annotated, Literal

from fastapi import APIRouter, Form, HTTPException, UploadFile
from sqlalchemy import select

from app.routers.auth import CurrentUser, Database
from app.services.auth import principal_for
from app.services.doc_intake import read_upload, register
from db.models import JOBS, Dept, Doc, DocVersion
from knowledge.retrieval import doc_conditions, principal_access

router = APIRouter(prefix="/api/knowledge/documents", tags=["knowledge"])

DOCUMENT_LIMIT = 500  # 한 번에 보여 줄 문서 수 (검색어로 좁힌다)


async def readable_documents(session, user, q: str = "", category: str | None = None,
                             limit: int = DOCUMENT_LIMIT) -> list[dict]:
    """직원이 읽을 수 있는 사용 중인 사내 문서 (검색 툴과 같은 권한 조건). 에이전트 초안의 지식 후보로도 쓴다."""
    access = principal_access(await principal_for(session, user))
    if access is None:
        return []
    query = (select(Doc, Dept.name, DocVersion.registered_at).join(DocVersion, DocVersion.doc_id == Doc.id)
             .join(Dept, Dept.id == Doc.owner_dept_id)
             .where(*doc_conditions(**access._asdict()), Doc.title.contains(q.strip(), autoescape=True)))
    if category:
        query = query.where(Doc.category == category)
    return [{"id": doc.id, "title": doc.title, "category": doc.category, "security_grade": doc.security_grade,
             "owner_dept": dept, "updated_at": at}
            for doc, dept, at in await session.execute(query.order_by(Doc.title, Doc.id).limit(limit))]


@router.get("")
async def list_documents(user: CurrentUser, session: Database, q: str = "", category: str | None = None):
    return await readable_documents(session, user, q, category)


@router.post("", status_code=202)
async def create_document(
    file: UploadFile, user: CurrentUser, session: Database,
    scope: Annotated[Literal["company", "dept", "job"], Form()],
    security_grade: Annotated[int, Form(ge=1, le=5)],
    category: Annotated[Literal["내규", "매뉴얼", "상품", "법령", "공문"], Form()],
    domain: Annotated[str | None, Form()] = None,
    title: Annotated[str | None, Form(max_length=255)] = None,
):
    """관리자는 모든 범위, 부서장은 자기 부서 범위만 등록한다."""
    roles = (await principal_for(session, user)).roles
    if "admin" not in roles and not ("dept_head" in roles and scope == "dept"):
        raise HTTPException(403, "이 공개 범위로 문서를 등록할 권한이 없습니다.")
    if domain is not None and domain not in JOBS:
        raise HTTPException(422, "업무 분류를 확인해 주세요.")
    if scope == "job" and domain is None:
        raise HTTPException(422, "직무 공개 문서는 업무 분류를 골라 주세요.")
    filename, data = await read_upload(file)
    doc = await register(session, user, filename, data, scope=scope, category=category, security_grade=security_grade,
                         domain=domain, title=title)
    await session.commit()
    return {"id": doc.id, "title": doc.title, "status": "processing"}
