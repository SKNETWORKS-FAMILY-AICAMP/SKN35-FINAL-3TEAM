# -*- coding: utf-8 -*-
"""길이 세기: 임베딩 모델(KURE-v3) 토크나이저로 센 토큰 수. 모델 본체 없이 tokenizer.json 만 쓴다.

경로: 환경변수 CHUNK_TOKENIZER (tokenizer.json 파일) → 없으면 EMBEDDING_MODEL_PATH(KURE-v3 폴더)/tokenizer.json.
(옛 실험 폴더의 'chunk and RAG/models/...' 기본 경로는 새 레포에 없어서 .env 의 임베딩 모델 경로를 쓴다. 12-14)
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

def _path() -> Path:
    if os.environ.get("CHUNK_TOKENIZER"):
        return Path(os.environ["CHUNK_TOKENIZER"])
    if os.environ.get("EMBEDDING_MODEL_PATH"):
        return Path(os.environ["EMBEDDING_MODEL_PATH"]) / "tokenizer.json"
    raise RuntimeError("청커 토크나이저 경로가 없다: CHUNK_TOKENIZER 또는 EMBEDDING_MODEL_PATH 를 정해 주세요")


@lru_cache(maxsize=1)
def _tok():
    from tokenizers import Tokenizer
    return Tokenizer.from_file(str(_path()))


@lru_cache(maxsize=50000)
def count(text: str) -> int:
    """특수 토큰 없이 센 토큰 수 (임베딩 때 붙는 'passage: ' 몇 토큰은 상한 여유로 본다)."""
    return len(_tok().encode(text, add_special_tokens=False).ids)


def cut(text: str, limit: int) -> list[str]:
    """문장 하나가 상한보다 길 때만 쓰는 마지막 수단: 토큰 limit 개씩 글자 위치로 자른다."""
    enc = _tok().encode(text, add_special_tokens=False)
    offs = enc.offsets
    out, start = [], 0
    for k in range(limit, len(offs), limit):
        end = offs[k][0]
        out.append(text[start:end].strip())
        start = end
    out.append(text[start:].strip())
    return [x for x in out if x]
