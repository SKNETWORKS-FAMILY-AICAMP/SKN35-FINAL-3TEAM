"""외부 모델에 개인정보를 보내지 않되, 도구는 진짜 값으로 실행하기 (middleware.yaml always.pii, strategy: placeholder).

모델 클래스에 섞어(PiiMasked) 그 모델로 나가는 모든 요청을 가린다: 대화뿐 아니라 긴 대화 요약(deepagents)·초안 만들기처럼
미들웨어를 거치지 않고 모델을 바로 부르는 곳도 빠지지 않는다. core/models.py build_chat_model 이 외부 모델에 붙인다.
미들웨어로 또 가리지 않는다: 두 번 가리면 서로 다른 값에 같은 번호가 붙어 엉뚱한 값으로 되돌릴 수 있다.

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
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from langchain.agents.middleware import pii as lc_pii
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult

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


def _texts(message: BaseMessage) -> list[str]:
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


def _map_message(message: BaseMessage, table: Mapping[str, str]) -> BaseMessage:
    update: dict[str, Any] = {"content": _map_value(message.content, table)}
    if isinstance(message, AIMessage):
        update["tool_calls"] = [{**c, "args": _map_value(c["args"], table)} for c in message.tool_calls]
        update["invalid_tool_calls"] = [{**c, "args": _map_value(c.get("args"), table)}
                                        for c in message.invalid_tool_calls]
    return message.model_copy(update=update)


class PiiMasker:
    """모델에 보낼 메시지를 가리고(mask), 받은 답을 되돌린다(restore)."""

    def __init__(self, detect: list[tuple[str, Detector]], placeholder: str, notice: str = "") -> None:
        self.detect = detect
        self.placeholder = placeholder  # 예: '[{label}_{n}]'
        self.notice = notice.strip()

    def _vault(self, messages: Sequence[BaseMessage]) -> dict[str, str]:
        """메시지에 든 개인정보 → 가림말. 처음 나온 차례로 번호를 매긴다 (종류마다 1부터)."""
        vault: dict[str, str] = {}
        counts: dict[str, int] = {}
        for message in messages:
            texts = _texts(message)
            if isinstance(message, AIMessage):
                texts += [str(c["args"]) for c in message.tool_calls]
            for text in texts:
                for label, find in self.detect:
                    for value in find(text):
                        if value not in vault:
                            counts[label] = counts.get(label, 0) + 1
                            vault[value] = self.placeholder.format(label=label, n=counts[label])
        return vault

    def mask(self, messages: Sequence[BaseMessage]) -> tuple[list[BaseMessage], dict[str, str]]:
        """→ (가린 메시지, 가림말 → 진짜 값). 가릴 것이 없으면 그대로."""
        vault = self._vault(messages)
        if not vault:
            return list(messages), {}
        masked = [_map_message(m, vault) for m in messages]
        if self.notice:
            if isinstance(masked[0], SystemMessage):
                masked[0] = _with_notice(masked[0], self.notice)
            else:
                masked.insert(0, SystemMessage(self.notice))
        return masked, {v: k for k, v in vault.items()}

    @staticmethod
    def restore(result: ChatResult, back: Mapping[str, str]) -> ChatResult:
        if not back:
            return result
        generations = [ChatGeneration(message=_map_message(g.message, back), generation_info=g.generation_info)
                       for g in result.generations]
        return ChatResult(generations=generations, llm_output=result.llm_output)


def _with_notice(message: SystemMessage, notice: str) -> SystemMessage:
    if isinstance(message.content, str):
        content: Any = f"{message.content}\n\n{notice}" if message.content else notice
    else:
        content = [*message.content, {"type": "text", "text": f"\n\n{notice}"}]
    return message.model_copy(update={"content": content})


def placeholder_masker(cfg: Mapping[str, Any], *, external: bool) -> PiiMasker | None:
    """middleware.yaml always.pii → 이 모델에 쓸 가리개. 가림말 방식이 아니거나 가릴 모델이 아니면 None."""
    if cfg["strategy"] != "placeholder" or not applies(cfg, external=external):
        return None
    return PiiMasker(detectors(cfg), cfg["placeholder"], cfg.get("notice") or "")


def applies(cfg: Mapping[str, Any], *, external: bool) -> bool:
    return external or cfg["apply_when"] != "external"


class PiiMasked:
    """채팅 모델 클래스 앞에 섞는다 (class X(PiiMasked, ChatOpenAI)). 그 클래스에 masker 칸이 있어야 한다.
    조각으로 받으면(stream) 가림말이 잘려 되돌릴 수 없으므로 섞은 클래스는 disable_streaming=True 로 둔다."""

    masker: PiiMasker

    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> ChatResult:
        masked, back = self.masker.mask(messages)
        return self.masker.restore(super()._generate(masked, *args, **kwargs), back)

    async def _agenerate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> ChatResult:
        masked, back = self.masker.mask(messages)
        return self.masker.restore(await super()._agenerate(masked, *args, **kwargs), back)
