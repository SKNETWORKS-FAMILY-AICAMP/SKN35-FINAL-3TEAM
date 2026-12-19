"""사내 문서(팀 DB doc): 목록(빌더 '지식' 단계)과 등록. 등록할 때 공개 범위를 꼭 고른다.

내 문서함(에이전트가 만든 양식·보고서)은 /api/documents (routers/documents.py) 로 따로 있다."""

from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy import and_, or_, select

from app.routers.admin import require_admin
from app.routers.auth import CurrentUser, Database
from app.services.attachments import knowledge_docs
from app.services.auth import principal_for
from app.services.doc_intake import read_upload, register
from app.settings import settings
from db.models import AuditLog, Dept, Doc, DocFile, DocVersion, IngestJob, User
from knowledge.retrieval import doc_conditions, principal_access
from permission.contracts import ADMIN, DEPT_HEAD

router = APIRouter(prefix="/api/knowledge/documents", tags=["knowledge"])
admin_router = APIRouter(prefix="/api/admin/knowledge/documents", tags=["admin knowledge"],
                         dependencies=[Depends(require_admin)])

DOCUMENT_LIMIT = 500  # 한 번에 보여 줄 문서 수 (검색어로 좁힌다)


async def readable_documents(session, user, q: str = "", category: str | None = None,
                             limit: int = DOCUMENT_LIMIT) -> list[dict]:
    """직원이 읽을 수 있는 사용 중인 사내 문서 + 지식으로 쓸 수 있는 개인 문서(scope 'personal', 내가 올린 것·나에게 공유된 것).
    검색 툴과 같은 권한 조건이다. 에이전트 초안의 지식 후보로도 쓴다."""
    principal = await principal_for(session, user)
    access = principal_access(principal)
    if access is None:
        return []
    company = and_(*doc_conditions(**access._asdict()))
    personal = and_(DocVersion.is_current.is_(True), DocVersion.status == "ready",
                    knowledge_docs(principal.user_id, access.dept_id, access.security_grade))
    query = (select(Doc, Dept.name, DocVersion.registered_at, User.name).join(DocVersion, DocVersion.doc_id == Doc.id)
             .join(Dept, Dept.id == Doc.owner_dept_id).outerjoin(User, User.id == Doc.owner_user_id)
             .where(or_(company, personal)))
    if q.strip():  # 화면의 '문서 제목·분류·부서로 검색' 과 같게 세 칸에서 찾는다
        words = [column.contains(q.strip(), autoescape=True) for column in (Doc.title, Doc.category, Dept.name)]
        query = query.where(or_(*words))
    if category:
        query = query.where(Doc.category == category)
    # 개인 문서는 올린 사람 이름도 준다 (내 문서함이 '공유받은 문서'에 누가 공유했는지 보여 준다)
    return [{"id": doc.id, "title": doc.title, "category": doc.category, "scope": doc.scope,
             "security_grade": doc.security_grade, "owner_dept": dept, "updated_at": at,
             "owner_name": owner if doc.scope == "personal" else None}
            for doc, dept, at, owner in await session.execute(query.order_by(Doc.title, Doc.id).limit(limit))]


@router.get("")
async def list_documents(user: CurrentUser, session: Database, q: str = "", category: str | None = None):
    return await readable_documents(session, user, q, category)


@router.get("/categories")
async def document_categories(_user: CurrentUser):
    """문서를 올릴 때 고를 수 있는 분류 (app.yaml 의 doc_categories). 올리기 화면이 이 목록에서 고르게 한다."""
    return {"categories": list(settings().doc_categories)}


@router.post("", status_code=202)
@admin_router.post("", status_code=202)
async def create_document(
    file: UploadFile, user: CurrentUser, session: Database,
    scope: Annotated[Literal["company", "dept"], Form()],
    security_grade: Annotated[int, Form(ge=1, le=5)],
    category: Annotated[str, Form(max_length=50)],
    title: Annotated[str | None, Form(max_length=255)] = None,
):
    """관리자는 모든 범위, 부서장은 자기 부서 범위만 등록한다."""
    if category not in settings().doc_categories:
        raise HTTPException(422, f"분류는 {', '.join(settings().doc_categories)} 중에서 골라 주세요.")
    roles = (await principal_for(session, user)).roles
    if ADMIN not in roles and not (DEPT_HEAD in roles and scope == "dept"):
        raise HTTPException(403, "이 공개 범위로 문서를 등록할 권한이 없습니다.")
    filename, data = await read_upload(file)
    doc = await register(session, user, filename, data, scope=scope, category=category, security_grade=security_grade,
                         title=title)
    _audit(session, user.id, doc.id, "knowledge_registered")
    await session.commit()
    return {"id": doc.id, "title": doc.title, "status": "processing"}


def _audit(session: Database, user_id: int, doc_id: int, event_type: str, context: dict | None = None):
    session.add(AuditLog(event_type=event_type, user_id=user_id, target_type="doc", target_id=doc_id,
                         context=context))


def _managed_documents():
    return (select(Doc, DocVersion, IngestJob, Dept.name)
            .join(DocVersion, and_(DocVersion.doc_id == Doc.id, DocVersion.is_current))
            .outerjoin(IngestJob, IngestJob.doc_version_id == DocVersion.id)
            .join(Dept, Dept.id == Doc.owner_dept_id)
            .where(Doc.scope != "personal", Doc.category != "첨부", Doc.deleted_at.is_(None)))


def _document_out(doc: Doc, version: DocVersion, job: IngestJob | None, department: str) -> dict:
    return {"id": doc.id, "title": doc.title, "category": doc.category, "scope": doc.scope,
            "security_grade": doc.security_grade, "owner_dept": department,
            "enabled": doc.status == "active", "version": version.version, "file_name": version.file_name,
            "registered_at": version.registered_at, "status": version.status,
            "parsing": {"status": job.status, "attempts": job.attempts, "pages": job.pages,
                        "missing_pages": job.missing_pages or [], "error": job.error,
                        "finished_at": job.finished_at} if job else None}


async def _managed_document(doc_id: int, session: Database, *, lock: bool = False):
    query = _managed_documents().where(Doc.id == doc_id)
    if lock:
        query = query.with_for_update(of=Doc)
    row = (await session.execute(query)).one_or_none()
    if row is None:
        raise HTTPException(404, "관리할 사내 문서를 찾을 수 없습니다.")
    return row


@admin_router.get("")
async def admin_documents(
    session: Database,
    q: Annotated[str, Query(max_length=200)] = "",
    category: Annotated[str | None, Query(max_length=30)] = None,
    scope: Literal["company", "dept"] | None = None,
    status: Literal["processing", "ready", "partial", "failed"] | None = None,
    enabled: bool | None = None,
    before_id: Annotated[int | None, Query(gt=0)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
):
    query = _managed_documents()
    if term := q.strip():
        query = query.where(or_(Doc.title.icontains(term, autoescape=True),
                                DocVersion.file_name.icontains(term, autoescape=True)))
    for column, value in ((Doc.category, category), (Doc.scope, scope), (DocVersion.status, status)):
        if value is not None:
            query = query.where(column == value)
    if enabled is not None:
        query = query.where((Doc.status == "active") if enabled else (Doc.status != "active"))
    if before_id is not None:
        query = query.where(Doc.id < before_id)
    rows = (await session.execute(query.order_by(Doc.id.desc()).limit(limit + 1))).all()
    items = [_document_out(*row) for row in rows[:limit]]
    return {"items": items, "next_before_id": items[-1]["id"] if len(rows) > limit else None}


@admin_router.get("/{doc_id}")
async def admin_document(doc_id: int, session: Database):
    return _document_out(*await _managed_document(doc_id, session))


class DocumentEnabled(BaseModel):
    enabled: bool


@admin_router.patch("/{doc_id}")
async def set_document_enabled(doc_id: int, body: DocumentEnabled, user: CurrentUser, session: Database):
    doc, version, job, department = await _managed_document(doc_id, session, lock=True)
    doc.status = "active" if body.enabled else "disabled"
    _audit(session, user.id, doc.id, "knowledge_visibility_changed", {"enabled": body.enabled})
    result = _document_out(doc, version, job, department)
    await session.commit()
    return result


@admin_router.post("/{doc_id}/retry", status_code=202)
async def retry_parsing(doc_id: int, user: CurrentUser, session: Database):
    doc, version, job, department = await _managed_document(doc_id, session, lock=True)
    if job is None:
        raise HTTPException(409, "다시 실행할 파싱 작업이 없습니다.")
    job = await session.get(IngestJob, job.id, with_for_update=True, populate_existing=True)
    await session.refresh(version)
    if (version.status, job.status) not in (("failed", "failed"), ("partial", "done")):
        raise HTTPException(409, "파싱 실패 또는 부분 완료 문서만 다시 처리할 수 있습니다.")
    job.status, job.attempts = "queued", 0
    job.pages = job.missing_pages = job.error = job.heartbeat_at = job.finished_at = None
    version.status = "processing"
    _audit(session, user.id, doc.id, "knowledge_parse_retried")
    result = _document_out(doc, version, job, department)
    await session.commit()
    return result


@admin_router.post("/{doc_id}/accept-partial")
async def accept_partial(doc_id: int, user: CurrentUser, session: Database):
    doc, version, job, department = await _managed_document(doc_id, session, lock=True)
    if user.security_grade < doc.security_grade:
        raise HTTPException(403, "이 문서 등급의 파싱 결과를 검토할 수 없습니다.")
    if version.status != "partial":
        raise HTTPException(409, "부분 완료 문서만 승인할 수 있습니다.")
    version.status = "ready"
    _audit(session, user.id, doc.id, "knowledge_partial_accepted",
           {"missing_pages": job.missing_pages if job else None})
    result = _document_out(doc, version, job, department)
    await session.commit()
    return result


@admin_router.get("/{doc_id}/files/{kind}")
async def download_document(doc_id: int, kind: Literal["original", "parsed"], user: CurrentUser, session: Database):
    doc, version, _, _ = await _managed_document(doc_id, session)
    if user.security_grade < doc.security_grade:
        raise HTTPException(403, "이 문서 등급의 파일을 받을 수 없습니다.")
    if kind == "parsed" and version.status not in ("ready", "partial"):
        raise HTTPException(409, "현재 파싱 결과를 받을 수 없습니다.")
    file = await session.get(DocFile, (version.id, kind))
    if file is None:
        raise HTTPException(404, "문서 파일을 찾을 수 없습니다.")
    _audit(session, user.id, doc.id, "knowledge_file_download", {"kind": kind, "version": version.version})
    result = Response(file.content, media_type=file.mime_type, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(file.file_name, safe='')}",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })
    await session.commit()
    return result
