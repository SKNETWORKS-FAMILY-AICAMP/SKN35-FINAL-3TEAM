"""청커 테스트는 KURE-v3 토크나이저로 길이를 센다 → 레포 루트 .env 의 EMBEDDING_MODEL_PATH 를 읽어 둔다.
이미 정해진 환경변수는 덮지 않는다 (CHUNK_TOKENIZER 로 따로 줄 수도 있음).
토크나이저가 없는 곳(배포 전 시험)에서는 길이를 세는 테스트만 건너뛴다."""
import os
from pathlib import Path

import pytest
from dotenv import load_dotenv

from knowledge.ingestion.chunkers import tokens

load_dotenv(Path(__file__).resolve().parents[5] / ".env", override=False)


@pytest.fixture(autouse=True)
def _skip_without_tokenizer(monkeypatch):
    if not (os.environ.get("CHUNK_TOKENIZER") or os.environ.get("EMBEDDING_MODEL_PATH")):
        monkeypatch.setattr(tokens, "_tok", lambda: pytest.skip("KURE-v3 토크나이저 없음"))
