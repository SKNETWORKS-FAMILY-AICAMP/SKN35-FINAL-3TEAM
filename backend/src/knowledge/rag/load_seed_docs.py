# -*- coding: utf-8 -*-
"""내규 폴더를 팀 DB 에 한 번에 넣는다 (문서마다 1~5단계).

    cd backend/src
    python -m knowledge.rag.load_seed_docs ../../data/seed_docs/ibk            # 실제로 넣기
    python -m knowledge.rag.load_seed_docs ../../data/seed_docs/ibk --dry-run  # DB 없이 파싱·청킹만 (조각 수 확인)

필요한 환경변수: DATABASE_URL, EMBEDDING_MODEL_PATH(KURE-v3), (PDF면) PARSER_MODELS_DIR. 선택: RAG_DEVICE=cuda.
소유자: --owner-login (기본 admin) 사용자와 그 부서. 공개 범위 company · 보안등급 1 · 분류 '내규'.
파일 이름 '제목_YYYY-MM-DD.확장자' → 제목·시행일. 같은 파일이 이미 있으면 건너뜀(여러 번 돌려도 안전).
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import os
import re
import sys
import time
from pathlib import Path

NAME = re.compile(r"^(?P<title>.+?)_(?P<date>\d{4}-\d{2}-\d{2})$")


def meta_of(path: Path):
    from knowledge.rag.step5_store import DocMeta
    m = NAME.match(path.stem)
    if m:
        return DocMeta(title=m["title"].strip(), effective_date=dt.date.fromisoformat(m["date"]))
    return DocMeta(title=path.stem)


def _engine():
    """팀 엔진(psycopg). psycopg 가 없고 asyncpg 만 있는 환경이면 asyncpg 로."""
    from sqlalchemy.ext.asyncio import create_async_engine
    from db.engine import database_url
    url = database_url()
    try:
        import psycopg  # noqa: F401
    except ImportError:
        url = url.replace("postgresql+psycopg://", "postgresql+asyncpg://").replace("sslmode=", "ssl=")
        url = re.sub(r"[&?]channel_binding=[^&]*", "", url)
    return create_async_engine(url, pool_pre_ping=True)


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--owner-login", default="admin")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", nargs="*", help="파일 이름 일부로 골라 넣기")
    a = ap.parse_args()
    files = sorted(p for p in Path(a.folder).iterdir() if p.is_file() and not p.name.startswith("."))
    if a.only:
        files = [p for p in files if any(k in p.name for k in a.only)]
    print(f"파일 {len(files)}개", flush=True)

    if a.dry_run:
        import json
        from knowledge.rag.step1_parse import parse_file
        from knowledge.rag.step2_chunk import chunk_parsed
        for i, p in enumerate(files, 1):
            r = parse_file(p)
            pieces = chunk_parsed(json.loads(r.parsed_json)) if r.status == "ok" else []
            title = pieces[0].heading[0] if pieces and pieces[0].heading else ""
            print(f"[{i}/{len(files)}] {p.name} {r.status} 조각 {len(pieces)} 제목 '{title}' {r.reason}", flush=True)
        return

    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from db.models import User
    from knowledge.rag.pipeline import ingest_file
    from knowledge.rag.step4_embed import KureEmbedder
    engine = _engine()
    Session = async_sessionmaker(engine, expire_on_commit=False)
    async with Session() as s:
        owner = (await s.execute(select(User).where(User.login_id == a.owner_login))).scalars().first()
        if owner is None:
            raise SystemExit(f"소유자 '{a.owner_login}' 가 DB 에 없습니다.")
    emb = KureEmbedder()
    t_all, total = time.time(), 0
    for i, p in enumerate(files, 1):
        t0 = time.time()
        async with Session() as s, s.begin():          # 문서마다 따로 커밋 (중간에 멈춰도 넣은 것은 남음)
            r = await ingest_file(s, p, owner_user_id=owner.id, owner_dept_id=owner.dept_id, meta=meta_of(p),
                                  embedder=emb, storage_path=f"seed_docs/{Path(a.folder).name}/{p.name}")
        total += r["chunks"] if r["new"] else 0
        print(f"[{i}/{len(files)}] {p.name} {r['status']} 조각 {r['chunks']} {'새로 넣음' if r['new'] else '이미 있음'} "
              f"doc {r['doc_id']} ({time.time() - t0:.0f}초) {r['reason']}", flush=True)
    await engine.dispose()
    print(f"끝: 새 조각 {total}개, {(time.time() - t_all) / 60:.1f}분", flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        from dotenv import load_dotenv
        load_dotenv(Path(__file__).resolve().parents[3] / ".env")
    except ImportError:
        pass
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)  # Windows 기본 루프로는 psycopg 가 DB 에 붙지 못한다
