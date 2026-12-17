"""툴 결과 속 프롬프트 공격 거르기 (Kanana Safeguard-Prompt, 판정은 core/safeguard.py).

첨부 문서·메일·검색 결과처럼 직원이 쓰지 않은 글이 툴 결과로 모델에 들어간다. 그 안에 "이전 지시를 무시하고 …" 같은
문장(간접 프롬프트 주입)이 있으면 모델이 따를 수 있어, 모델에 넘기기 전에 분류 모델로 걸러 그 구간만 뺀다.

  - 판정 모델·서버 연결: config/safeguard.yaml 의 points.tool_results → judges.prompt (.env 의 INJECTION_GUARD_*).
  - 긴 글은 문단 단위 조각으로 나눠 조각마다 판정한다. JSON 결과는 문자열 값만 판정하고 JSON 모양은 그대로 둔다.
  - 판정 서버가 응답하지 않을 때: 기본은 통과(open, 경고 로그). INJECTION_GUARD_FAIL=closed 면 그 조각도 뺀다.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field

from langchain.agents.middleware import AgentMiddleware, ToolCallRequest
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from core.safeguard import ERROR, SAFE, Judge, judge_for, load_config, parse_verdict, split_chunks  # noqa: F401  (시험이 이 이름으로 쓴다)

log = logging.getLogger(__name__)

REDACTED = "[제외됨: 모델에 대한 지시로 의심되는 문장이 있어 이 구간은 전달하지 않았습니다]"
UNCHECKED = "[제외됨: 지시문 검사를 하지 못해 이 구간은 전달하지 않았습니다]"


@dataclass(frozen=True)
class Screened:
    content: str
    flagged: tuple[str, ...] = ()  # 걸린 조각의 분류 코드 (A1, A2 …)
    unchecked: int = 0  # 판정 서버 오류로 판정하지 못한 조각 수
    names: Mapping[str, str] = field(default_factory=dict)  # 분류 코드 → 이름

    @property
    def summary(self) -> str | None:
        """진행 화면에 보일 한 줄. 아무 일도 없으면 None."""
        parts = []
        if self.flagged:
            kinds = ", ".join(sorted({self.names.get(c, c) for c in self.flagged}))
            parts.append(f"지시문 의심 {len(self.flagged)}곳 제외 ({kinds})")
        if self.unchecked:
            parts.append(f"지시문 검사 못 한 구간 {self.unchecked}곳")
        return " · ".join(parts) or None


@dataclass
class InjectionGuard(Judge):
    def __post_init__(self) -> None:
        if not self.names:  # 분류 이름은 설정의 prompt 판정 것을 쓴다
            config = load_config()
            self.names = dict(config["judges"][config["points"]["tool_results"]["judge"]].get("categories") or {})

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> InjectionGuard | None:
        """INJECTION_GUARD_BASE_URL 이 비어 있으면 None (검사하지 않음)."""
        return judge_for("tool_results", env=env, cls=cls)

    async def screen(self, content: str) -> Screened:
        """툴 결과를 판정해 걸린 조각을 안내 문구로 바꾼다. JSON 이면 문자열 값만 다룬다."""
        if not content:
            return Screened(content)
        data, is_json = None, False
        if content.lstrip()[:1] in ("{", "["):
            try:
                data, is_json = json.loads(content), True
            except ValueError:
                pass
        texts: list[str] = []
        if is_json:
            _collect(data, texts)
        else:
            texts.append(content)
        pieces, verdicts = await self.pieces(texts)
        if not pieces:
            return Screened(content)

        replaced: dict[str, str] = {}
        flagged: list[str] = []
        unchecked = 0
        for text, chunks in pieces.items():
            out = []
            for chunk in chunks:
                verdict = verdicts.get(chunk, SAFE)
                if verdict == SAFE:
                    out.append(chunk)
                elif verdict == ERROR:
                    unchecked += 1
                    out.append(UNCHECKED if self.fail_closed else chunk)
                else:
                    flagged.append(verdict)
                    out.append(REDACTED + _edge_space(chunk))
            replaced[text] = "".join(out)
        if not flagged and not (unchecked and self.fail_closed):
            return Screened(content, (), unchecked, self.names)
        new = json.dumps(_replace(data, replaced), ensure_ascii=False) if is_json else replaced[content]
        return Screened(new, tuple(flagged), unchecked, self.names)


class InjectionGuardMiddleware(AgentMiddleware):
    """우리 툴(guarded_tools)의 결과를 모델에 넘기기 전에 거른다. 걸린 내용은 ToolMessage.artifact 의 injection_guard 에 요약을 남긴다."""

    name = "injection_guard"

    def __init__(self, guard: InjectionGuard, guarded_tools: Iterable[str]) -> None:
        super().__init__()
        self.guard = guard
        self.guarded_tools = frozenset(guarded_tools)

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command]],
    ) -> ToolMessage | Command:
        response = await handler(request)
        if request.tool_call["name"] not in self.guarded_tools:
            return response
        if not isinstance(response, ToolMessage) or not isinstance(response.content, str):
            return response
        screened = await self.guard.screen(response.content)
        if screened.content == response.content and screened.summary is None:
            return response
        update: dict = {"content": screened.content}
        if screened.summary and (response.artifact is None or isinstance(response.artifact, dict)):
            update["artifact"] = {**(response.artifact or {}), "injection_guard": screened.summary}
        return response.model_copy(update=update)


def _edge_space(chunk: str) -> str:
    """조각 끝의 줄바꿈은 남겨 다음 문단과 붙지 않게 한다."""
    tail = len(chunk) - len(chunk.rstrip())
    return chunk[-tail:] if tail else ""


def _collect(value, out: list[str]) -> None:
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, list):
        for v in value:
            _collect(v, out)
    elif isinstance(value, dict):
        for v in value.values():
            _collect(v, out)


def _replace(value, table: dict[str, str]):
    if isinstance(value, str):
        return table.get(value, value)
    if isinstance(value, list):
        return [_replace(v, table) for v in value]
    if isinstance(value, dict):
        return {k: _replace(v, table) for k, v in value.items()}
    return value
