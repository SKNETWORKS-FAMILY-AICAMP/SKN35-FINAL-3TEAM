"""모델 호출 한도 (config/middleware.yaml 의 always.model_call_limit).

langchain 의 ModelCallLimitMiddleware 는 한도에 걸리면 영어 문장("Model call limits exceeded: run limit (10/10)")을
답처럼 남기고 끝낸다. 그 문장이 채팅 답·워크플로 단계 답으로 그대로 보였다.
  - 같은 자리에서 끝내되, 사용자가 읽을 한국어 안내로 바꾼다.
  - 답 메시지의 response_metadata 에 STOP_REASON 을 남긴다. 워크플로는 이것을 보고 그 단계를 실패로 본다
    (agents/workflow/nodes.py). 채팅은 안내 문장을 답으로 보여 준다.
"""

from __future__ import annotations

from typing import Any

from langchain.agents.middleware import ModelCallLimitMiddleware
from langchain.agents.middleware.types import hook_config
from langchain_core.messages import AIMessage, BaseMessage

STOP_REASON = "model_call_limit"


def limit_text(limit: int | None) -> str:
    steps = f"({limit}번)" if limit else ""
    return (f"한 번에 쓸 수 있는 단계{steps}를 다 써서 답을 정리하지 못하고 멈췄어요. "
            "질문을 조금 더 구체적으로 적거나, 관련 문서를 고정·첨부해서 다시 물어봐 주세요.")


def hit_call_limit(message: BaseMessage | None) -> bool:
    """모델 호출 한도에 걸려 멈춘 답인지."""
    return isinstance(message, AIMessage) and (message.response_metadata or {}).get("stop_reason") == STOP_REASON


class CallLimitMiddleware(ModelCallLimitMiddleware):
    @property
    def name(self) -> str:  # 그래프 노드 이름을 그대로 둔다 (승인 대기 중인 옛 실행을 이어 갈 수 있게)
        return ModelCallLimitMiddleware.__name__

    def _korean(self, update: dict[str, Any] | None) -> dict[str, Any] | None:
        if not update or update.get("jump_to") != "end":
            return update
        message = AIMessage(content=limit_text(self.run_limit or self.thread_limit),
                            response_metadata={"stop_reason": STOP_REASON})
        return {**update, "messages": [message]}

    @hook_config(can_jump_to=["end"])
    def before_model(self, state, runtime) -> dict[str, Any] | None:
        return self._korean(super().before_model(state, runtime))

    @hook_config(can_jump_to=["end"])
    async def abefore_model(self, state, runtime) -> dict[str, Any] | None:
        return self._korean(super().before_model(state, runtime))
