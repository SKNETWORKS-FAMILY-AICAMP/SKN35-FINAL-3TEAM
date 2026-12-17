"""Kanana Safeguard 판정. 분류 모델을 OpenAI 호환 서버(llama.cpp·vLLM)에 올려 두고 글 조각마다 묻는다.

  - prompt (kakaocorp/kanana-safeguard-prompt-2.1b): <SAFE> · <UNSAFE-A1> 지시 주입 · <UNSAFE-A2> 프롬프트 유출
  - siren  (kakaocorp/kanana-safeguard-siren-8b)  : <SAFE> · <UNSAFE-I1>~<UNSAFE-I4> 성인 인증·전문 조언·개인정보·지식재산권

어느 판정을 어디에 쓰는지·분류 이름은 config/safeguard.yaml. 서버 연결은 .env 의 <env_prefix>_* :
  BASE_URL (비우면 그 판정은 꺼진다) · MODEL · API_KEY · TIMEOUT_SECONDS · CHUNK_CHARS · FAIL (open | closed)
판정 서버가 답하지 않은 조각은 "ERROR" 로 남긴다. 어떻게 다룰지는 쓰는 쪽이 fail_closed 로 정한다.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from functools import cache
from typing import Any

from langchain_openai import ChatOpenAI

from core.config import load_yaml

log = logging.getLogger(__name__)

SAFE, ERROR = "SAFE", "ERROR"
MIN_CHARS = 20  # 이보다 짧은 문자열(이름·날짜·코드값)은 판정하지 않는다
DEFAULT_CHUNK_CHARS = 1000
DEFAULT_MAX_CHUNKS = 64  # 한 번에 판정할 조각 수 상한. 넘으면 조각을 크게 잡는다 (뒷부분을 건너뛰지 않는다)
DEFAULT_CONCURRENCY = 4
EXCERPT_CHARS = 200  # 저장·화면에 남기는 걸린 조각 앞부분

_VERDICT = re.compile(r"<?\s*(SAFE|UNSAFE\s*-\s*([A-Z]\d))\s*>?", re.I)
_PARAGRAPH = re.compile(r"(\n[ \t]*\n+)")

Classify = Callable[[str], Awaitable[str]]  # 조각 → "SAFE" | "A1" | "I3" …  (실패하면 예외)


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
    """'<SAFE>' → 'SAFE', '<UNSAFE-A1>' → 'A1', '<UNSAFE-I3>' → 'I3'. 모르는 답은 오류로 본다."""
    found = _VERDICT.search(raw)
    if found is None:
        raise ValueError(f"알 수 없는 판정: {raw!r}")
    return SAFE if found.group(2) is None else found.group(2).upper()


def chat_classifier(model: ChatOpenAI) -> Classify:
    async def classify(text: str) -> str:
        reply = await model.ainvoke([{"role": "user", "content": text}])
        return parse_verdict(str(reply.content or ""))

    return classify


def strings(value: Any) -> list[str]:
    """JSON 모양 값 안의 문자열을 모두 꺼낸다 (툴 인자·결과)."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        value = list(value.values())
    if isinstance(value, (list, tuple)):
        return [s for v in value for s in strings(v)]
    return []


@dataclass(frozen=True)
class Finding:
    code: str
    name: str
    text: str  # 걸린 조각


@dataclass(frozen=True)
class Verdict:
    findings: tuple[Finding, ...] = ()
    checked: int = 0  # 판정한 조각 수
    unchecked: int = 0  # 판정 서버 오류로 판정하지 못한 조각 수

    @property
    def codes(self) -> list[str]:
        return sorted({f.code for f in self.findings})

    def summary(self, **extra: Any) -> dict:
        """DB·화면에 남기는 모양."""
        return {"checked": self.checked, "unchecked": self.unchecked,
                "flagged": [{"code": f.code, "name": f.name, "excerpt": f.text.strip()[:EXCERPT_CHARS], **extra}
                            for f in self.findings]}


@dataclass
class Judge:
    classify: Classify
    names: Mapping[str, str] = field(default_factory=dict)  # 분류 코드 → 이름
    chunk_chars: int = DEFAULT_CHUNK_CHARS
    max_chunks: int = DEFAULT_MAX_CHUNKS
    concurrency: int = DEFAULT_CONCURRENCY
    fail_closed: bool = False
    _sem: asyncio.Semaphore | None = field(default=None, init=False, repr=False)

    @classmethod
    def connect(cls, prefix: str, names: Mapping[str, str] | None = None,
                 env: Mapping[str, str] | None = None) -> Judge | None:
        """<prefix>_BASE_URL 이 비어 있으면 None (판정하지 않음)."""
        env = os.environ if env is None else env
        base_url = (env.get(f"{prefix}_BASE_URL") or "").strip()
        if not base_url:
            return None
        model_name = (env.get(f"{prefix}_MODEL") or "").strip()
        if not model_name:
            raise RuntimeError(f"{prefix}_BASE_URL 을 쓰려면 {prefix}_MODEL 도 적어야 합니다")
        kwargs: dict = {"model": model_name, "base_url": base_url, "temperature": 0, "max_tokens": 8, "max_retries": 1,
                        "api_key": env.get(f"{prefix}_API_KEY") or "none"}
        if timeout := env.get(f"{prefix}_TIMEOUT_SECONDS"):
            kwargs["timeout"] = float(timeout)
        return cls(classify=chat_classifier(ChatOpenAI(**kwargs)), names=dict(names or {}),
                   chunk_chars=int(env.get(f"{prefix}_CHUNK_CHARS") or DEFAULT_CHUNK_CHARS),
                   fail_closed=(env.get(f"{prefix}_FAIL") or "open").strip().lower() == "closed")

    def name(self, code: str) -> str:
        return self.names.get(code, code)

    async def pieces(self, texts: Iterable[str]) -> tuple[dict[str, list[str]], dict[str, str]]:
        """글마다 조각으로 나누고 조각마다 판정한다. 돌려줌: (글 → 조각들, 조각 → SAFE | 코드 | ERROR)."""
        texts = [t for t in dict.fromkeys(texts) if len(t.strip()) >= MIN_CHARS]
        total = sum(len(t) for t in texts)
        size = max(self.chunk_chars, math.ceil(total / self.max_chunks)) if texts else self.chunk_chars
        pieces = {t: split_chunks(t, size) for t in texts}
        unique = list(dict.fromkeys(c for chunks in pieces.values() for c in chunks if len(c.strip()) >= MIN_CHARS))
        return pieces, dict(zip(unique, await asyncio.gather(*(self._judge(c) for c in unique))))

    async def judge(self, texts: Iterable[str]) -> Verdict:
        _, verdicts = await self.pieces(texts)
        findings = tuple(Finding(v, self.name(v), chunk) for chunk, v in verdicts.items() if v not in (SAFE, ERROR))
        return Verdict(findings, checked=len(verdicts), unchecked=sum(v == ERROR for v in verdicts.values()))

    async def _judge(self, chunk: str) -> str:
        if self._sem is None:
            self._sem = asyncio.Semaphore(self.concurrency)
        async with self._sem:
            try:
                return await self.classify(chunk)
            except Exception:
                log.warning("Safeguard 판정 실패 (%d자 조각)", len(chunk), exc_info=True)
                return ERROR


# ── 판정 지점 (config/safeguard.yaml) ─────────────────────────


def load_config(path: str | None = None) -> dict:
    return load_yaml("safeguard.yaml", path)


def judge_for(point: str, config: Mapping[str, Any] | None = None, env: Mapping[str, str] | None = None,
              cls: type[Judge] = Judge) -> Judge | None:
    """판정 지점(send_check·publish_check·ingest_check, 툴 결과는 tool_results)에 쓸 판정기. 꺼져 있으면 None."""
    config = load_config() if config is None else config
    kind = config["points"][point]["judge"]
    judge = config["judges"][kind]
    return cls.connect(judge["env_prefix"], judge.get("categories"), env)


@cache
def hide_flagged() -> bool:
    """적재 때 걸린 청크(chunk.flagged)를 검색·열람에서 뺄지. 처음 읽은 값을 계속 쓴다."""
    return bool(load_config()["points"]["ingest_check"].get("hide_flagged"))


async def screen_chunks(judge: Judge | None, contents: list[str]) -> tuple[list[str | None], dict | None]:
    """청크마다 판정한다. 돌려줌: (청크마다 걸린 분류 코드 또는 None, 문서 요약). 판정기가 꺼져 있으면 ([None…], None)."""
    if judge is None:
        return [None] * len(contents), None
    verdicts = await asyncio.gather(*(judge.judge([text]) for text in contents))
    codes = [v.codes[0] if v.codes else None for v in verdicts]
    return codes, {"checked": sum(v.checked for v in verdicts), "unchecked": sum(v.unchecked for v in verdicts),
                   "flagged": [f for i, v in enumerate(verdicts) for f in v.summary(chunk_index=i)["flagged"]]}


@dataclass(frozen=True)
class ContentCheck:
    """발송 전 검사: 툴 인자 속 글을 판정해 권한 판정 context["content"] 로 넘긴다."""
    judge: Judge
    effects: frozenset[str]

    @classmethod
    def from_config(cls, config: Mapping[str, Any] | None = None,
                    env: Mapping[str, str] | None = None) -> ContentCheck | None:
        config = load_config() if config is None else config
        judge = judge_for("send_check", config, env)
        return None if judge is None else cls(judge, frozenset(config["points"]["send_check"]["effects"]))

    async def context(self, effect: str | None, arguments: Mapping[str, Any]) -> dict | None:
        """검사 대상이 아니면 None. risk: 걸린 분류 코드, checked: 모든 조각을 판정했는지."""
        if effect not in self.effects:
            return None
        verdict = await self.judge.judge(strings(arguments))
        return {"risk": verdict.codes, "risk_names": [self.judge.name(c) for c in verdict.codes],
                "checked": verdict.unchecked == 0}
