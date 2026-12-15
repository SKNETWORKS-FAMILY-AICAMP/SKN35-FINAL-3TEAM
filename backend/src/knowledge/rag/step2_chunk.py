# -*- coding: utf-8 -*-
"""2단계 청킹: 마크다운 글 → 구조 기준 조각 (RAG 재실험 2-2 '구조 512' 그대로).

- 절 경계: 제목(#)·조(제N조)·장/절/편·부칙·별표·굵은 글씨 한 줄. 절 안 블록 = 표(이어진 표 줄) / 글 문단(빈 줄에서 닫힘).
- 절이 상한(512 토큰) 안이면 한 단위. 넘치면 블록별로: 표는 행(줄), 글은 빈 줄 → 줄 → 문장 → 띄어쓰기 → 토큰 순으로 나눔.
- 단위를 상한까지 이어 붙임. 큰 절이 시작·끝나는 곳에서는 끊음. 겹침 없음.
- 조각은 원문의 이어진 글자 구간(a, b) — 글을 덧붙이거나 바꾸지 않는다.
토큰 수는 KURE-v3 토크나이저(tokenizer.json) 기준.
"""
from __future__ import annotations

import re
from bisect import bisect_left
from dataclasses import dataclass
from functools import lru_cache

from knowledge.rag import settings


@lru_cache(maxsize=1)
def _tokenizer():
    from tokenizers import Tokenizer
    tok = Tokenizer.from_file(str(settings.embedding_model_path() / "tokenizer.json"))
    tok.no_truncation()   # tokenizer.json 의 자르기(8192) 설정을 끈다 — 긴 문서도 끝까지 토큰 위치가 필요
    tok.no_padding()
    return tok


class _Doc:
    def __init__(self, text: str):
        self.text = text
        enc = _tokenizer().encode(text, add_special_tokens=False)
        self.offs = enc.offsets
        self.starts = [o[0] for o in self.offs]

    def ntok(self, a: int, b: int) -> int:
        return bisect_left(self.starts, b) - bisect_left(self.starts, a)


@dataclass
class Piece:
    index: int
    start: int
    end: int
    text: str
    tokens: int


SEPS = [re.compile(r"\n\s*\n"), re.compile(r"\n"), re.compile(r"(?<=[.!?。])\s+"), re.compile(r" +")]
HEAD = re.compile(r"^\s*(#{1,6}\s|(#+\s*)?제\s*\d+\s*(조|장|절|편)(의\s*\d+)?\s*[(（〔\[]?|부\s*칙|\[?별\s*표|\*\*[^*\n]{1,80}\*\*\s*$)")


def _cut_tokens(d: _Doc, a: int, b: int, size: int):
    i0, j = bisect_left(d.starts, a), bisect_left(d.starts, b)
    bounds = [a] + [d.offs[i][0] for i in range(i0 + size, j, size)] + [b]
    return [(bounds[k], bounds[k + 1]) for k in range(len(bounds) - 1) if bounds[k + 1] > bounds[k]]


def _rsplit(d: _Doc, a: int, b: int, size: int, seps=SEPS):
    """구간 (a,b)를 size 이하 조각들로. 나눔 표시는 앞 조각에 붙여 글자를 하나도 잃지 않는다."""
    if d.ntok(a, b) <= size:
        return [(a, b)]
    if not seps:
        return _cut_tokens(d, a, b, size)
    sep, rest = seps[0], seps[1:]
    cuts = [m.end() + a for m in sep.finditer(d.text[a:b]) if 0 < m.end() < b - a]
    if not cuts:
        return _rsplit(d, a, b, size, rest)
    out, p = [], a
    for c in cuts + [b]:
        out += _rsplit(d, p, c, size, rest)
        p = c
    return out


def _lines(text: str):
    out, p = [], 0
    for ln in text.split("\n"):
        out.append((p, p + len(ln) + 1, ln))
        p += len(ln) + 1
    if out:
        a, b, ln = out[-1]
        out[-1] = (a, min(b, len(text)), ln)
    return out


def _is_table(ln: str, in_html: bool) -> bool:
    s = ln.strip()
    return in_html or s.startswith("|") or s.startswith("<table") or s.startswith("<tr") or s == "</table>"


def chunk_text(text: str, size: int = settings.CHUNK_TOKENS) -> list[Piece]:
    d = _Doc(text)
    lines = _lines(d.text)
    # 1) 절: 제목 줄에서 새로 시작. 절 안 블록: 표(연속 표 줄) / 글 문단(빈 줄에서 닫힘). 빈 줄은 앞 블록에 붙임.
    sections, blocks, in_html, closed = [], [], False, True
    for a, b, ln in lines:
        s_ = ln.strip()
        t = _is_table(ln, in_html)
        if s_.startswith("<table"):
            in_html = True
        if s_ == "</table>":
            in_html = False
        if not t and s_ and HEAD.match(ln) and blocks:
            sections.append(blocks); blocks = []; closed = True
        if not s_:
            if blocks:
                blocks[-1][2] = b
            else:
                blocks.append(["P", a, b])
            closed = True
            continue
        k = "T" if t else "P"
        if blocks and blocks[-1][0] == k and (k == "T" or not closed):
            blocks[-1][2] = b
        else:
            blocks.append([k, a, b])
        closed = False
    if blocks:
        sections.append(blocks)
    # 2) 절이 size 이하면 한 단위. 넘치면 블록별로: 표는 행(줄), 글은 재귀로 나눔
    units, prev_big = [], False  # (a, b, 여기서 끊기)
    for sec in sections:
        a, b = sec[0][1], sec[-1][2]
        if d.ntok(a, b) <= size:
            units.append((a, b, prev_big)); prev_big = False
            continue
        first = True
        for k, ba, bb in sec:
            if d.ntok(ba, bb) <= size:
                parts = [(ba, bb)]
            elif k == "T":
                parts = []
                for la, lb, _ in lines:
                    if la >= ba and lb <= bb:
                        parts += _rsplit(d, la, lb, size)
            else:
                parts = _rsplit(d, ba, bb, size)
            for pa, pb in parts:
                units.append((pa, pb, first)); first = False
        prev_big = True
    # 3) 이어 붙이기: size까지. 큰 절이 시작·끝나는 곳에서는 끊음. 겹침 없음.
    spans, ca, cb, ct = [], None, None, 0
    for a, b, brk in units:
        t = d.ntok(a, b)
        if ca is not None and (brk or ct + t > size):
            spans.append((ca, cb)); ca = None
        if ca is None:
            ca, cb, ct = a, b, t
        else:
            cb, ct = b, ct + t
    if ca is not None:
        spans.append((ca, cb))
    out = []
    for a, b in spans:
        if d.text[a:b].strip():
            out.append(Piece(len(out), a, b, d.text[a:b], d.ntok(a, b)))
    return out
