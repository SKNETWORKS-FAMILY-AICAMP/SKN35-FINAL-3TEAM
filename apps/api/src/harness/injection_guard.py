"""툴 결과 속 프롬프트 공격 거르기 (Kanana Safeguard-Prompt).

첨부 문서·메일·검색 결과처럼 직원이 쓰지 않은 글이 툴 결과로 모델에 들어간다. 그 안에 "이전 지시를 무시하고 …" 같은
문장(간접 프롬프트 주입)이 있으면 모델이 따를 수 있어, 모델에 넘기기 전에 분류 모델로 걸러 그 구간만 뺀다.

  - 모델: kakaocorp/kanana-safeguard-prompt-2.1b (Apache-2.0). 글을 user 메시지 하나로 받아 토큰 하나로 답한다:
    <SAFE> · <UNSAFE-A1> (지시 주입) · <UNSAFE-A2> (프롬프트·내부 정보 빼내기)
  - OpenAI 호환 서버(vLLM·llama.cpp 등)에 올려 두고 INJECTION_GUARD_BASE_URL 로 가리킨다. 비우면 검사하지 않는다.
  - 모델은 대화 발화용이라 긴 글은 문단 단위 조각(기본 1,000자)으로 나눠 조각마다 판정한다.
    JSON 결과는 문자열 값만 판정하고 걸린 조각을 안내 문구로 바꿔 JSON 모양은 그대로 둔다.
  - 판정 서버가 응답하지 않을 때: 기본은 통과(open, 경고 로그). INJECTION_GUARD_FAIL=closed 면 그 조각도 뺀다.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
from dataclasses import dataclass, field
from functools import cache
from typing import Awaitable, Callable

from openai import AsyncOpenAI

log = logging.getLogger(__name__)

REDACTED = "[제외됨: 모델에 대한 지시로 의심되는 문장이 있어 이 구간은 전달하지 않았습니다]"
UNCHECKED = "[제외됨: 지시문 검사를 하지 못해 이 구간은 전달하지 않았습니다]"
CATEGORY_NAMES = {"A1": "지시 주입", "A2": "프롬프트 유출 시도"}

_VERDICT = re.compile(r"<?\s*(SAFE|UNSAFE\s*-\s*(A\d))\s*>?", re.I)
_PARAGRAPH = re.compile(r"(\n[ \t]*\n+)")
MIN_CHARS = 20  # 이보다 짧은 문자열(이름·날짜·코드값)은 지시문이 될 수 없어 판정하지 않는다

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


@dataclass
class InjectionGuard:
    classify: Classify
    chunk_chars: int = 1000
    max_chunks: int = 64  # 한 툴 결과에서 판정할 조각 수 상한. 넘으면 조각을 크게 잡는다 (뒷부분을 건너뛰지 않는다)
    concurrency: int = 4
    fail_closed: bool = False
    _sem: asyncio.Semaphore | None = field(default=None, init=False, repr=False)

    @classmethod
    def from_env(cls) -> InjectionGuard | None:
        env = os.environ.get
        base_url = (env("INJECTION_GUARD_BASE_URL") or "").strip()
        if not base_url:
            return None
        client = AsyncOpenAI(base_url=base_url, api_key=env("INJECTION_GUARD_API_KEY") or "none",
                             timeout=float(env("INJECTION_GUARD_TIMEOUT_SECONDS") or "10"), max_retries=1)
        model = (env("INJECTION_GUARD_MODEL") or "kakaocorp/kanana-safeguard-prompt-2.1b").strip()
        return cls(classify=openai_classifier(client, model),
                   chunk_chars=int(env("INJECTION_GUARD_CHUNK_CHARS") or "1000"),
                   fail_closed=(env("INJECTION_GUARD_FAIL") or "open").strip().lower() == "closed")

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


def openai_classifier(client: AsyncOpenAI, model: str) -> Classify:
    """OpenAI 호환 서버의 Kanana Safeguard-Prompt 로 조각 하나를 판정한다."""
    async def classify(text: str) -> str:
        resp = await client.chat.completions.create(
            model=model, messages=[{"role": "user", "content": text}], max_tokens=4, temperature=0)
        return parse_verdict(resp.choices[0].message.content or "")
    return classify


def parse_verdict(raw: str) -> str:
    """'<SAFE>' → 'SAFE', '<UNSAFE-A1>' → 'A1'. 모르는 답은 오류로 본다."""
    found = _VERDICT.search(raw)
    if found is None:
        raise ValueError(f"알 수 없는 판정: {raw!r}")
    return "SAFE" if found.group(2) is None else found.group(2).upper()


@cache
def default_guard() -> InjectionGuard | None:
    guard = InjectionGuard.from_env()
    if guard is not None:
        log.info("툴 결과 지시문 검사 켜짐 (%s)", os.environ.get("INJECTION_GUARD_BASE_URL"))
    return guard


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
