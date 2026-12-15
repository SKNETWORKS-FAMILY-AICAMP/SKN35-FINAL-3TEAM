# -*- coding: utf-8 -*-
"""RAG 입구: 문서 넣기(1~5단계)와 질문 → 조각 8개(6~7단계) → LLM 메시지(8단계).

    from knowledge.rag.pipeline import ingest_file, retrieve, build_messages
    await ingest_file(session, "내규.hwp", owner_user_id=1, owner_dept_id=1, meta=DocMeta(title="휴가규정"), embedder=emb)
    rows = await retrieve(session, "연차는 며칠이야?", dept_id=1, security_grade=1, embedder=emb, reranker=rr)
    messages = build_messages("연차는 며칠이야?", rows)   # → OpenAI 호환 LLM(라온)에 temperature=0 으로
"""
from __future__ import annotations

import asyncio
from collections.abc import Iterable
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from knowledge.rag import settings
from knowledge.rag.step1_parse import parse_file
from knowledge.rag.step2_chunk import chunk_text
from knowledge.rag.step3_title import search_text, title_of
from knowledge.rag.step5_store import DocMeta, store_document
from knowledge.rag.step6_search import vector_search
from knowledge.rag.step8_prompt import build_messages  # noqa: F401  (입구에서 같이 내보냄)


async def ingest_file(session: AsyncSession, path: str | Path, *, owner_user_id: int, owner_dept_id: int, meta: DocMeta,
                      embedder, storage_path: str | None = None) -> dict:
    p = Path(path)
    parsed = await asyncio.to_thread(parse_file, p)                                     # 1) 파싱
    ok = parsed.status == "ok" and bool(parsed.markdown.strip())
    pieces = chunk_text(parsed.markdown) if ok else []                                 # 2) 청킹
    title = title_of(parsed.markdown)                                                   # 3) 제목
    vectors = await asyncio.to_thread(embedder.embed_passages, [search_text(title, x.text) for x in pieces]) if pieces else []  # 4) 임베딩
    doc_id, ver_id, new = await store_document(                                        # 5) 저장
        session, owner_user_id=owner_user_id, owner_dept_id=owner_dept_id, meta=meta, file_name=p.name,
        original=p.read_bytes(), parsed_json=parsed.parsed_json, parse_ok=ok, pieces=pieces, vectors=vectors,
        storage_path=storage_path or p.name, chunk_title=title)
    return {"file": p.name, "status": parsed.status, "reason": parsed.reason, "chunks": len(pieces), "title": title,
            "doc_id": doc_id, "doc_version_id": ver_id, "new": new, "parser": parsed.parser_version}


async def retrieve(session: AsyncSession, question: str, *, dept_id: int | None, security_grade: int, embedder, reranker,
                   job: str | None = None, doc_ids: Iterable[int] | None = None, keep: int = settings.KEEP_K) -> list[dict]:
    qvec = await asyncio.to_thread(embedder.embed_query, question)
    rows = await vector_search(session, qvec, dept_id=dept_id, security_grade=security_grade, job=job, doc_ids=doc_ids)  # 6) 10개
    return await asyncio.to_thread(reranker.rerank, question, rows, keep)                # 7) 다시 줄 세워 8개
