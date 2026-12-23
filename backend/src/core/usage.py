"""모델을 부를 때마다 토큰·걸린 시간·실패를 모은다.

build_chat_model (core/models.py) 이 만드는 모델에는 CallRecorder 가 늘 붙어 있다. measuring() 안에서 부른 것은 메인·서브에이전트·
요약·기억 정리를 가리지 않고 모두 그 Meter 에 모이고, 밖에서 부른 것은 버린다. 저장은 app/services/model_usage.py 가 한다.
묻고 답한 글은 모으지 않는다.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import openai
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.outputs import LLMResult
from langgraph.errors import GraphRecursionError

# 실패 종류. 위에서부터 처음 맞는 것 (APITimeoutError 는 APIConnectionError 의 한 가지라 먼저 본다)
_FAILURES: tuple[tuple[type[BaseException] | tuple[type[BaseException], ...], str], ...] = (
    ((openai.APITimeoutError, TimeoutError), "timeout"),
    (openai.APIConnectionError, "model_unreachable"),
    (openai.RateLimitError, "model_busy"),
    ((openai.AuthenticationError, openai.PermissionDeniedError), "model_auth"),
    (openai.APIError, "model_error"),
    (GraphRecursionError, "call_limit"),
)


@dataclass(frozen=True)
class Failure:
    kind: str
    type: str | None = None  # 오류 클래스 이름. 오류 글에는 업무 내용이 섞일 수 있어 남기지 않는다


def failure_of(error: BaseException) -> Failure:
    """실패 종류. 다른 오류로 감싸 올린 것(raise … from)은 원인까지 따라가 찾는다."""
    seen: list[BaseException] = []
    current: BaseException | None = error
    while current is not None and current not in seen:
        seen.append(current)
        for types, kind in _FAILURES:
            if isinstance(current, types):
                return Failure(kind, type(current).__name__)
        current = current.__cause__ or current.__context__
    return Failure("other", type(error).__name__)


@dataclass
class ModelCalls:
    """모델 하나를 부른 것의 합계. 서버가 토큰 수를 한 번도 알려 주지 않았으면 토큰은 None (0 과 다르다)."""

    calls: int = 0
    failed_calls: int = 0
    input_tokens: int | None = None
    cached_input_tokens: int | None = None  # input_tokens 가운데 캐시에서 읽은 것
    output_tokens: int | None = None
    model_ms: int = 0

    def add_tokens(self, usage: Any) -> None:
        self.input_tokens = (self.input_tokens or 0) + usage["input_tokens"]
        self.output_tokens = (self.output_tokens or 0) + usage["output_tokens"]
        cached = (usage.get("input_token_details") or {}).get("cache_read")
        if cached is not None:
            self.cached_input_tokens = (self.cached_input_tokens or 0) + cached


@dataclass
class Meter:
    models: dict[tuple[str, str], ModelCalls] = field(default_factory=dict)  # (모델 id, 실제 모델 이름) → 합계
    last_failure: Failure | None = None

    @property
    def all_failed(self) -> bool:
        return bool(self.models) and all(m.failed_calls == m.calls for m in self.models.values())


_current: ContextVar[Meter | None] = ContextVar("model_usage_meter", default=None)


@contextmanager
def measuring() -> Iterator[Meter]:
    meter = Meter()
    token = _current.set(meter)
    try:
        yield meter
    finally:
        _current.reset(token)


class CallRecorder(BaseCallbackHandler):
    """모델에 붙는 콜백. 같은 모델 객체를 여러 실행이 같이 써도 부른 쪽의 Meter 에 따로 모인다."""

    run_inline = True  # 부른 쪽 컨텍스트에서 바로 돈다 (다른 스레드로 넘기지 않는다)

    def __init__(self, model_id: str, model_name: str) -> None:
        self.model = (model_id, model_name)
        self._open: dict[UUID, tuple[Meter, float]] = {}

    def on_chat_model_start(self, serialized: Any, messages: Any, *, run_id: UUID, **kwargs: Any) -> None:
        if (meter := _current.get()) is not None:
            self._open[run_id] = (meter, time.monotonic())

    def _close(self, run_id: UUID) -> tuple[Meter, ModelCalls] | None:
        opened = self._open.pop(run_id, None)
        if opened is None:
            return None
        meter, started = opened
        total = meter.models.setdefault(self.model, ModelCalls())
        total.calls += 1
        total.model_ms += round((time.monotonic() - started) * 1000)
        return meter, total

    def on_llm_end(self, response: LLMResult, *, run_id: UUID, **kwargs: Any) -> None:
        if (closed := self._close(run_id)) is None:
            return
        for generations in response.generations:
            for generation in generations[:1]:
                if usage := getattr(getattr(generation, "message", None), "usage_metadata", None):
                    closed[1].add_tokens(usage)

    def on_llm_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        if (closed := self._close(run_id)) is None:
            return
        meter, total = closed
        total.failed_calls += 1
        # 시간 제한(asyncio.wait_for)이 끊으면 모델에는 취소로 보인다
        meter.last_failure = Failure("timeout") if isinstance(error, asyncio.CancelledError) else failure_of(error)
