# -*- coding: utf-8 -*-
"""5단계 저장: 문서 하나를 doc · doc_version · doc_file(원본·파싱본) · chunk 표에 넣는다.

같은 문서(제목·분류·소유 부서가 같음)에 같은 파일(sha256)이 이미 있으면 건너뛴다 → 여러 번 돌려도 두 번 들어가지 않는다.
chunk.content = 조각 글(원문 그대로), chunk.heading_path = [문서 첫 줄 제목], chunk.embedding = 제목 + 조각 벡터.
"""
from __future__ import annotations

import hashlib
import mimetypes
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import Chunk, Doc, DocFile, DocVersion

MIME = {".hwp": "application/x-hwp", ".hwpx": "application/hwp+zip", ".pdf": "application/pdf"}


@dataclass
class DocMeta:
    title: str
    category: str = "내규"
    scope: str = "company"
    security_grade: int = 1
    domain: str | None = None
    effective_date: object | None = None   # datetime.date


async def store_document(session: AsyncSession, *, owner_user_id: int, owner_dept_id: int, meta: DocMeta,
                         file_name: str, original: bytes, parsed_json: bytes, parse_ok: bool,
                         pieces: list, vectors: list[list[float]], storage_path: str, chunk_title: str) -> tuple[int, int, bool]:
    """돌려줌: (doc_id, doc_version_id, 새로 넣었는지)."""
    sha = hashlib.sha256(original).hexdigest()
    doc = (await session.execute(select(Doc).where(Doc.title == meta.title, Doc.category == meta.category,
                                                   Doc.owner_dept_id == owner_dept_id, Doc.deleted_at.is_(None)))).scalars().first()
    if doc is None:
        doc = Doc(owner_user_id=owner_user_id, owner_dept_id=owner_dept_id, title=meta.title, category=meta.category,
                  scope=meta.scope, security_grade=meta.security_grade, domain=meta.domain, status="active")
        session.add(doc)
        await session.flush()
    same = (await session.execute(select(DocVersion).where(DocVersion.doc_id == doc.id, DocVersion.sha256 == sha))).scalars().first()
    if same is not None:
        return doc.id, same.id, False
    olds = (await session.execute(select(DocVersion).where(DocVersion.doc_id == doc.id))).scalars().all()
    for o in olds:
        o.is_current = False
    await session.flush()
    suffix = "." + file_name.rsplit(".", 1)[-1].lower() if "." in file_name else ""
    mime = MIME.get(suffix) or mimetypes.guess_type(file_name)[0] or "application/octet-stream"
    ver = DocVersion(doc_id=doc.id, version=max([o.version for o in olds], default=0) + 1, is_current=True,
                     file_name=file_name, mime_type=mime, storage_path=storage_path,
                     status="ready" if parse_ok and pieces else "failed", sha256=sha, effective_date=meta.effective_date)
    session.add(ver)
    await session.flush()
    session.add(DocFile(doc_version_id=ver.id, kind="original", file_name=file_name, mime_type=mime,
                        size_bytes=len(original), sha256=sha, content=original))
    session.add(DocFile(doc_version_id=ver.id, kind="parsed", file_name=file_name.rsplit(".", 1)[0] + ".json",
                        mime_type="application/json", size_bytes=len(parsed_json),
                        sha256=hashlib.sha256(parsed_json).hexdigest(), content=parsed_json))
    for p, v in zip(pieces, vectors):
        session.add(Chunk(doc_version_id=ver.id, chunk_index=p.index, page=None, content=p.text,
                          owner_dept_id=owner_dept_id, scope=meta.scope, security_grade=meta.security_grade,
                          heading_path=[chunk_title] if chunk_title else None, embedding=v))
    await session.flush()
    return doc.id, ver.id, True
