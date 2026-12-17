"""MCP 인터페이스 — 에이전트가 쓰는 메일 툴 3개. 로직은 service.py.

- 직원마다 자기 Google 계정을 연결한다 (gmail-mcp-auth --user <사번>).
- requester_id 는 LLM에게 보이지 않는다. 플랫폼이 로그인 사용자 사번으로 채운다 (manifest 의 inject).
- 검색 · 읽기는 요청자 본인 토큰으로 Gmail API 를 바로 호출한다 (본인 메일만 보임).
- 보관용 DB 동기화는 LLM 툴이 아니라 runner.py(gmail-sync)로 따로 실행한다.

실행:  uv run gmail-mcp      (GMAIL_ADAPTER=fake 면 가상 메일함, 기본은 직원 개인 Gmail)
"""

from __future__ import annotations

import sys
import os
import secrets
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from .accounts import factory
from .config import Settings
from .models import MailSearchResult, MailThread, SendResult, MailRecipientList
from .service import InvalidRequest, MailService
from .status_page import render_status_page
from .store import open_store

RequesterId = Annotated[str, Field(description="요청자 사번 (플랫폼이 채움)")]


def is_simulated(service: MailService) -> bool:
    return service.settings.adapter == "fake"


def mode_label(service: MailService) -> str:
    if is_simulated(service):
        return "가상 메일함(fake) — 실제 Gmail이 아니며 메일이 발송되지 않음"
    return "직원 개인 Gmail 계정"


def build_server(service: MailService) -> MCPServer:
    mode = mode_label(service)
    mcp = MCPServer("gmail", version="0.2.0", instructions=f"[{mode}] 내 메일 검색·읽기, 내 계정으로 메일 발송")

    @mcp.tool()
    async def list_mail_recipients(
        requester_id: RequesterId,
        candidate_ids: Annotated[list[str], Field(max_length=200, description="플랫폼이 제공하는 직원 사번 목록")],
    ) -> MailRecipientList:
        """플랫폼 수신자 선택 화면용. 연결된 직원 주소만 반환하며 메일 본문·토큰은 반환하지 않는다."""
        if not await service.store.get_account_email(requester_id):
            raise ToolError("본인 Gmail 계정을 먼저 연결해 주세요.")
        recipients = []
        own_email = await service.store.get_account_email(requester_id)
        for uid in dict.fromkeys(candidate_ids):
            if uid == requester_id:
                continue
            email = await service.store.get_account_email(uid)
            if email and email.casefold() != own_email.casefold():
                recipients.append({"user_id": uid, "email": email})
        return MailRecipientList(recipients=recipients)

    @mcp.tool()
    async def search_mail(
        requester_id: RequesterId,
        query: Annotated[str, Field(description="Gmail 검색어 (제목·보낸 사람·본문, from:·after: 같은 Gmail 연산자 가능). 비우면 최근 메일")] = "",
        max_results: Annotated[int, Field(description="최대 결과 수 (1~20)")] = 10,
    ) -> MailSearchResult:
        """내 메일함 전체에서 검색해 최근 순으로 스레드의 제목·보낸 사람·날짜·미리보기·Gmail 링크를 돌려준다. 전체 본문은 read_mail."""
        try:
            return await service.search_mail(requester_id, query, max_results)
        except InvalidRequest as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool()
    async def read_mail(
        requester_id: RequesterId,
        thread_id: Annotated[str, Field(description="search_mail 결과의 thread_id")],
    ) -> MailThread:
        """내 메일함의 메일 스레드 본문을 읽는다."""
        try:
            return await service.read_mail(requester_id, thread_id)
        except InvalidRequest as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool()
    async def send_mail(
        requester_id: RequesterId,
        to: Annotated[list[str], Field(description="받는 사람 이메일 목록")],
        subject: Annotated[str, Field(description="제목 (한 줄, 200자 이내)")],
        body: Annotated[str, Field(description="본문 (일반 텍스트)")],
        cc: Annotated[list[str] | None, Field(description="참조 이메일 목록 (선택)")] = None,
    ) -> SendResult:
        """내 메일 계정으로 메일을 보낸다. 본문 끝에 사내 AI 에이전트를 통해 보냈다는 안내가 붙는다."""
        try:
            return await service.send_mail(requester_id, to, subject, body, cc)
        except InvalidRequest as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool()
    async def account_connection_status(requester_id: str) -> dict:
        """Platform-only account status for the authenticated requester."""
        email = await service.store.get_account_email(requester_id)
        return {"connected": email is not None, "simulated": is_simulated(service)}

    @mcp.custom_route("/", methods=["GET"])
    async def status_page(request: Request) -> HTMLResponse:
        tools = [(t.name, t.description or "") for t in await mcp.list_tools()]
        return HTMLResponse(render_status_page(
            name="gmail", mode=mode, simulated=is_simulated(service),
            mcp_url=f"{str(request.base_url).rstrip('/')}/mcp", tools=tools,
        ))

    @mcp.custom_route("/health", methods=["GET"])
    async def health(_: Request) -> JSONResponse:
        return JSONResponse({
            "status": "ok",
            "server": "gmail",
            "adapter": "fake" if is_simulated(service) else "google",
            "mode": mode,
            "connected_accounts": len(await service.store.connected_users()),
        })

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


def build_http_app(service: MailService, token: str | None = None):
    app = build_server(service).streamable_http_app(host=service.settings.host)
    if token:
        app.add_middleware(BearerTokenMiddleware, token=token)
    return app


def main() -> None:
    settings = Settings.from_env()
    service = MailService(open_store(settings), factory(settings), settings)
    # 어떤 메일함에 붙었는지 시작할 때 분명히 보여준다 (환경변수가 터미널에 남아 있어 헷갈리는 경우 방지)
    print(f"[gmail-mcp] 모드: {mode_label(service)}  (GMAIL_ADAPTER={settings.adapter})", file=sys.stderr, flush=True)
    print(f"[gmail-mcp] 메일 DB: {'플랫폼 PostgreSQL' if settings.database_url else settings.db_path}", file=sys.stderr, flush=True)
    print(f"[gmail-mcp] 주소: http://{settings.host}:{settings.port}/mcp", file=sys.stderr, flush=True)
    import uvicorn

    app = build_http_app(service, token=os.environ.get("GMAIL_MCP_TOKEN"))
    uvicorn.run(app, host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
