"""툴이 직원에게 할 말까지 정해 준 차례에는 모델을 다시 부르지 않고 그 글을 답으로 쓴다.

모델에게 '그대로 답하라'고 해도 제 말로 요약하다 툴이 한 일과 다른 말을 한다 (예: 문서에 없는 칸 이름을 적었다고 함).
툴이 data 에 answer: true 를 넣고, 모델이 그 툴 하나만 불렀을 때만 건너뛴다. 답은 주입 거르기를 지난 content 를 쓴다.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Sequence

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, AnyMessage, ToolMessage


class ToolReplyMiddleware(AgentMiddleware):
    name = "tool_reply"

    def __init__(self, guarded_tools: Iterable[str]) -> None:
        super().__init__()
        self.guarded_tools = frozenset(guarded_tools)

    def _reply(self, messages: Sequence[AnyMessage]) -> AIMessage | None:
        if len(messages) < 2 or not isinstance(messages[-1], ToolMessage) or not isinstance(messages[-2], AIMessage):
            return None  # 툴을 여러 개 불렀으면 앞이 ToolMessage 다
        result = messages[-1]
        ready = (result.name in self.guarded_tools and result.status == "success"
                 and isinstance(result.artifact, dict) and result.artifact.get("answer") is True)
        return AIMessage(result.text) if ready and result.text and len(messages[-2].tool_calls) == 1 else None

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelResponse | AIMessage:
        return self._reply(request.messages) or await handler(request)
