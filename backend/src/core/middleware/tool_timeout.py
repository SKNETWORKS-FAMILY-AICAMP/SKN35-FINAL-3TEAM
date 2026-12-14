"""툴 1회 실행 시간 제한.

툴의 metadata["timeout"](초)을 쓰고, 없으면 설정의 기본값을 쓴다. metadata["timeout"] 이 None 이면 제한하지 않는다.
시간이 지나면 실행을 끊고 오류 ToolMessage 를 돌려준다. 이미 오래 기다린 호출이라 다시 시도하지 않는다.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable

from langchain.agents.middleware import AgentMiddleware, ToolCallRequest
from langchain_core.messages import ToolMessage
from langgraph.types import Command

TIMEOUT_TEXT = "도구 실행이 {seconds:g}초 안에 끝나지 않아 중단했습니다."


class ToolTimeoutMiddleware(AgentMiddleware):
    name = "tool_timeout"

    def __init__(self, default_seconds: float, guarded_tools: Iterable[str]) -> None:
        super().__init__()
        self.default_seconds = default_seconds
        self.guarded_tools = frozenset(guarded_tools)

    def _seconds(self, request: ToolCallRequest) -> float | None:
        if request.tool_call["name"] not in self.guarded_tools:
            return None
        meta = (request.tool.metadata or {}) if request.tool else {}
        return meta["timeout"] if "timeout" in meta else self.default_seconds

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command]],
    ) -> ToolMessage | Command:
        seconds = self._seconds(request)
        if seconds is None:
            return await handler(request)
        try:
            return await asyncio.wait_for(handler(request), timeout=seconds)
        except TimeoutError:
            call = request.tool_call
            return ToolMessage(content=TIMEOUT_TEXT.format(seconds=seconds), tool_call_id=call["id"],
                               name=call["name"], status="error")
