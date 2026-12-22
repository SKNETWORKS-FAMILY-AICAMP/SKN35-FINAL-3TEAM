"""시장 데이터 MCP 서버. 외부 API(ECOS) 접근·인증키와 시장 DB 연결은 이 프로세스에만 둔다.

흐름: 조회 → 시장 DB (없는 날짜만 그때 ECOS 에서 받아 저장) → 직원 조회·리포트.
- market_snapshot: 기준일의 금리·환율 (시장 DB 의 accepted 값만). 직원 채팅·리포트가 쓴다
- market_history: 기간의 날짜별 값. 지금 부르는 곳은 없다 (직원 화면은 2026-12-08 삭제)
- collect_market_data: ECOS 에서 최근 며칠을 한꺼번에 받아 넣는다 (미리 채워 두거나 고칠 때. 지금 부르는 곳은 없다)
리포트 작성·저장은 플랫폼이 한다 (이 서버는 Bearer 토큰으로 플랫폼만 받는다).
"""

from __future__ import annotations

import asyncio
import os
import secrets
import sys
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from .ecos import MarketError
from .service import MarketService

Owner = Annotated[str, Field(min_length=1, max_length=64, description="플랫폼이 로그인 사용자 ID로 채움")]
Day = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$", description="YYYY-MM-DD")]


def build_server(service: MarketService, collector=None) -> MCPServer:
    """collector: 수집·적재 함수 (days → 결과). 없으면 조회 도구만."""
    server = MCPServer("market", version="0.2.0",
                       instructions="사내 시장 DB(없는 날짜는 조회 때 ECOS 에서 받아 저장)의 환율·기준금리 조회와 수집. 보고서 작성·저장은 플랫폼이 한다.")

    @server.tool()
    async def market_snapshot(requester_id: Owner, base_date: str | None = None) -> dict:
        """기준일의 USD·JPY(100엔)·EUR·CNY와 기준금리. 생략하면 한국 시간 오늘. 직전 관측값 대비를 코드로 계산."""
        try:
            return await service.market_snapshot(requester_id, base_date)
        except MarketError as exc:
            raise ToolError(str(exc)) from exc

    @server.tool()
    async def market_history(requester_id: Owner, start: Day, end: Day) -> dict:
        """기간(최대 400일)의 날짜별 환율·기준금리. 시장 DB 의 검사 통과 값만."""
        try:
            return await service.market_history(requester_id, start, end)
        except MarketError as exc:
            raise ToolError(str(exc)) from exc

    if collector is not None:
        @server.tool()
        async def collect_market_data(days: Annotated[int, Field(ge=1, le=400)] = 10) -> dict:
            """ECOS 에서 최근 days 일을 받아 시장 DB 에 넣는다. 같은 값은 그대로, 바뀐 값은 정정 기록을 남긴다."""
            try:
                return await collector(days)
            except MarketError as exc:
                raise ToolError(str(exc)) from exc

    @server.custom_route("/health", methods=["GET"])
    async def health(_):
        return JSONResponse({"status": "ok", "server": "market", "mode": service.provider.mode,
                             "collect": collector is not None})

    return server


class BearerTokenMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, token):
        super().__init__(app)
        self.expected = ("Bearer " + token).encode()

    async def dispatch(self, request, call_next):
        if request.url.path.startswith("/mcp") and not secrets.compare_digest(
                request.headers.get("authorization", "").encode(), self.expected):
            return JSONResponse({"detail": "MCP 인증 토큰이 필요합니다"}, status_code=401)
        return await call_next(request)


def build_http_app(service: MarketService, token: str | None = None, *, host: str = "127.0.0.1", collector=None):
    app = build_server(service, collector).streamable_http_app(host=host)
    if token:
        app.add_middleware(BearerTokenMiddleware, token=token)
    return app


def main():
    from datetime import timedelta

    import uvicorn

    from .collect import FillingProvider, collect_and_load, pg_store_from_env
    from .ecos import collect_provider_from_env

    store = pg_store_from_env()  # DATABASE_URL 이 없으면 여기서 멈춘다: 조회·수집 모두 시장 DB 를 쓴다
    host, port = os.environ.get("MARKET_MCP_HOST", "127.0.0.1"), int(os.environ.get("MARKET_MCP_PORT", "8002"))
    cooldown = timedelta(minutes=float(os.environ.get("MARKET_FILL_COOLDOWN_MINUTES", "30")))
    # 조회할 때 DB 에 없는 날짜만 ECOS 에서 받아 저장한다. 리포트 저장소 없음: 리포트는 플랫폼이 보관한다
    service = MarketService(FillingProvider(store, collect_provider_from_env(), cooldown=cooldown))

    async def collector(days: int) -> dict:
        return await collect_and_load(collect_provider_from_env(), store, days=days)

    print(f"[market-mcp] 시장 DB 조회 · 수집 ECOS · http://{host}:{port}/mcp", flush=True)
    app = build_http_app(service, os.environ.get("MARKET_MCP_TOKEN"), host=host, collector=collector)
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port))
    # psycopg(시장 DB)는 윈도에서 selector 루프가 필요하다. uvicorn.run 은 윈도에서 Proactor 루프를 써서 DB 조회가 모두 실패했다
    loop = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    asyncio.run(server.serve(), loop_factory=loop)


if __name__ == "__main__":
    main()
