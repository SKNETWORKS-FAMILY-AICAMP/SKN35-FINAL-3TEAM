# -*- coding: utf-8 -*-
"""RAG 설정값. 실험에서 정한 값이 기본값이고, 모델 경로는 환경변수로 받는다."""
from __future__ import annotations

import os
from pathlib import Path

CHUNK_TOKENS = 512        # 조각 상한 (KURE-v3 토큰). 2-2 청킹 실험
SEARCH_K = 10             # 벡터 검색 후보 수. 3-3
KEEP_K = 8                # 리랭커 뒤 LLM 에 넘기는 조각 수. 3-3 (12/15 확정)
EMBED_MAX_LEN = 600       # 조각 임베딩 입력 최대 토큰 (실험과 같음: 제목 + 512 조각)
QUERY_MAX_LEN = 256       # 질문 임베딩 입력 최대 토큰
RERANK_MAX_LEN = 1024


def embedding_model_path() -> Path:
    p = os.environ.get("EMBEDDING_MODEL_PATH", "").strip()
    if not p:
        raise RuntimeError("EMBEDDING_MODEL_PATH (KURE-v3 폴더) 가 없습니다. .env 에 넣어 주세요.")
    return Path(p)


def reranker_model_path() -> Path:
    p = os.environ.get("RERANKER_MODEL_PATH", "").strip()
    if not p:
        raise RuntimeError("RERANKER_MODEL_PATH (KURE-Reranker-nano 폴더) 가 없습니다. .env 에 넣어 주세요.")
    return Path(p)


def device() -> str:
    """배포는 CPU 기준. GPU 로 돌리려면 RAG_DEVICE=cuda."""
    return os.environ.get("RAG_DEVICE", "cpu").strip() or "cpu"
