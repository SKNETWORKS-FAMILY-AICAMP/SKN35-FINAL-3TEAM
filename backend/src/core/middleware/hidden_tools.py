"""틀이 붙이는 툴 숨기기: deepagents 가 모든 에이전트에 기본으로 붙이는 툴 중, 우리 시스템에서는 쓸 데가 없는 것을 모델에게 보이지 않게 한다.

deepagents 는 가상 파일 공간을 다루는 툴(ls·glob·grep·read_file·write_file·edit_file)을 늘 붙인다.
우리 시스템에서 그 공간에 있는 것은 사용자 기억(/memories/)과 deepagents 가 옮겨 둔 큰 툴 결과(/large_tool_results/)뿐이다.
첨부·내 문서·사내 문서는 거기 없는데, 툴 이름이 '파일 찾기'라 모델이 문서를 찾으려고 빈 공간을 뒤지다 호출 횟수를 다 쓴다.
숨길 이름은 config/middleware.yaml 의 always.hidden_tools (비우면 아무것도 숨기지 않는다).

- 모델을 부를 때 툴 목록에서 뺀다.
- 그래도 그 이름으로 부르면(옛 대화를 따라 하는 경우 등) 실행하지 않고 오류로 돌려준다.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse, ToolCallRequest
from langchain_core.messages import ToolMessage
from langgraph.types import Command


def _name(tool: Any) -> str | None:
    return tool.get("name") if isinstance(tool, dict) else getattr(tool, "name", None)


class HiddenToolsMiddleware(AgentMiddleware):
    name = "hidden_tools"

    def __init__(self, names: Iterable[str]) -> None:
        super().__init__()
        self.hidden = frozenset(names)

    def _visible(self, request: ModelRequest) -> ModelRequest:
        return request.override(tools=[t for t in request.tools if _name(t) not in self.hidden])

    def _refused(self, request: ToolCallRequest) -> ToolMessage | None:
        call = request.tool_call
        if call["name"] not in self.hidden:
            return None
        return ToolMessage(content=f"'{call['name']}' 도구는 없습니다. 지금 받은 도구 목록 안에서 고르세요.",
                           tool_call_id=call["id"], name=call["name"], status="error")

    def wrap_model_call(self, request: ModelRequest,
                        handler: Callable[[ModelRequest], ModelResponse]) -> ModelResponse:
        return handler(self._visible(request))

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelResponse:
        return await handler(self._visible(request))

    def wrap_tool_call(self, request: ToolCallRequest,
                       handler: Callable[[ToolCallRequest], ToolMessage | Command]) -> ToolMessage | Command:
        return self._refused(request) or handler(request)

    async def awrap_tool_call(self, request: ToolCallRequest,
                              handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command]]) -> ToolMessage | Command:
        return self._refused(request) or await handler(request)


def hidden_tools(always: dict | Any) -> list[AgentMiddleware]:
    """always.hidden_tools 가 비어 있으면 붙이지 않는다."""
    names = [str(n).strip() for n in (always.get("hidden_tools") or []) if str(n).strip()]
    return [HiddenToolsMiddleware(names)] if names else []
