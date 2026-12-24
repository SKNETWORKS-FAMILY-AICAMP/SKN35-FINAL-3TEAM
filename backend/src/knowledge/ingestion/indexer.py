# -*- coding: utf-8 -*-
"""색인: 파서 결과 → 청크 → 임베딩 → chunk 표.

- 권한 3개(owner_dept_id, scope, security_grade)는 doc 에서 읽어 청크마다 물려준다.
- 같은 문서 버전을 다시 색인하면 그 버전의 기존 청크를 지우고 새로 넣는다 (작업을 다시 해도 안전하다).
- 커밋은 부르는 쪽이 한다.
"""
from __future__ import annotations

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import Chunk, Doc, DocVersion


def build_chunks(parsed: dict) -> list[dict]:
    """(스레드에서 실행) 파서 결과 → 청크. 벡터는 embed_chunks 가 채운다."""
    from knowledge.ingestion.chunkers import chunk_document

    return chunk_document(parsed)


def embed_chunks(chunks: list[dict], embedder) -> None:
    """(스레드에서 실행) 청크마다 벡터를 채운다."""
    for chunk, vector in zip(chunks, embedder.embed_docs([c["embed_text"] for c in chunks]), strict=True):
        chunk["embedding"] = vector


def _clean(text: str) -> str:
    return text.replace("\x00", "")  # PostgreSQL 글자 칸은 NUL 을 받지 않는다


async def replace_chunks(session: AsyncSession, doc: Doc, version: DocVersion, chunks: list[dict]) -> None:
    await session.execute(delete(Chunk).where(Chunk.doc_version_id == version.id))
    session.add_all(Chunk(
        doc_version_id=version.id, chunk_index=c["chunk_index"], page=c["page"], content=_clean(c["content"]),
        heading_path=[_clean(h) for h in c["heading_path"]] or None, embedding=c["embedding"],
        owner_dept_id=doc.owner_dept_id, scope=doc.scope, security_grade=doc.security_grade,
    ) for c in chunks)
    await session.flush()
