# -*- coding: utf-8 -*-
"""구조 기반 청킹: 파서 결과 JSON(parsed/{id}.json) → 청크(chunks/{id}.jsonl).

    from knowledge.ingestion.chunkers import Config, chunk_document, chunk_file, for_prompt
    chunks = chunk_file("원본폴더/parsed/123.json")          # 원본폴더/chunks/123.jsonl 도 저장
    chunks = chunk_document(parsed_dict, Config(max_tokens=1024), perms={"scope": ..., "security_level": ...})
    p = for_prompt(parsed_dict)                              # 프롬프트용: 짧으면 마크다운 통째로

  marks.py   번호 기호 알아보기 (조·장·①·1.·가. …)
  tree.py    elements → 섹션 나무
  build.py   나무 → 청크 (나누기·합치기·표·각주)
  tables.py  표 → 마크다운·행 풀어쓰기·행 묶음
  tokens.py  KURE-v3 토크나이저로 길이 세기
"""
from __future__ import annotations

import json
from pathlib import Path

from knowledge.ingestion.chunkers.build import Config, chunk_document, for_prompt  # noqa: F401


def chunk_file(parsed_path, cfg: Config | None = None, perms: dict | None = None, save: bool = True) -> list[dict]:
    """parsed/{id}.json 을 읽어 청킹하고, save 면 같은 원본 폴더의 chunks/{id}.jsonl 로 저장한다."""
    p = Path(parsed_path)
    parsed = json.loads(p.read_text(encoding="utf-8"))
    chunks = chunk_document(parsed, cfg, perms)
    if save:
        doc_id = parsed.get("document_version_id") or p.stem
        out = p.parent.parent / "chunks" / f"{doc_id}.jsonl"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in chunks), encoding="utf-8")
    return chunks
