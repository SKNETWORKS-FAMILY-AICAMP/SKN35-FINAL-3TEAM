"""채팅 첨부: 올리기(바로 적재 시작) · 상태 보기 · 공유와 취소. 읽는 일은 app/ingest_worker.py 가 한다."""

from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from app.routers.auth import CurrentUser, Database
from app.services import attachments as service
from app.services.doc_intake import PERSONAL, UNKNOWN_GRADE, read_upload, register
from db.models import Dept, Doc, DocFile, DocVersion, User

router = APIRouter(prefix="/api/attachments", tags=["attachments"])
library_router = APIRouter(prefix="/api/document-uploads", tags=["personal documents"])


class ShareIn(BaseModel):
    user_id: int | None = Field(default=None, gt=0)
    dept_id: int | None = Field(default=None, gt=0)


class RevokeIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


@router.post("", status_code=202)
async def upload(file: UploadFile, user: CurrentUser, session: Database):
    return await _upload(file, user, session, "첨부")


async def _upload(file: UploadFile, user: CurrentUser, session: Database, category: str):
    filename, data = await read_upload(file)
    doc = await register(session, user, filename, data, scope=PERSONAL, category=category, security_grade=UNKNOWN_GRADE)
    result = await service.get_attachment(session, doc.id, user)
    await session.commit()
    return result


@library_router.post("", status_code=202)
async def upload_library_document(file: UploadFile, user: CurrentUser, session: Database):
    return await _upload(file, user, session, service.LIBRARY_CATEGORY)


@library_router.get("")
async def list_library_documents(user: CurrentUser, session: Database, q: Annotated[str, Query(max_length=200)] = ""):
    return await service.list_library_uploads(session, user, q.strip())


async def _library_version(doc_id: int, user: CurrentUser, session: Database):
    version_id = await session.scalar(select(DocVersion.id).join(Doc, Doc.id == DocVersion.doc_id).where(
        Doc.id == doc_id, DocVersion.is_current, *service.library_conditions(user),
    ))
    if version_id is None:
        raise HTTPException(404, "내 문서를 찾을 수 없습니다.")
    return version_id


@library_router.get("/{doc_id}/download")
async def download_library_document(doc_id: int, user: CurrentUser, session: Database):
    version_id = await _library_version(doc_id, user, session)
    file = await session.get(DocFile, (version_id, "original"))
    if file is None:
        raise HTTPException(404, "원본 파일을 찾을 수 없습니다.")
    return Response(file.content, media_type="application/octet-stream", headers={
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(file.file_name, safe='')}",
    })


@library_router.delete("/{doc_id}", status_code=204)
async def delete_library_document(doc_id: int, user: CurrentUser, session: Database):
    await _library_version(doc_id, user, session)
    await service.remove(session, doc_id, user)
    await session.commit()


@library_router.post("/{doc_id}/accept-partial")
async def accept_partial_library_document(doc_id: int, user: CurrentUser, session: Database):
    await _library_version(doc_id, user, session)
    await service.accept_partial(session, doc_id, user)
    result = await service.get_attachment(session, doc_id, user)
    await session.commit()
    return result


@router.get("")
async def list_attachments(user: CurrentUser, session: Database):
    return await service.list_attachments(session, user)


@router.get("/shares")
async def list_shares(user: CurrentUser, session: Database, attachment_id: int | None = None):
    return await service.list_shares(session, user, doc_id=attachment_id)


@router.get("/share-targets")
async def share_targets(user: CurrentUser, session: Database, q: str = ""):
    """공유할 사람·부서 찾기."""
    people = await session.execute(select(User.id, User.name, Dept.name).join(Dept, Dept.id == User.dept_id).where(
        User.is_active, User.id != user.id, or_(User.name.contains(q, autoescape=True), Dept.name.contains(q, autoescape=True)))
        .order_by(User.name).limit(50))
    depts = await session.execute(select(Dept.id, Dept.name).where(Dept.name.contains(q, autoescape=True)).order_by(Dept.name))
    return {"users": [{"id": i, "name": name, "dept_name": dept} for i, name, dept in people],
            "depts": [{"id": i, "name": name} for i, name in depts]}


@router.post("/shares/{share_id}/revoke", status_code=204)
async def revoke(share_id: int, body: RevokeIn, user: CurrentUser, session: Database):
    await service.revoke_share(session, share_id, user, body.reason)
    await session.commit()


@router.get("/{attachment_id}")
async def get_attachment(attachment_id: int, user: CurrentUser, session: Database):
    return await service.get_attachment(session, attachment_id, user)


@router.post("/{attachment_id}/accept-partial")
async def accept_partial(attachment_id: int, user: CurrentUser, session: Database):
    await service.accept_partial(session, attachment_id, user)
    result = await service.get_attachment(session, attachment_id, user)
    await session.commit()
    return result


@router.post("/{attachment_id}/shares", status_code=202)
async def share(attachment_id: int, body: ShareIn, user: CurrentUser, session: Database):
    created = await service.request_share(session, attachment_id, user, user_id=body.user_id, dept_id=body.dept_id)
    await session.commit()
    return {"id": created.id, "status": created.status}


@router.delete("/{attachment_id}", status_code=204)
async def delete(attachment_id: int, user: CurrentUser, session: Database):
    await service.remove(session, attachment_id, user)
    await session.commit()
