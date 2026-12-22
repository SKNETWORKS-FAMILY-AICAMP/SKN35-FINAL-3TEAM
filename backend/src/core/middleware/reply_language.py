"""답 언어·형식: 모델을 부를 때마다 시스템 지시 끝에 설정 문장을 붙이고, 답 글의 군더더기를 지운다.

deepagents 기본 지시·툴 설명·툴 결과가 영어라 사내 모델이 가끔 영어로 답한다. 맨 끝에 두어야 가장 잘 따른다.
문장은 config/middleware.yaml 의 always.reply_language.instruction (비우면 붙이지 않는다).
지울 것은 always.reply_language.cleanup ([찾을 글, 바꿀 글] 목록). 도구 호출 없는 답 글에만 쓴다.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Sequence

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, SystemMessage


class ReplyLanguageMiddleware(AgentMiddleware):
    name = "reply_language"

    def __init__(self, instruction: str, cleanup: Sequence[tuple[str, str]] = ()) -> None:
        super().__init__()
        self.instruction = instruction.strip()
        self.cleanup = tuple((re.compile(pattern), replacement) for pattern, replacement in cleanup)

    def _with_instruction(self, request: ModelRequest) -> ModelRequest:
        if not self.instruction:
            return request
        prompt = request.system_prompt
        text = f"{prompt}\n\n{self.instruction}" if prompt else self.instruction
        return request.override(system_message=SystemMessage(text))

    def _cleaned(self, response: ModelResponse) -> ModelResponse:
        for message in response.result:
            if self.cleanup and isinstance(message, AIMessage) and not message.tool_calls and isinstance(message.content, str):
                text = message.content
                for pattern, replacement in self.cleanup:
                    text = pattern.sub(replacement, text)
                message.content = text.strip()
        return response

    def wrap_model_call(self, request: ModelRequest,
                        handler: Callable[[ModelRequest], ModelResponse]) -> ModelResponse:
        return self._cleaned(handler(self._with_instruction(request)))

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelResponse:
        return self._cleaned(await handler(self._with_instruction(request)))
