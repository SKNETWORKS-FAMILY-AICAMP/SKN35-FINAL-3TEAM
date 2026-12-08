"""사내 문서 목록 API (화면 '사내 문서'). 1단계: 로그인한 사람이 볼 수 있는 전사 공개 문서만.

DOC_STORE=db 일 때만 팀 DB 에서 읽는다. 아니면(file) 문서 검색이 예시 파일을 쓰므로 목록을 내지 않는다 (enabled=false).
'내 문서'(에이전트가 만든 PDF·DOCX, /api/documents) 와는 다른 것이다.
"""
from __future__ import annotations

import asyncio
import logging
import mimetypes
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import func, select

from contracts.permission import Principal
from db.models import Chunk, Doc, DocVersion
from knowledge.catalog import list_company_docs
from knowledge.retrieval import principal_access
from routers.deps import current_user
from routers.page_permissions import require_features
from services.uploads import MAX_UPLOAD_BYTES
from storage.local import LocalStorage

router = APIRouter(tags=["knowledge"])
log = logging.getLogger(__name__)
ADMIN_DOCS = "/api/admin/knowledge/docs"
Category = Literal["내규", "매뉴얼", "상품", "법령", "공문"]
SUFFIXES = {".hwp", ".hwpx", ".pdf", ".docx", ".png", ".jpg", ".jpeg", ".txt", ".md"}


def _session_factory():
    from db.engine import session_scope
    return session_scope()


def doc_store_is_db() -> bool:
    return os.environ.get("DOC_STORE", "file").strip().lower() == "db"


class KnowledgeDocOut(BaseModel):
    doc_id: int
    title: str
    category: str
    file_name: str
    registered_at: datetime
    chunks: int


class KnowledgeDocsOut(BaseModel):
    enabled: bool  # false = DOC_STORE=db 가 아니라 팀 DB 문서를 쓰지 않음
    docs: list[KnowledgeDocOut]


@router.get("/api/knowledge/docs", response_model=KnowledgeDocsOut, dependencies=[Depends(require_features("knowledge"))])
async def company_docs(user: Principal = Depends(current_user)) -> KnowledgeDocsOut:
    if not doc_store_is_db():
        return KnowledgeDocsOut(enabled=False, docs=[])
    access = principal_access(user)
    if access is None:  # 보안등급이 없는 사용자는 아무 문서도 못 본다 (검색과 같음)
        return KnowledgeDocsOut(enabled=True, docs=[])
    async with _session_factory() as session:
        docs = await list_company_docs(session, security_grade=access[1])
    return KnowledgeDocsOut(enabled=True, docs=[KnowledgeDocOut(**d) for d in docs])


def admin_doc_user(user: Principal = Depends(current_user)) -> Principal:
    if "admin" not in user.roles or user.attributes.get("user_pk") is None:
        raise HTTPException(403, "로그인한 관리자만 사내 문서를 관리할 수 있습니다.")
    if not doc_store_is_db():
        raise HTTPException(503, "사내 문서 관리에는 DOC_STORE=db 설정이 필요합니다.")
    return user


class AdminDocOut(BaseModel):
    doc_id: int
    title: str
    category: str
    scope: str
    security_grade: int
    status: str
    file_name: str | None
    ready: bool
    domain: str | None = None
    version: int | None = None
    registered_at: datetime | None = None
    chunks: int = 0


@router.get(ADMIN_DOCS, response_model=list[AdminDocOut], dependencies=[Depends(admin_doc_user)])
async def admin_docs():
    chunk_count = (select(func.count(Chunk.id)).where(Chunk.doc_version_id == DocVersion.id)
                   .correlate(DocVersion).scalar_subquery())
    async with _session_factory() as session:
        rows = (await session.execute(
            select(Doc.id.label("doc_id"), Doc.title, Doc.category, Doc.scope, Doc.security_grade,
                   Doc.status, Doc.domain, DocVersion.file_name, DocVersion.version, DocVersion.registered_at,
                   DocVersion.status.label("version_status"), func.coalesce(chunk_count, 0).label("chunks"))
            .outerjoin(DocVersion, (DocVersion.doc_id == Doc.id) & DocVersion.is_current.is_(True))
            .where(Doc.deleted_at.is_(None))
            .order_by(Doc.title, Doc.id)
        )).mappings().all()
    return [AdminDocOut(**{key: value for key, value in row.items() if key != "version_status"},
                        ready=row["version_status"] == "ready") for row in rows]


@router.post(ADMIN_DOCS, status_code=201)
async def add_admin_doc(file: UploadFile, category: Category = Form(...),
                        title: str = Form(max_length=255),
                        security_grade: int = Form(ge=1, le=5),
                        user: Principal = Depends(admin_doc_user)):
    from knowledge.ingestion.embedders import KureEmbedder
    from knowledge.ingestion.indexer import index_doc_version
    from knowledge.ingestion.parsers.pipeline import DocParser

    title = title.strip()
    name = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    suffix = Path(name).suffix.lower()
    if not title or len(name) > 255 or suffix not in SUFFIXES:
        raise HTTPException(422, "제목과 지원되는 문서 파일을 확인해 주세요.")
    try:
        data = await file.read(MAX_UPLOAD_BYTES + 1)
    finally:
        await file.close()
    if not data:
        raise HTTPException(422, "빈 파일은 등록할 수 없습니다.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "문서는 최대 20MB까지 등록할 수 있습니다.")

    storage = LocalStorage.from_env()
    key = f"documents/uploads/{uuid4().hex}/original{suffix}"
    parsed_key = None
    committed = False
    try:
        stored = await asyncio.to_thread(storage.save, key, data)
        local = storage.local_path(key)
        result = await asyncio.to_thread(DocParser().parse, local, name)
        if result.status != "ok":
            raise HTTPException(422, "문서 내용을 읽을 수 없습니다. 파일과 서버 파서 설정을 확인해 주세요.")
        model = os.environ.get("EMBEDDING_MODEL_PATH")
        tokenizer = os.environ.get("CHUNKER_TOKENIZER_PATH") or (str(Path(model) / "tokenizer.json") if model else None)
        embedder = await asyncio.to_thread(KureEmbedder)
        async with _session_factory() as session:
            doc = Doc(title=title, category=category, scope="company", security_grade=security_grade,
                      owner_user_id=user.attributes["user_pk"], owner_dept_id=user.attributes["dept_id"])
            session.add(doc)
            await session.flush()
            version = DocVersion(doc_id=doc.id, version=1, is_current=True, file_name=name,
                                 storage_path=key, sha256=stored.sha256,
                                 mime_type=mimetypes.guess_type(name)[0] or "application/octet-stream")
            session.add(version)
            await session.flush()
            parsed_key = f"{key.rsplit('/', 1)[0]}/parsed/{version.id}.json"
            await asyncio.to_thread(result.save_beside, local, version.id, include_docling=False)
            version.parsed_path = parsed_key
            count = await index_doc_version(session, version.id, result.to_dict(version.id, include_docling=False),
                                            embedder=embedder, tokenizer_path=tokenizer)
            if not count:
                raise HTTPException(422, "검색할 수 있는 문서 내용이 없습니다.")
            await session.commit()
            committed = True
        return {"doc_id": doc.id}
    except HTTPException:
        raise
    except Exception:
        log.exception("사내 문서 등록 실패")
        raise HTTPException(500, "문서를 등록하지 못했습니다. 서버의 저장소와 색인 설정을 확인해 주세요.") from None
    finally:
        if not committed:
            for path in filter(None, (parsed_key, key)):
                try:
                    storage.delete(path)
                except OSError:
                    log.exception("등록 실패 파일 정리 오류")


@router.delete(ADMIN_DOCS + "/{doc_id}", status_code=204, dependencies=[Depends(admin_doc_user)])
async def delete_admin_doc(doc_id: int):
    async with _session_factory() as session:
        doc = await session.get(Doc, doc_id, with_for_update=True)
        if doc is None or doc.deleted_at is not None:
            raise HTTPException(404, "문서를 찾을 수 없습니다.")
        doc.status = "retired"
        doc.deleted_at = datetime.now(timezone.utc)
        await session.commit()
