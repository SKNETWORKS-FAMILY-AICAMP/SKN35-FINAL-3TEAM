"""답 언어 지시: 모델을 부를 때마다 시스템 지시 끝에 설정 문장을 붙인다.

deepagents 기본 지시·툴 설명·툴 결과가 영어라 사내 모델이 가끔 영어로 답한다. 맨 끝에 두어야 가장 잘 따른다.
문장은 config/middleware.yaml 의 always.reply_language.instruction (비우면 붙이지 않는다).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.messages import SystemMessage


class ReplyLanguageMiddleware(AgentMiddleware):
    name = "reply_language"

    def __init__(self, instruction: str) -> None:
        super().__init__()
        self.instruction = instruction.strip()

    def _with_instruction(self, request: ModelRequest) -> ModelRequest:
        prompt = request.system_prompt
        text = f"{prompt}\n\n{self.instruction}" if prompt else self.instruction
        return request.override(system_message=SystemMessage(text))

    def wrap_model_call(self, request: ModelRequest,
                        handler: Callable[[ModelRequest], ModelResponse]) -> ModelResponse:
        return handler(self._with_instruction(request))

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelResponse:
        return await handler(self._with_instruction(request))
