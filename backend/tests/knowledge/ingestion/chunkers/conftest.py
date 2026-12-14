"""청커 테스트는 KURE-v3 토크나이저로 길이를 센다 → 레포 루트 .env 의 EMBEDDING_MODEL_PATH 를 읽어 둔다.
이미 정해진 환경변수는 덮지 않는다 (CHUNK_TOKENIZER 로 따로 줄 수도 있음)."""
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[5] / ".env", override=False)
