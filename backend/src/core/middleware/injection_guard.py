"""툴 결과 속 프롬프트 공격 거르기 (Kanana Safeguard-Prompt). 옛 harness/injection_guard.py 에서 옮겨 왔다.

첨부 문서·메일·검색 결과처럼 직원이 쓰지 않은 글이 툴 결과로 모델에 들어간다. 그 안에 "이전 지시를 무시하고 …" 같은
문장(간접 프롬프트 주입)이 있으면 모델이 따를 수 있어, 모델에 넘기기 전에 분류 모델로 걸러 그 구간만 뺀다.

  - 모델: kakaocorp/kanana-safeguard-prompt-2.1b. 글을 user 메시지 하나로 받아 토큰 하나로 답한다:
    <SAFE> · <UNSAFE-A1> (지시 주입) · <UNSAFE-A2> (프롬프트·내부 정보 빼내기)
  - OpenAI 호환 서버에 올려 두고 .env 의 INJECTION_GUARD_* 로 가리킨다. BASE_URL 을 비우면 검사하지 않는다.
  - 긴 글은 문단 단위 조각으로 나눠 조각마다 판정한다. JSON 결과는 문자열 값만 판정하고 JSON 모양은 그대로 둔다.
  - 판정 서버가 응답하지 않을 때: 기본은 통과(open, 경고 로그). INJECTION_GUARD_FAIL=closed 면 그 조각도 뺀다.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field

from langchain.agents.middleware import AgentMiddleware, ToolCallRequest
from langchain_core.messages import ToolMessage
from langchain_openai import ChatOpenAI
from langgraph.types import Command

log = logging.getLogger(__name__)

REDACTED = "[제외됨: 모델에 대한 지시로 의심되는 문장이 있어 이 구간은 전달하지 않았습니다]"
UNCHECKED = "[제외됨: 지시문 검사를 하지 못해 이 구간은 전달하지 않았습니다]"
CATEGORY_NAMES = {"A1": "지시 주입", "A2": "프롬프트 유출 시도"}

_VERDICT = re.compile(r"<?\s*(SAFE|UNSAFE\s*-\s*(A\d))\s*>?", re.I)
_PARAGRAPH = re.compile(r"(\n[ \t]*\n+)")
MIN_CHARS = 20  # 이보다 짧은 문자열(이름·날짜·코드값)은 지시문이 될 수 없어 판정하지 않는다
DEFAULT_CHUNK_CHARS = 1000
DEFAULT_MAX_CHUNKS = 64  # 한 툴 결과에서 판정할 조각 수 상한. 넘으면 조각을 크게 잡는다 (뒷부분을 건너뛰지 않는다)
DEFAULT_CONCURRENCY = 4

Classify = Callable[[str], Awaitable[str]]  # 조각 → "SAFE" | "A1" | "A2" …  (실패하면 예외)


@dataclass(frozen=True)
class Screened:
    content: str
    flagged: tuple[str, ...] = ()  # 걸린 조각의 분류 코드 (A1, A2 …)
    unchecked: int = 0  # 판정 서버 오류로 판정하지 못한 조각 수

    @property
    def summary(self) -> str | None:
        """진행 화면에 보일 한 줄. 아무 일도 없으면 None."""
        parts = []
        if self.flagged:
            kinds = ", ".join(sorted({CATEGORY_NAMES.get(c, c) for c in self.flagged}))
            parts.append(f"지시문 의심 {len(self.flagged)}곳 제외 ({kinds})")
        if self.unchecked:
            parts.append(f"지시문 검사 못 한 구간 {self.unchecked}곳")
        return " · ".join(parts) or None


def split_chunks(text: str, size: int) -> list[str]:
    """문단 경계를 살려 size 자 안팎의 조각으로 나눈다. 조각을 이어 붙이면 원문과 같다."""
    if len(text) <= size:
        return [text]
    chunks: list[str] = []
    current = ""
    for piece in _PARAGRAPH.split(text):  # 문단과 문단 사이 빈 줄이 번갈아 나온다
        while len(piece) > size:  # 한 문단이 너무 길면 자른다
            if current:
                chunks.append(current)
                current = ""
            chunks.append(piece[:size])
            piece = piece[size:]
        if current and len(current) + len(piece) > size:
            chunks.append(current)
            current = ""
        current += piece
    if current:
        chunks.append(current)
    return chunks


def parse_verdict(raw: str) -> str:
    """'<SAFE>' → 'SAFE', '<UNSAFE-A1>' → 'A1'. 모르는 답은 오류로 본다."""
    found = _VERDICT.search(raw)
    if found is None:
        raise ValueError(f"알 수 없는 판정: {raw!r}")
    return "SAFE" if found.group(2) is None else found.group(2).upper()


def chat_classifier(model: ChatOpenAI) -> Classify:
    """OpenAI 호환 서버의 Kanana Safeguard-Prompt 로 조각 하나를 판정한다."""

    async def classify(text: str) -> str:
        reply = await model.ainvoke([{"role": "user", "content": text}])
        return parse_verdict(str(reply.content or ""))

    return classify


@dataclass
class InjectionGuard:
    classify: Classify
    chunk_chars: int = DEFAULT_CHUNK_CHARS
    max_chunks: int = DEFAULT_MAX_CHUNKS
    concurrency: int = DEFAULT_CONCURRENCY
    fail_closed: bool = False
    _sem: asyncio.Semaphore | None = field(default=None, init=False, repr=False)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> InjectionGuard | None:
        """INJECTION_GUARD_BASE_URL 이 비어 있으면 None (검사하지 않음)."""
        env = os.environ if env is None else env
        base_url = (env.get("INJECTION_GUARD_BASE_URL") or "").strip()
        if not base_url:
            return None
        model_name = (env.get("INJECTION_GUARD_MODEL") or "").strip()
        if not model_name:
            raise RuntimeError("INJECTION_GUARD_BASE_URL 을 쓰려면 INJECTION_GUARD_MODEL 도 적어야 합니다")
        kwargs: dict = {"model": model_name, "base_url": base_url, "temperature": 0, "max_tokens": 4, "max_retries": 1,
                        "api_key": env.get("INJECTION_GUARD_API_KEY") or "none"}
        if timeout := env.get("INJECTION_GUARD_TIMEOUT_SECONDS"):
            kwargs["timeout"] = float(timeout)
        return cls(
            classify=chat_classifier(ChatOpenAI(**kwargs)),
            chunk_chars=int(env.get("INJECTION_GUARD_CHUNK_CHARS") or DEFAULT_CHUNK_CHARS),
            fail_closed=(env.get("INJECTION_GUARD_FAIL") or "open").strip().lower() == "closed",
        )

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
        texts = [t for t in texts if len(t.strip()) >= MIN_CHARS]
        if not texts:
            return Screened(content)

        total = sum(len(t) for t in texts)
        size = max(self.chunk_chars, math.ceil(total / self.max_chunks))
        pieces = {t: split_chunks(t, size) for t in dict.fromkeys(texts)}
        unique = list(dict.fromkeys(c for chunks in pieces.values() for c in chunks if len(c.strip()) >= MIN_CHARS))
        verdicts = dict(zip(unique, await asyncio.gather(*(self._judge(c) for c in unique))))

        replaced: dict[str, str] = {}
        flagged: list[str] = []
        unchecked = 0
        for text, chunks in pieces.items():
            out = []
            for chunk in chunks:
                verdict = verdicts.get(chunk, "SAFE")
                if verdict == "SAFE":
                    out.append(chunk)
                elif verdict == "ERROR":
                    unchecked += 1
                    out.append(UNCHECKED if self.fail_closed else chunk)
                else:
                    flagged.append(verdict)
                    out.append(REDACTED + _edge_space(chunk))
            replaced[text] = "".join(out)
        if not flagged and not (unchecked and self.fail_closed):
            return Screened(content, (), unchecked)
        new = json.dumps(_replace(data, replaced), ensure_ascii=False) if is_json else replaced[content]
        return Screened(new, tuple(flagged), unchecked)

    async def _judge(self, chunk: str) -> str:
        if self._sem is None:
            self._sem = asyncio.Semaphore(self.concurrency)
        async with self._sem:
            try:
                return await self.classify(chunk)
            except Exception:
                log.warning("지시문 검사 실패 (%d자 조각)", len(chunk), exc_info=True)
                return "ERROR"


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
