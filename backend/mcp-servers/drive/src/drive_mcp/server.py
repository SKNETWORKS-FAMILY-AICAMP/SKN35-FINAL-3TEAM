"""MCP 인터페이스 — Drive 읽기 도구 3개. 로직은 service.py.

requester_id 는 LLM 에게 보이지 않는다. 플랫폼이 로그인 사용자 사번으로 채운다.

실행:  drive-mcp      (GDRIVE_ADAPTER=fake 면 가상 Drive, 기본은 직원 개인 Google 계정)
"""

from __future__ import annotations

import os
import secrets
import sys
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from .client import FileNotAvailable, GoogleDriveClient
from .config import Settings
from .fake import FakeDriveClient
from .google_auth import DriveAuthError, load_credentials
from .service import DriveFileContent, DriveFileDownload, DriveFileList, DriveService, InvalidRequest

RequesterId = Annotated[str, Field(description="요청자 사번 (플랫폼이 채움)")]


def build_service(settings: Settings) -> DriveService:
    if settings.adapter == "fake":
        return DriveService(FakeDriveClient, settings)
    if settings.adapter != "google":
        raise ValueError("GDRIVE_ADAPTER 는 google 또는 fake 여야 합니다.")
    return DriveService(lambda user_id: GoogleDriveClient(lambda: load_credentials(settings, user_id)), settings)


async def _run(action):
    try:
        return await action
    except (InvalidRequest, FileNotAvailable, DriveAuthError) as exc:
        raise ToolError(str(exc)) from exc


def build_server(service: DriveService) -> MCPServer:
    simulated = service.settings.adapter == "fake"
    mode = "가상 Drive(fake) — 실제 Google Drive 가 아님" if simulated else "직원 개인 Google 계정 (읽기 전용)"
    mcp = MCPServer("drive", version="0.1.0", instructions=f"[{mode}] 내 계정에서 볼 수 있는 Drive 파일 검색·읽기")

    @mcp.tool()
    async def search_drive(
        requester_id: RequesterId,
        query: Annotated[str, Field(description="파일 이름·본문 검색어. 비우면 최근 파일")] = "",
        max_results: Annotated[int, Field(description="최대 결과 수 (1~20)")] = 10,
    ) -> DriveFileList:
        """내 계정으로 볼 수 있는 Drive 파일을 검색한다."""
        return await _run(service.search(requester_id, query, max_results))

    @mcp.tool()
    async def list_drive_files(
        requester_id: RequesterId,
        folder_id: Annotated[str, Field(description="폴더 ID. 비우면 나에게 공유된 항목")] = "",
        max_results: Annotated[int, Field(description="최대 결과 수 (1~20)")] = 20,
    ) -> DriveFileList:
        """폴더 안의 파일 목록. 폴더 ID 를 비우면 나에게 공유된 폴더·파일 목록."""
        return await _run(service.list_files(requester_id, folder_id, max_results))

    @mcp.tool()
    async def read_drive_file(
        requester_id: RequesterId,
        file_id: Annotated[str, Field(description="검색·목록 결과의 file_id")],
    ) -> DriveFileContent:
        """파일 본문을 텍스트로 읽는다. Google 문서·시트·슬라이드와 텍스트 파일만 지원한다."""
        return await _run(service.read(requester_id, file_id))

    @mcp.tool()
    async def download_drive_file(
        requester_id: RequesterId,
        file_id: Annotated[str, Field(description="검색·목록 결과의 file_id")],
    ) -> DriveFileDownload:
        """올린 파일(PDF·DOCX·XLSX·HWP 등)의 원본. 플랫폼이 사내 파서로 읽을 때만 쓴다 (LLM 도구로 노출하지 않음)."""
        return await _run(service.download(requester_id, file_id))

    @mcp.tool()
    async def account_connection_status(requester_id: str) -> dict:
        """Platform-only account status for the authenticated requester."""
        from drive_mcp.google_auth import connected_users

        return {"connected": not simulated and requester_id in connected_users(service.settings),
                "simulated": simulated}

    @mcp.custom_route("/health", methods=["GET"])
    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "server": "drive", "adapter": "fake" if simulated else "google"})

    return mcp


class BearerTokenMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, token: str) -> None:
        super().__init__(app)
        self.expected = "Bearer " + token

    async def dispatch(self, request: Request, call_next):
        if request.url.path.startswith("/mcp") and not secrets.compare_digest(
            request.headers.get("authorization", "").encode(), self.expected.encode()
        ):
            return JSONResponse({"detail": "MCP 인증 토큰이 필요합니다"}, status_code=401)
        return await call_next(request)


def build_http_app(service: DriveService, token: str | None = None):
    # 실제 계정에 붙을 때 토큰이 없으면, 같은 PC 의 아무 프로세스나 사번만 넣어 파일을 읽을 수 있다.
    if service.settings.adapter != "fake" and not token:
        raise ValueError("실제 계정 모드에는 GDRIVE_MCP_TOKEN 이 필요합니다.")
    app = build_server(service).streamable_http_app(host=service.settings.host)
    if token:
        app.add_middleware(BearerTokenMiddleware, token=token)
    return app


def main() -> None:
    settings = Settings.from_env()
    app = build_http_app(build_service(settings), token=os.environ.get("GDRIVE_MCP_TOKEN"))
    print(f"[drive-mcp] 모드: {settings.adapter}  주소: http://{settings.host}:{settings.port}/mcp",
          file=sys.stderr, flush=True)
    import uvicorn

    uvicorn.run(app, host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
