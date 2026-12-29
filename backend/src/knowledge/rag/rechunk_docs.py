# -*- coding: utf-8 -*-
"""이미 넣은 문서의 조각만 지금 청커(step2)로 다시 만든다. doc · doc_version · doc_file 은 그대로 두고 chunk 만 바꾼다.

    cd backend/src
    python -m knowledge.rag.rechunk_docs --category 내규 --dry-run   # DB 를 바꾸지 않고 조각 수만 (지금 수 → 새 수)
    python -m knowledge.rag.rechunk_docs --category 내규             # 실제로 바꾸기 (문서마다 따로 커밋)

현재 버전(is_current)에 보관한 파싱 JSON(doc_file kind='parsed')으로 청킹 → 임베딩 → 그 버전 조각 지우고 새로 넣기. 다시 파싱하지 않는다.
필요한 환경변수: DATABASE_URL, EMBEDDING_MODEL_PATH. 선택: RAG_DEVICE=cuda.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--category", default="내규")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    from sqlalchemy import func, select
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from db.models import Chunk, Doc, DocFile, DocVersion
    from knowledge.rag.load_seed_docs import _engine
    from knowledge.rag.step2_chunk import chunk_parsed
    from knowledge.rag.step5_store import replace_chunks
    engine = _engine()
    Session = async_sessionmaker(engine, expire_on_commit=False)
    async with Session() as s:
        ids = (await s.execute(select(DocVersion.id).join(Doc, Doc.id == DocVersion.doc_id)
                               .where(Doc.category == a.category, Doc.deleted_at.is_(None), DocVersion.is_current.is_(True))
                               .order_by(DocVersion.id))).scalars().all()
    print(f"분류 '{a.category}' 현재 버전 {len(ids)}개", flush=True)
    emb = None if a.dry_run else __import__("knowledge.rag.step4_embed", fromlist=["KureEmbedder"]).KureEmbedder()
    t_all, old_total, new_total = time.time(), 0, 0
    for i, vid in enumerate(ids, 1):
        t0 = time.time()
        async with Session() as s, s.begin():          # 문서마다 따로 커밋
            ver = await s.get(DocVersion, vid)
            doc = await s.get(Doc, ver.doc_id)
            raw = (await s.execute(select(DocFile.content).where(DocFile.doc_version_id == vid, DocFile.kind == "parsed"))).scalars().first()
            old = (await s.execute(select(func.count(Chunk.id)).where(Chunk.doc_version_id == vid))).scalar_one()
            if raw is None:
                print(f"[{i}/{len(ids)}] {doc.title} 파싱 JSON 없음 — 건너뜀", flush=True)
                continue
            pieces = chunk_parsed(json.loads(bytes(raw).decode("utf-8")))
            if not a.dry_run:
                vectors = await asyncio.to_thread(emb.embed_passages, [p.embed_text for p in pieces]) if pieces else []
                await replace_chunks(s, ver, doc, pieces, vectors)
        old_total += old
        new_total += len(pieces)
        print(f"[{i}/{len(ids)}] {doc.title} 조각 {old} → {len(pieces)} ({time.time() - t0:.0f}초)", flush=True)
    await engine.dispose()
    print(f"끝{' (dry-run, DB 안 바꿈)' if a.dry_run else ''}: 조각 {old_total} → {new_total}, {(time.time() - t_all) / 60:.1f}분", flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        from dotenv import load_dotenv
        load_dotenv(Path(__file__).resolve().parents[3] / ".env")
    except ImportError:
        pass
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)  # Windows 기본 루프로는 psycopg 가 DB 에 붙지 못한다
