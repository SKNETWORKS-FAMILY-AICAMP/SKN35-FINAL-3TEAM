"""외부 모델에 개인정보를 보내지 않되, 도구는 진짜 값으로 실행하기 (middleware.yaml always.pii, strategy: placeholder).

모델에 보내는 요청에서만 개인정보를 번호 붙인 가림말([이메일_1] 같은 것)로 바꾸고, 모델 답이 오면 도구 인자·답 글의
가림말을 진짜 값으로 되돌린다. 대화 상태에는 진짜 값이 남으므로 승인 카드·권한 검사·발송은 진짜 주소로 하고,
외부 모델은 끝까지 진짜 값을 보지 못한다. (LangChain PIIMiddleware 의 redact 는 상태의 값을 영구히 바꿔서
'[REDACTED_EMAIL]' 로 메일을 보내려 했다.)

- 가림말 번호는 요청 안에서 처음 나온 차례로 매긴다. 요청마다 다시 매기지만 대화가 뒤로만 늘어나므로 같은 값은 같은 번호가 된다.
- 시스템 지시·사람 말·도구 결과·지난 답을 모두 가린다 (모델에 나가는 글 전부).
- 모델이 지어낸 가림말(요청에 없던 번호)은 되돌리지 않고 그대로 둔다.
- 가린 것이 있으면 시스템 지시 끝에 notice 를 붙인다 (가림말이 진짜 값을 대신하니 도구 인자에 그대로 쓰라는 안내).
  없으면 모델이 '[이메일_1]' 을 받는 사람이 없다는 뜻으로 읽고 발송을 멈췄다.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain.agents.middleware import pii as lc_pii
from langchain_core.messages import AIMessage, AnyMessage, SystemMessage

Detector = Callable[[str], list[str]]


def detectors(cfg: Mapping[str, Any]) -> list[tuple[str, Detector]]:
    """(가림말 이름, 찾는 함수). types 는 LangChain 기본 탐지기, patterns 는 정규식."""
    labels = cfg.get("labels") or {}
    found: list[tuple[str, Detector]] = []
    for name in cfg.get("types") or []:
        detect = getattr(lc_pii, f"detect_{name}")
        found.append((labels.get(name, name), lambda text, d=detect: [m["value"] for m in d(text)]))
    for name, pattern in (cfg.get("patterns") or {}).items():
        compiled = re.compile(pattern)
        found.append((labels.get(name, name), lambda text, c=compiled: [m.group(0) for m in c.finditer(text)]))
    return found


def _texts(message: AnyMessage) -> list[str]:
    content = message.content
    if isinstance(content, str):
        return [content]
    return [block["text"] for block in content if isinstance(block, dict) and isinstance(block.get("text"), str)]


def _map_text(text: str, table: Mapping[str, str]) -> str:
    """table 의 왼쪽 글을 오른쪽으로. 긴 것부터 바꿔 겹친 값(카드번호 안의 전화번호 꼴 등)이 깨지지 않게."""
    if not table or not text:
        return text
    pattern = re.compile("|".join(re.escape(k) for k in sorted(table, key=len, reverse=True)))
    return pattern.sub(lambda m: table[m.group(0)], text)


def _map_value(value: Any, table: Mapping[str, str]) -> Any:
    if isinstance(value, str):
        return _map_text(value, table)
    if isinstance(value, list):
        return [_map_value(v, table) for v in value]
    if isinstance(value, dict):
        return {k: _map_value(v, table) for k, v in value.items()}
    return value


def _map_message(message: AnyMessage, table: Mapping[str, str]) -> AnyMessage:
    update: dict[str, Any] = {"content": _map_value(message.content, table)}
    if isinstance(message, AIMessage):
        update["tool_calls"] = [{**c, "args": _map_value(c["args"], table)} for c in message.tool_calls]
        update["invalid_tool_calls"] = [{**c, "args": _map_value(c.get("args"), table)}
                                        for c in message.invalid_tool_calls]
    return message.model_copy(update=update)


class PiiPlaceholderMiddleware(AgentMiddleware):
    def __init__(self, detect: list[tuple[str, Detector]], placeholder: str, notice: str = "") -> None:
        super().__init__()
        self.detect = detect
        self.placeholder = placeholder  # 예: '[{label}_{n}]'
        self.notice = notice.strip()

    def _vault(self, request: ModelRequest) -> dict[str, str]:
        """요청에 든 개인정보 → 가림말. 처음 나온 차례로 번호를 매긴다 (종류마다 1부터)."""
        texts = [request.system_message.text] if request.system_message else []
        for message in request.messages:
            texts += _texts(message)
            if isinstance(message, AIMessage):
                texts += [str(c["args"]) for c in message.tool_calls]
        vault: dict[str, str] = {}
        counts: dict[str, int] = {}
        for text in texts:
            for label, find in self.detect:
                for value in find(text):
                    if value not in vault:
                        counts[label] = counts.get(label, 0) + 1
                        vault[value] = self.placeholder.format(label=label, n=counts[label])
        return vault

    def _mask(self, request: ModelRequest) -> tuple[ModelRequest, dict[str, str]]:
        vault = self._vault(request)
        if not vault:
            return request, {}
        overrides: dict[str, Any] = {"messages": [_map_message(m, vault) for m in request.messages]}
        system = _map_message(request.system_message, vault).text if request.system_message is not None else ""
        if self.notice:
            system = f"{system}\n\n{self.notice}" if system else self.notice
        if system:
            overrides["system_message"] = SystemMessage(system)
        return request.override(**overrides), {v: k for k, v in vault.items()}

    @staticmethod
    def _restore(response: ModelResponse, back: Mapping[str, str]) -> ModelResponse:
        if back:
            response.result = [_map_message(m, back) for m in response.result]
        return response

    def wrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> ModelResponse:
        masked, back = self._mask(request)
        return self._restore(handler(masked), back)

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelResponse:
        masked, back = self._mask(request)
        return self._restore(await handler(masked), back)
