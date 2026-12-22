"""문서 받기: 원본을 DB 에 저장하고 적재 작업을 줄에 넣는다. 파싱은 app/ingest_worker.py 가 한다."""

from __future__ import annotations

import asyncio
import hashlib
import mimetypes
from pathlib import Path

from fastapi import HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.uploads import MAX_UPLOAD_BYTES, check_upload
from db.models import Doc, DocFile, DocVersion, IngestJob, User

ATTACHMENT_PRIORITY = 0  # 기다리는 사람이 있으니 먼저
LIBRARY_PRIORITY = 10
PERSONAL = "personal"
UNKNOWN_GRADE = 5  # 아직 판단하지 않은 첨부는 가장 높은 등급으로 본다 (middleware.yaml doc_label.unknown_grade 와 같은 뜻)


async def read_upload(file: UploadFile) -> tuple[str, bytes]:
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    try:
        return check_upload(file.filename or "", data)[0], data
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


async def register(session: AsyncSession, owner: User, filename: str, data: bytes, *, scope: str, category: str,
                   security_grade: int, title: str | None = None, owner_dept_id: int | None = None) -> Doc:
    """문서·버전·원본·작업을 한 트랜잭션에 넣는다. 커밋은 부르는 쪽이 한다."""
    digest = await asyncio.to_thread(lambda: hashlib.sha256(data).hexdigest())
    mime = (mimetypes.guess_type(filename)[0] or "application/octet-stream")[:100]
    doc = Doc(owner_user_id=owner.id, owner_dept_id=owner_dept_id or owner.dept_id, title=title or Path(filename).stem, category=category,
              scope=scope, security_grade=security_grade)
    session.add(doc)
    await session.flush()
    version = DocVersion(doc_id=doc.id, version=1, file_name=filename, mime_type=mime, sha256=digest,
                         storage_path="doc_file")  # 파일은 디스크가 아니라 doc_file 표에 있다 (API 와 워커가 다른 기계여도 되게)
    session.add(version)
    await session.flush()
    session.add_all([
        DocFile(doc_version_id=version.id, kind="original", file_name=filename, mime_type=mime, size_bytes=len(data),
                sha256=digest, content=data),
        IngestJob(doc_version_id=version.id, priority=ATTACHMENT_PRIORITY if scope == PERSONAL else LIBRARY_PRIORITY),
    ])
    await session.flush()
    await session.refresh(doc)
    return doc
