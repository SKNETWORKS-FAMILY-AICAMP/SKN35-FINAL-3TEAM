"""Personal collections contain references to readable documents."""

from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select

from app.routers.auth import CurrentUser, Database
from app.routers.documents import Store
from app.services.attachments import knowledge_docs, library_conditions
from app.services.auth import principal_for
from db.models import Doc, DocVersion, DocumentCollection
from knowledge.retrieval import doc_conditions, principal_access

router = APIRouter(prefix="/api/me/collections", tags=["collections"])

ItemKey = Annotated[str, StringConstraints(pattern=r"^(generated:[0-9a-f]{32}|(?:knowledge|upload):[1-9][0-9]{0,18})$")]


class CollectionIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None = None
    item_keys: list[ItemKey] = Field(default_factory=list, max_length=500)


class CollectionOut(CollectionIn):
    id: UUID
    updated_at: datetime


async def _readable_keys(session: Database, user: CurrentUser, store: Store, keys: set[str]) -> set[str]:
    visible = set()
    if any(key.startswith("generated:") for key in keys):
        visible.update(f"generated:{row['document_id']}" for row in await store.list(user.login_id))
    knowledge_ids = {int(key.split(":", 1)[1]) for key in keys if key.startswith("knowledge:")}
    knowledge_ids = {doc_id for doc_id in knowledge_ids if doc_id <= 2**63 - 1}
    if knowledge_ids:
        principal = await principal_for(session, user)
        access = principal_access(principal)
        if access is not None:  # 나에게 공유된 개인 문서도 담을 수 있다 (내 문서함의 '공유받은 문서')
            personal = knowledge_docs(principal.user_id, access.dept_id, access.security_grade, access.dept_ids,
                                      dict(access.dept_grades))
            ids = await session.scalars(select(Doc.id).join(DocVersion, DocVersion.doc_id == Doc.id).where(
                *doc_conditions(**access._asdict(), doc_ids=knowledge_ids, personal=personal), Doc.deleted_at.is_(None),
            ))
            visible.update(f"knowledge:{doc_id}" for doc_id in ids)
    upload_ids = {int(key.removeprefix("upload:")) for key in keys if key.startswith("upload:")}
    upload_ids = {doc_id for doc_id in upload_ids if doc_id <= 2**63 - 1}
    if upload_ids:
        ids = await session.scalars(select(Doc.id).where(*library_conditions(user), Doc.id.in_(upload_ids)))
        visible.update(f"upload:{doc_id}" for doc_id in ids)
    return keys & visible


def _out(row: DocumentCollection, visible: set[str]) -> CollectionOut:
    return CollectionOut(id=row.id, name=row.name, description=row.description, updated_at=row.updated_at,
                         item_keys=[key for key in row.item_keys if key in visible])


async def _owned(collection_id: UUID, user: CurrentUser, session: Database) -> DocumentCollection:
    row = await session.scalar(select(DocumentCollection).where(
        DocumentCollection.id == collection_id, DocumentCollection.user_id == user.id,
    ).with_for_update())
    if row is None:
        raise HTTPException(404, "묶음집을 찾을 수 없습니다.")
    return row


Owned = Annotated[DocumentCollection, Depends(_owned)]


@router.get("", response_model=list[CollectionOut])
async def list_collections(user: CurrentUser, session: Database, store: Store):
    rows = list(await session.scalars(select(DocumentCollection).where(DocumentCollection.user_id == user.id)
                                     .order_by(DocumentCollection.updated_at.desc(), DocumentCollection.id)))
    visible = await _readable_keys(session, user, store, {key for row in rows for key in row.item_keys})
    return [_out(row, visible) for row in rows]


async def _save(row: DocumentCollection, body: CollectionIn, user: CurrentUser, session: Database, store: Store):
    visible = await _readable_keys(session, user, store, set(body.item_keys))
    if visible != set(body.item_keys):
        raise HTTPException(422, "담을 수 없는 문서가 있습니다.")
    row.name = body.name
    row.description = body.description or None
    row.item_keys = list(dict.fromkeys(body.item_keys))
    row.updated_at = datetime.now(timezone.utc)
    session.add(row)
    await session.flush()
    result = _out(row, visible)
    await session.commit()
    return result


@router.post("", response_model=CollectionOut, status_code=201)
async def create_collection(body: CollectionIn, user: CurrentUser, session: Database, store: Store):
    return await _save(DocumentCollection(user_id=user.id), body, user, session, store)


@router.put("/{collection_id}", response_model=CollectionOut)
async def update_collection(row: Owned, body: CollectionIn, user: CurrentUser, session: Database, store: Store):
    return await _save(row, body, user, session, store)


@router.delete("/{collection_id}", status_code=204)
async def delete_collection(row: Owned, session: Database):
    await session.delete(row)
    await session.commit()
