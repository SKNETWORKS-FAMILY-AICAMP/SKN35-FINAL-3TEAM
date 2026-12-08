"""시장 데이터 MCP 서버. 외부 API(ECOS) 접근·인증키와 시장 DB 연결은 이 프로세스에만 둔다.

흐름: (관리자 쪽) 매일 아침 수집 → 시장 DB → (직원) 조회·리포트.
- market_snapshot: 기준일의 금리·환율 (시장 DB 의 accepted 값만). 직원 채팅·리포트가 쓴다
- market_history: 기간의 날짜별 값. 직원 '금리·환율' 화면이 쓴다
- collect_market_data: ECOS 에서 받아 시장 DB 에 넣는다. 플랫폼 예약 실행·관리자 "지금 수집"이 부른다
- market_fetches · market_held_values · review_market_value: 관리자 '시장 데이터' 화면 (수집 기록, 급변 보류 확인)
관리자 도구는 플랫폼이 관리자 확인을 한 뒤에만 부른다 (이 서버는 Bearer 토큰으로 플랫폼만 받는다).
리포트 작성·저장은 플랫폼이 한다.
"""

from __future__ import annotations

import os
import secrets
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from .ecos import MarketError
from .service import MarketService, number

Owner = Annotated[str, Field(min_length=1, max_length=64, description="플랫폼이 로그인 사용자 ID로 채움")]
Day = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$", description="YYYY-MM-DD")]


def _plain(row: dict) -> dict:
    """DB 행을 JSON 으로 (날짜·시각은 ISO 문자열, 금액은 소수 둘째 자리)."""
    out = {}
    for key, value in row.items():
        if hasattr(value, "isoformat"):
            value = value.isoformat()
        elif key in ("value", "current", "previous") and value is not None:
            value = number(value)
        out[key] = value
    return out


def build_server(service: MarketService, store=None, collector=None) -> MCPServer:
    """store: 시장 DB (관리자 도구용). collector: 수집·적재 함수 (days → 결과)."""
    server = MCPServer("market", version="0.2.0",
                       instructions="사내 시장 DB(매일 아침 ECOS 수집)의 환율·기준금리 조회와 수집·관리. 보고서 작성·저장은 플랫폼이 한다.")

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
            """ECOS 에서 최근 days 일을 받아 시장 DB 에 넣는다. 급변 값은 보류, 같은 값은 그대로."""
            try:
                return await collector(days)
            except MarketError as exc:
                raise ToolError(str(exc)) from exc

    if store is not None:
        @server.tool()
        async def market_fetches(limit: Annotated[int, Field(ge=1, le=200)] = 30) -> dict:
            """최근 수집 기록 (성공·빈 응답·오류). 관리자 화면용."""
            return {"fetches": [_plain(row) for row in await store.recent_fetches(limit)]}

        @server.tool()
        async def market_held_values() -> dict:
            """급변으로 보류된 값과 그날 쓰는 값·직전 값. 관리자 화면용."""
            return {"held": [_plain(row) for row in await store.held_values()]}

        @server.tool()
        async def review_market_value(value_id: Annotated[int, Field(ge=1)], action: Literal["approve", "discard"],
                                      reviewer_id: Owner) -> dict:
            """보류 값 확인. approve = 이 값을 씀(그날 기존 값은 정정 표시), discard = 쓰지 않고 기록만 남김."""
            note = f"급변 보류 값 {'승인' if action == 'approve' else '버림'} (관리자 {reviewer_id})"
            result = await store.review_held(value_id, action == "approve", note)
            if result is None:
                raise ToolError("이미 확인했거나 없는 보류 값입니다.")
            return _plain(result)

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


def build_http_app(service: MarketService, token: str | None = None, *, host: str = "127.0.0.1", store=None,
                   collector=None):
    app = build_server(service, store, collector).streamable_http_app(host=host)
    if token:
        app.add_middleware(BearerTokenMiddleware, token=token)
    return app


def main():
    import uvicorn

    from .collect import DbProvider, collect_and_load, pg_store_from_env
    from .ecos import collect_provider_from_env

    store = pg_store_from_env()  # DATABASE_URL 이 없으면 여기서 멈춘다: 조회·수집 모두 시장 DB 를 쓴다
    host, port = os.environ.get("MARKET_MCP_HOST", "127.0.0.1"), int(os.environ.get("MARKET_MCP_PORT", "8002"))
    service = MarketService(DbProvider(store))  # 리포트 저장소 없음: 리포트는 플랫폼이 보관한다

    async def collector(days: int) -> dict:
        return await collect_and_load(collect_provider_from_env(), store, days=days)

    mode = os.environ.get("MARKET_COLLECT_MODE", "live").strip().lower() or "live"
    print(f"[market-mcp] 시장 DB 조회 · 수집 {mode} · http://{host}:{port}/mcp", flush=True)
    uvicorn.run(build_http_app(service, os.environ.get("MARKET_MCP_TOKEN"), host=host, store=store, collector=collector),
                host=host, port=port)


if __name__ == "__main__":
    main()
