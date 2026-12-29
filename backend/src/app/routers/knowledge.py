"""사내 문서(팀 DB doc): 목록(빌더 '지식' 단계)과 등록. 등록할 때 공개 범위를 꼭 고른다.

내 문서함(에이전트가 만든 양식·보고서)은 /api/documents (routers/documents.py) 로 따로 있다."""

from typing import Annotated, Literal
from datetime import datetime, timezone
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy import and_, cast, delete, func, or_, select
from sqlalchemy.dialects.postgresql import JSONPATH

from app.routers.admin import require_admin
from app.routers.auth import CurrentUser, Database
from app.services.attachments import knowledge_docs
from app.services.auth import principal_for
from app.services.doc_intake import read_upload, register
from app.settings import settings
from core.safeguard import hide_flagged
from db.models import (MAX_GRADE, Agent, AgentTemplate, AgentVersion, AuditLog, Dept, Doc, DocFile, DocVersion, IngestJob, Notification,
                       User, UserAdditionalDept, UserRole)
from knowledge.retrieval import doc_conditions, principal_access
from permission.contracts import ADMIN, DEPT_HEAD

router = APIRouter(prefix="/api/knowledge/documents", tags=["knowledge"])
admin_router = APIRouter(prefix="/api/admin/knowledge/documents", tags=["admin knowledge"],
                         dependencies=[Depends(require_admin)])
dept_router = APIRouter(prefix="/api/dept-documents", tags=["department documents"])
library_router = APIRouter(prefix="/api/document-library", tags=["document library"])

DOCUMENT_LIMIT = 500  # 한 번에 보여 줄 문서 수 (검색어로 좁힌다)


async def readable_documents(session, user, q: str = "", category: str | None = None,
                             limit: int = DOCUMENT_LIMIT, *, ids: list[int] | None = None, include_unparsed_department_original: bool = False) -> list[dict]:
    """직원이 읽을 수 있는 사용 중인 사내 문서 + 지식으로 쓸 수 있는 개인 문서(scope 'personal', 내가 올린 것·나에게 공유된 것).
    검색 툴과 같은 권한 조건이다. 에이전트 초안의 지식 후보로도 쓴다."""
    principal = await principal_for(session, user)
    access = principal_access(principal)
    if access is None:
        return []
    company = and_(*doc_conditions(**access._asdict()))
    personal = and_(DocVersion.is_current.is_(True), DocVersion.status == "ready",
                    knowledge_docs(principal.user_id, access.dept_id, access.security_grade, access.dept_ids,
                                   dict(access.dept_grades)))
    grade_by_dept = dict(access.dept_grades)
    dept_original_permissions = [and_(Doc.owner_dept_id == dept_id,
                                      Doc.security_grade <= grade_by_dept.get(dept_id, access.security_grade))
                                 for dept_id in dict.fromkeys([access.dept_id, *access.dept_ids])]
    original_dept = and_(Doc.scope == "dept", Doc.status == "active", Doc.deleted_at.is_(None),
                         or_(*dept_original_permissions), DocVersion.is_current.is_(True))
    allowed = or_(company, personal, original_dept) if include_unparsed_department_original else or_(company, personal)
    query = (select(Doc, Dept.name, DocVersion.registered_at, User.name).join(DocVersion, DocVersion.doc_id == Doc.id)
             .join(Dept, Dept.id == Doc.owner_dept_id).outerjoin(User, User.id == Doc.owner_user_id)
             .where(allowed))
    if q.strip():  # 화면의 '문서 제목·분류·부서로 검색' 과 같게 세 칸에서 찾는다
        words = [column.contains(q.strip(), autoescape=True) for column in (Doc.title, Doc.category, Dept.name)]
        query = query.where(or_(*words))
    if category:
        query = query.where(Doc.category == category)
    if ids is not None:
        query = query.where(Doc.id.in_(ids))
    # 개인 문서는 올린 사람 이름도 준다 (내 문서함이 '공유받은 문서'에 누가 공유했는지 보여 준다)
    return [{"id": doc.id, "title": doc.title, "category": doc.category, "scope": doc.scope,
             "security_grade": doc.security_grade, "owner_dept": dept, "updated_at": at,
             "owner_name": owner if doc.scope == "personal" else None}
            for doc, dept, at, owner in await session.execute(query.order_by(Doc.title, Doc.id).limit(limit))]


@router.get("")
async def list_documents(user: CurrentUser, session: Database, q: str = "", category: str | None = None,
                         ids: Annotated[list[int] | None, Query(max_length=DOCUMENT_LIMIT)] = None):
    """ids 를 주면 그중 지금 쓸 수 있는 것만 (에이전트가 고른 문서가 지워졌는지 빌더가 확인한다)."""
    return await readable_documents(session, user, q, category, ids=ids)


@library_router.get("/knowledge")
async def library_knowledge_documents(user: CurrentUser, session: Database, q: str = "",
                                      category: str | None = None):
    """문서함 전용 문서 목록. agents 화면 권한과 분리한다."""
    return await readable_documents(session, user, q, category, include_unparsed_department_original=True)


@library_router.get("/categories")
async def library_document_categories(_user: CurrentUser):
    return {"categories": list(settings().doc_categories)}


@router.get("/categories")
async def document_categories(_user: CurrentUser):
    """문서를 올릴 때 고를 수 있는 분류 (app.yaml 의 doc_categories). 올리기 화면이 이 목록에서 고르게 한다."""
    return {"categories": list(settings().doc_categories)}


@router.post("", status_code=202)
@admin_router.post("", status_code=202)
async def create_document(
    file: UploadFile, user: CurrentUser, session: Database,
    scope: Annotated[Literal["company", "dept"], Form()],
    security_grade: Annotated[int, Form(ge=1, le=MAX_GRADE)],
    category: Annotated[str, Form(max_length=50)],
    title: Annotated[str | None, Form(max_length=255)] = None,
    department_id: Annotated[int | None, Form(gt=0)] = None,
):
    """관리자는 모든 범위, 부서장은 자기 부서 범위만 등록한다."""
    if category not in settings().doc_categories:
        raise HTTPException(422, f"분류는 {', '.join(settings().doc_categories)} 중에서 골라 주세요.")
    roles = (await principal_for(session, user)).roles
    dept_id = department_id or user.dept_id
    if ADMIN not in roles and not (DEPT_HEAD in roles and scope == "dept"):
        raise HTTPException(403, "이 공개 범위로 문서를 등록할 권한이 없습니다.")
    if scope == "dept" and ADMIN not in roles:
        additional = (await session.scalars(select(UserAdditionalDept.dept_id).where(
            UserAdditionalDept.user_id == user.id))).all()
        manager = await session.scalar(select(Dept.id).where(Dept.id == dept_id, Dept.head_user_id == user.id))
        if dept_id not in ({user.dept_id, *additional}) or manager is None:
            raise HTTPException(403, "부서장으로 지정된 소속 부서에만 문서를 등록할 수 있습니다.")
    elif scope == "dept" and await session.get(Dept, dept_id) is None:
        raise HTTPException(404, "부서를 찾을 수 없습니다.")
    filename, data = await read_upload(file)
    doc = await register(session, user, filename, data, scope=scope, category=category, security_grade=security_grade,
                         title=title, owner_dept_id=dept_id)
    _audit(session, user.id, doc.id, "knowledge_registered")
    await session.commit()
    return {"id": doc.id, "title": doc.title, "status": "processing"}


async def _managed_dept_ids(session: Database, user: User) -> tuple[int, ...]:
    if await session.get(UserRole, (ADMIN, user.id)) is not None:
        return tuple((await session.scalars(select(Dept.id))).all())
    if await session.get(UserRole, (DEPT_HEAD, user.id)) is None:
        return ()
    memberships = [user.dept_id, *(await session.scalars(select(UserAdditionalDept.dept_id).where(
        UserAdditionalDept.user_id == user.id))).all()]
    return tuple((await session.scalars(select(Dept.id).where(Dept.id.in_(memberships),
                                                    Dept.head_user_id == user.id))).all())


@dept_router.get("/departments")
async def managed_departments(user: CurrentUser, session: Database):
    ids = await _managed_dept_ids(session, user)
    if not ids:
        raise HTTPException(403, "관리할 수 있는 부서가 없습니다.")
    rows = (await session.execute(select(Dept.id, Dept.name).where(Dept.id.in_(ids)).order_by(Dept.name))).all()
    return [{"id": row.id, "name": row.name} for row in rows]


@dept_router.post("", status_code=202)
async def upload_department_document(file: UploadFile, user: CurrentUser, session: Database,
                                     department_id: Annotated[int, Form(gt=0)],
                                     security_grade: Annotated[int, Form(ge=1, le=MAX_GRADE)],
                                     category: Annotated[str, Form(max_length=50)],
                                     title: Annotated[str | None, Form(max_length=255)] = None):
    if department_id not in await _managed_dept_ids(session, user):
        raise HTTPException(403, "관리할 수 없는 부서입니다.")
    if category not in settings().doc_categories:
        raise HTTPException(422, "등록할 수 없는 문서 분류입니다.")
    filename, data = await read_upload(file)
    doc = await register(session, user, filename, data, scope="dept", category=category,
                         security_grade=security_grade, title=title, owner_dept_id=department_id)
    _audit(session, user.id, doc.id, "knowledge_registered")
    await session.commit()
    return {"id": doc.id, "title": doc.title, "status": "processing"}


@dept_router.get("")
async def department_documents(user: CurrentUser, session: Database,
                               department_id: int | None = Query(default=None, gt=0),
                               q: Annotated[str, Query(max_length=200)] = ""):
    ids = await _managed_dept_ids(session, user)
    if department_id is not None:
        if department_id not in ids:
            raise HTTPException(403, "관리할 수 없는 부서입니다.")
        ids = (department_id,)
    if not ids:
        raise HTTPException(403, "관리할 수 있는 부서가 없습니다.")
    query = _managed_documents().where(Doc.scope == "dept", Doc.owner_dept_id.in_(ids))
    if q.strip():
        query = query.where(or_(Doc.title.icontains(q.strip(), autoescape=True),
                                DocVersion.file_name.icontains(q.strip(), autoescape=True)))
    rows = (await session.execute(query.order_by(Doc.id.desc()).limit(200))).all()
    return {"items": [_document_out(*row) for row in rows]}


@dept_router.get("/{doc_id}")
async def department_document(doc_id: int, user: CurrentUser, session: Database):
    row = await _managed_document(doc_id, session)
    if row[0].scope != "dept" or row[0].owner_dept_id not in await _managed_dept_ids(session, user):
        raise HTTPException(404, "관리할 부서 문서를 찾을 수 없습니다.")
    return _document_out(*row)


@dept_router.patch("/{doc_id}")
async def set_department_document_enabled(doc_id: int, body: "DocumentEnabled", user: CurrentUser, session: Database):
    row = await _managed_document(doc_id, session, lock=True)
    doc, version, job, department = row
    if doc.scope != "dept" or doc.owner_dept_id not in await _managed_dept_ids(session, user):
        raise HTTPException(404, "관리할 부서 문서를 찾을 수 없습니다.")
    doc.status = "active" if body.enabled else "disabled"
    _audit(session, user.id, doc.id, "knowledge_visibility_changed", {"enabled": body.enabled})
    result = _document_out(doc, version, job, department)
    await session.commit()
    return result


@dept_router.post("/{doc_id}/retry", status_code=202)
async def retry_department_document(doc_id: int, user: CurrentUser, session: Database):
    row = await _managed_document(doc_id, session, lock=True)
    doc, version, job, department = row
    if doc.scope != "dept" or doc.owner_dept_id not in await _managed_dept_ids(session, user):
        raise HTTPException(404, "관리할 부서 문서를 찾을 수 없습니다.")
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


@dept_router.post("/{doc_id}/delete-request", status_code=202)
async def request_department_document_deletion(doc_id: int, user: CurrentUser, session: Database):
    doc, version, job, department = await _managed_document(doc_id, session, lock=True)
    if doc.scope != "dept" or doc.owner_dept_id not in await _managed_dept_ids(session, user):
        raise HTTPException(404, "관리할 부서 문서를 찾을 수 없습니다.")
    if doc.status == "pending_delete":
        raise HTTPException(409, "이미 관리자에게 삭제를 요청한 문서입니다.")
    doc.status = "pending_delete"
    _audit(session, user.id, doc.id, "knowledge_delete_requested", {"department": department})
    result = _document_out(doc, version, job, department)
    await session.commit()
    return result


@dept_router.get("/{doc_id}/original")
async def department_original(doc_id: int, user: CurrentUser, session: Database):
    doc = await session.get(Doc, doc_id)
    principal = await principal_for(session, user)
    access = principal_access(principal)
    if doc is None or access is None or doc.scope != "dept" or doc.owner_dept_id not in await _managed_dept_ids(session, user):
        raise HTTPException(404, "부서 원본 문서를 찾을 수 없습니다.")
    if dict(access.dept_grades).get(doc.owner_dept_id, user.security_grade) < doc.security_grade:
        raise HTTPException(403, "이 문서 등급의 파일을 받을 수 없습니다.")
    version = await session.scalar(select(DocVersion).where(DocVersion.doc_id == doc_id, DocVersion.is_current.is_(True)))
    file = await session.get(DocFile, (version.id, "original")) if version else None
    if file is None:
        raise HTTPException(404, "원본 파일을 찾을 수 없습니다.")
    _audit(session, user.id, doc.id, "knowledge_file_download", {"kind": "original", "version": version.version})
    result = Response(file.content, media_type=file.mime_type, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(file.file_name, safe='')}",
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
    await session.commit()
    return result


@dept_router.get("/library/{doc_id}/original")
async def employee_department_original(doc_id: int, user: CurrentUser, session: Database):
    doc = await session.get(Doc, doc_id)
    access = principal_access(await principal_for(session, user))
    if doc is None or access is None or doc.scope != "dept" or doc.status != "active" or doc.deleted_at is not None or doc.owner_dept_id not in {
        access.dept_id, *access.dept_ids
    }:
        raise HTTPException(404, "부서 원본 문서를 찾을 수 없습니다.")
    if dict(access.dept_grades).get(doc.owner_dept_id, user.security_grade) < doc.security_grade:
        raise HTTPException(403, "이 문서 등급의 파일을 받을 수 없습니다.")
    version = await session.scalar(select(DocVersion).where(DocVersion.doc_id == doc_id, DocVersion.is_current.is_(True)))
    file = await session.get(DocFile, (version.id, "original")) if version else None
    if file is None:
        raise HTTPException(404, "원본 파일을 찾을 수 없습니다.")
    result = Response(file.content, media_type=file.mime_type, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(file.file_name, safe='')}",
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
    _audit(session, user.id, doc.id, "knowledge_file_download", {"kind": "original", "version": version.version})
    await session.commit()
    return result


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
            "delete_requested": doc.status == "pending_delete",
            "registered_at": version.registered_at, "status": version.status,
            # 지시문 판정에 걸려 검색·답에 쓰지 않는 조각 수 (한 조각에서 여러 문장이 걸려도 하나로 센다)
            "hidden_passages": len({f.get("chunk_index") for f in (version.safeguard or {}).get("flagged", ())}) if hide_flagged() else 0,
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
    if scope is not None:
        query = query.where(Doc.scope == scope)
    counted = (Doc.category, Doc.status == "active", DocVersion.status)  # 분류·검색 사용·처리 상태별 개수. 쪽과 아래 조건에 상관없이 센다
    counts = [{"category": name, "enabled": active, "status": state, "count": count} for name, active, state, count in
              await session.execute(query.with_only_columns(*counted, func.count()).group_by(*counted))]
    for column, value in ((Doc.category, category), (DocVersion.status, status)):
        if value is not None:
            query = query.where(column == value)
    if enabled is not None:
        query = query.where((Doc.status == "active") if enabled else (Doc.status != "active"))
    if before_id is not None:
        query = query.where(Doc.id < before_id)
    total_count = await session.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    rows = (await session.execute(query.order_by(Doc.id.desc()).limit(limit + 1))).all()
    items = [_document_out(*row) for row in rows[:limit]]
    return {"items": items, "next_before_id": items[-1]["id"] if len(rows) > limit else None,
            "total_count": total_count, "counts": counts}


@admin_router.get("/delete-requests")
async def department_delete_requests(session: Database):
    rows = (await session.execute(_managed_documents().where(
        Doc.scope == "dept", Doc.status == "pending_delete").order_by(Doc.id))).all()
    return {"items": [_document_out(*row) for row in rows]}


@admin_router.post("/{doc_id}/finalize-delete", status_code=204)
async def finalize_department_document_deletion(doc_id: int, user: CurrentUser, session: Database):
    doc, _, _, _ = await _managed_document(doc_id, session, lock=True)
    if doc.scope != "dept" or doc.status != "pending_delete":
        raise HTTPException(409, "관리자 삭제 확정 대기 중인 부서 문서가 아닙니다.")
    await _delete_document(session, user, doc, "knowledge_delete_finalized")
    await session.commit()


async def _document_users(session: Database, doc_id: int) -> dict:
    """이 문서를 지식으로 고른 에이전트(편집 중이거나 최신 게시본)와 추천 템플릿. 고르지 않고 전체에서 찾는 에이전트는 없다."""
    def picks(column):
        return func.jsonb_path_exists(column, cast("$.**.knowledge[*] ? (@ == $id)", JSONPATH),
                                      func.jsonb_build_object("id", doc_id))
    latest = (select(AgentVersion.spec).where(AgentVersion.agent_id == Agent.id)
              .order_by(AgentVersion.version_no.desc()).limit(1).correlate(Agent).scalar_subquery())
    agents = await session.execute(select(Agent.id, Agent.name, Agent.scope, User.id, User.name, User.is_active)
                                   .join(User, User.id == Agent.owner_user_id)
                                   .where(Agent.status == "active", or_(picks(Agent.draft_spec), picks(latest)))
                                   .order_by(Agent.name, Agent.id))
    templates = await session.execute(select(AgentTemplate.id, AgentTemplate.name).where(picks(AgentTemplate.spec))
                                      .order_by(AgentTemplate.name))
    return {"agents": [{"id": aid, "name": name, "scope": scope,
                        "owner": {"id": uid, "name": owner, "is_active": active}}
                       for aid, name, scope, uid, owner, active in agents],
            "templates": [{"id": tid, "name": name} for tid, name in templates]}


async def _delete_document(session: Database, user: User, doc: Doc, event_type: str) -> None:
    """원본·읽은 결과·검색 조각을 지운다. 이 문서를 고른 에이전트는 조용히 못 찾게 되므로 주인에게 알린다."""
    used = await _document_users(session, doc.id)
    await session.execute(delete(DocVersion).where(DocVersion.doc_id == doc.id))
    doc.status = "deleted"
    doc.deleted_at = datetime.now(timezone.utc)
    by_owner: dict[int, list[str]] = {}
    for agent in used["agents"]:
        if agent["owner"]["is_active"]:
            by_owner.setdefault(agent["owner"]["id"], []).append(agent["name"])
    for owner_id, names in by_owner.items():
        session.add(Notification(
            user_id=owner_id, kind="agent_reminder", title=f"지식 문서 삭제: {doc.title}"[:200],
            body=f"'{doc.title}' 문서가 삭제되어 이 문서를 지식으로 고른 에이전트가 더는 찾지 못합니다.\n"
                 f"에이전트: {', '.join(names)}\n편집 화면의 지식 단계에서 다른 문서를 골라 주세요.",
            payload={"key": f"doc-deleted:{doc.id}:{owner_id}", "doc_id": doc.id}))
    _audit(session, user.id, doc.id, event_type, {
        "name": doc.title, "agent_ids": [agent["id"] for agent in used["agents"]],
        "template_ids": [template["id"] for template in used["templates"]]})


@admin_router.get("/{doc_id}/usage")
async def document_usage(doc_id: int, session: Database):
    doc, _, _, _ = await _managed_document(doc_id, session)
    return await _document_users(session, doc.id)


@admin_router.delete("/{doc_id}", status_code=204)
async def delete_company_document(doc_id: int, user: CurrentUser, session: Database):
    doc, _, _, _ = await _managed_document(doc_id, session, lock=True)
    if doc.scope != "company":
        raise HTTPException(409, "부서 문서는 부서장이 삭제를 요청한 뒤에 정리할 수 있습니다.")
    await _delete_document(session, user, doc, "knowledge_deleted")
    await session.commit()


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
