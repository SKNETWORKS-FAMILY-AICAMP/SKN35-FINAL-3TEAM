# -*- coding: utf-8 -*-
"""1단계 파싱: 파일 → 팀 파서(knowledge.ingestion.parsers) → 마크다운 글.

RAG 는 마크다운 글(markdown)로 청킹한다(실험 기준). 구조 JSON(elements)도 같이 받아 doc_file 'parsed' 로 보관해,
나중에 구조 기반 청커(knowledge.ingestion.chunkers)로 바꿀 때 다시 파싱하지 않게 한다.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass
class Parsed:
    file_name: str
    status: str            # ok / rejected / failed
    reason: str
    markdown: str
    parsed_json: bytes     # ParseResult.to_dict(include_docling=False) 를 JSON 으로
    parser_version: str


@lru_cache(maxsize=1)
def _parser():
    from knowledge.ingestion.parsers import DocParser
    return DocParser(models_dir=os.environ.get("PARSER_MODELS_DIR") or None, timeout=3600.0)


def parse_file(path: str | Path) -> Parsed:
    from knowledge.ingestion.parsers.pipeline import PARSER_VERSION
    p = Path(path)
    r = _parser().parse(str(p))
    data = json.dumps(r.to_dict(include_docling=False), ensure_ascii=False, default=str).encode("utf-8")
    return Parsed(p.name, r.status, r.reason or "", r.markdown or "", data, PARSER_VERSION)
