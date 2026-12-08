"""이미 등록된 문서 버전의 원본·파싱본을 doc_file 표(0027)에 채운다.

    .venv/bin/python scripts/db/backfill_doc_files.py                       # data/seed_docs·STORAGE_ROOT 에서 찾기
    .venv/bin/python scripts/db/backfill_doc_files.py ~/Downloads/원본폴더    # 다른 폴더도 함께
    .venv/bin/python scripts/db/backfill_doc_files.py --dry-run              # 넣지 않고 찾은 결과만

- 파일은 이름이 아니라 내용(sha256)으로 doc_version 과 맞춘다. 내용이 같은 파일만 넣으니 다른 판이 섞이지 않는다.
- 파싱본은 그 원본을 지금 파서로 다시 읽어 만든다 (HWP·HWPX 는 1초 안팎, PDF 는 PARSER_MODELS_DIR 필요).
- 이미 둘 다 있는 버전은 건너뛴다. --force 면 다시 넣는다.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/api/src")]

from sqlalchemy import select  # noqa: E402

from scripts.db._env import load_dotenv  # noqa: E402


def _index(folders: list[Path]) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for folder in folders:
        if not folder.is_dir():
            continue
        for path in sorted(folder.rglob("*")):
            if path.is_file() and path.suffix.lower() != ".json" and not path.name.startswith("."):
                found.setdefault(hashlib.sha256(path.read_bytes()).hexdigest(), path)
    return found


async def main_async(args) -> None:
    from db.engine import dispose_engine, session_scope
    from db.models import DocVersion
    from knowledge.doc_files import has_doc_file, save_doc_files
    from knowledge.ingestion.parsers.pipeline import DocParser
    from storage.local import LocalStorage

    folders = [*args.folders, ROOT / "data" / "seed_docs", LocalStorage.from_env().root / "documents"]
    files = _index([f.expanduser() for f in folders])
    print(f"찾은 파일 {len(files)}개 (폴더 {len(folders)}곳)")
    parser = DocParser()
    done = skipped = missing = failed = 0
    async with session_scope() as s:
        versions = (await s.execute(select(DocVersion.id, DocVersion.doc_id, DocVersion.file_name, DocVersion.mime_type,
                                           DocVersion.sha256).order_by(DocVersion.doc_id, DocVersion.version))).all()
    for v in versions:
        async with session_scope() as s:
            if not args.force and await has_doc_file(s, v.id, "original") and await has_doc_file(s, v.id, "parsed"):
                skipped += 1
                continue
        path = files.get(v.sha256)
        if path is None:
            missing += 1
            print(f"  없음  doc {v.doc_id} v{v.id} {v.file_name}")
            continue
        if args.dry_run:
            done += 1
            print(f"  찾음  doc {v.doc_id} v{v.id} {v.file_name} ← {path}")
            continue
        result = await asyncio.to_thread(parser.parse, path, v.file_name)
        parsed = result.to_dict(v.id, include_docling=False) if result.status == "ok" else None
        if parsed is None:
            failed += 1
            print(f"  파싱 실패 doc {v.doc_id} {v.file_name}: {result.reason} (원본만 넣음)")
        async with session_scope() as s:
            await save_doc_files(s, v.id, file_name=v.file_name, mime_type=v.mime_type, original=path.read_bytes(),
                                 parsed=parsed)
            await s.commit()
        done += 1
        print(f"  넣음  doc {v.doc_id} v{v.id} {v.file_name}")
    print(f"넣음 {done} · 이미 있음 {skipped} · 파일 없음 {missing} · 파싱 실패 {failed}"
          + (" (dry-run: 실제로 넣지 않음)" if args.dry_run else ""))
    await dispose_engine()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folders", nargs="*", type=Path, help="원본을 찾을 폴더 (하위 폴더 포함)")
    ap.add_argument("--dry-run", action="store_true", help="넣지 않고 찾은 결과만 보여 준다")
    ap.add_argument("--force", action="store_true", help="이미 있어도 다시 넣는다")
    args = ap.parse_args()
    load_dotenv()
    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
