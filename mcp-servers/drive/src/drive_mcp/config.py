"""환경변수 설정. 비밀값·토큰 내용은 로그에 출력하지 않는다."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# mcp-servers/drive/ — 개발 환경 기본 비밀 파일 위치 (.secrets/ 는 .gitignore)
PACKAGE_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SECRETS_DIR = PACKAGE_ROOT / ".secrets"


@dataclass(frozen=True)
class Settings:
    adapter: str = "google"  # google(직원 개인 Google 계정) | fake(가상 Drive, 테스트·로컬 시연)
    credentials_file: Path = DEFAULT_SECRETS_DIR / "credentials.json"  # OAuth 클라이언트 (데스크톱 앱)
    tokens_dir: Path = DEFAULT_SECRETS_DIR / "tokens"  # 직원별 Drive 토큰 <user_id>.json
    host: str = "127.0.0.1"
    port: int = 8003  # FastAPI 8000 · Gmail 8001 · 시장 8002
    max_results: int = 20
    max_read_chars: int = 20_000  # read_drive_file 이 돌려주는 본문 길이 (LLM 컨텍스트 보호)
    max_file_bytes: int = 2 * 1024 * 1024  # 이보다 큰 일반 파일은 내려받지 않는다
    max_download_bytes: int = 20 * 1024 * 1024  # download_drive_file(플랫폼 파서용 원본) 상한. 채팅 첨부 상한과 같다

    @classmethod
    def from_env(cls) -> Settings:
        e = os.environ.get
        return cls(
            adapter=e("GDRIVE_ADAPTER", cls.adapter),
            credentials_file=Path(e("GDRIVE_CREDENTIALS_FILE", str(cls.credentials_file))),
            tokens_dir=Path(e("GDRIVE_TOKENS_DIR", str(cls.tokens_dir))),
            host=e("GDRIVE_MCP_HOST", cls.host),
            port=int(e("GDRIVE_MCP_PORT", str(cls.port))),
            max_read_chars=int(e("GDRIVE_MAX_READ_CHARS", str(cls.max_read_chars))),
            max_file_bytes=int(e("GDRIVE_MAX_FILE_BYTES", str(cls.max_file_bytes))),
            max_download_bytes=int(e("GDRIVE_MAX_DOWNLOAD_BYTES", str(cls.max_download_bytes))),
        )
