"""순서를 지켜야 하는 툴을 한 차례에 하나씩: 모델이 한 답에서 부른 툴은 동시에 돌아 순서가 정해지지 않는다.

직원 작업 폴더의 파일을 다루는 툴(core/tools/user_files.py)은 순서가 바뀌면 실패하거나 쓴 값이 지워진다
(파일이 생기기 전에 쓰기, 쓰기가 끝나기 전에 문서함에 저장하기).
그래서 혼자 돌아야 하는 툴(metadata 의 alone: true)을 같은 폴더의 다른 툴(alone: false)과 함께 부르면 앞의 것만 남긴다.
뺀 툴은 실행하지 않는다. 모델이 앞의 결과를 보고 다음 차례에 부른다.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage
from langchain_core.tools import BaseTool


class ToolOrderMiddleware(AgentMiddleware):
    name = "tool_order"

    def __init__(self, guarded_tools: Mapping[str, BaseTool]) -> None:
        super().__init__()
        self.guarded_tools = guarded_tools

    def _later(self, message: AIMessage) -> set[str]:
        """다음 차례로 미룰 호출의 id."""
        later, started, closed = set(), False, False
        for call in message.tool_calls:
            tool = self.guarded_tools.get(call["name"])
            alone = (tool.metadata or {}).get("alone") if tool else None
            if alone is None:  # 작업 폴더와 상관없는 툴
                continue
            if closed or (alone and started):
                later.add(call["id"])
                closed = True
            started, closed = True, closed or alone
        return later

    def _in_order(self, message: AIMessage) -> AIMessage:
        if not (later := self._later(message)):
            return message
        extra = {key: value for key, value in message.additional_kwargs.items() if key != "tool_calls"}
        return message.model_copy(update={"additional_kwargs": extra,
                                          "tool_calls": [c for c in message.tool_calls if c["id"] not in later]})

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelResponse:
        response = await handler(request)
        response.result = [self._in_order(m) if isinstance(m, AIMessage) else m for m in response.result]
        return response
