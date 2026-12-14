# -*- coding: utf-8 -*-
"""섹션 나무 → 청크.

순서
  1) 단위 정하기: 자식 제목이 없는 제목 마디(규정이면 조, 보고서면 가장 깊은 제목)가 한 단위.
     자식 제목이 있는 마디의 자기 글(장 아래 첫 조 앞 글 등)은 따로 '머리 단위'.
  2) 단위가 상한보다 길면 항목 경계(① → 1. → 가. …, 나무 그대로)에서 나누고, 그래도 긴 조각은 문장 → 토큰 순으로 자른다.
  3) 상한 안에서, 하한보다 짧은 청크는 같은 부모 아래 이웃(형제·머리 단위)과 합친다. 표 청크는 합치지 않는다.
  4) 표는 단위 글과 따로 청크로 (캡션·안내 문장 포함, 큰 표는 행 묶음 + 머리행 반복).
  5) 각주는 그 기호를 처음 언급한 청크 끝에 붙인다 (못 찾으면 바로 앞 청크).
겹침(overlap)은 두지 않는다 — 맥락은 embed_text 앞의 제목 경로가 준다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from knowledge.ingestion.chunkers import tables as T
from knowledge.ingestion.chunkers import tokens
from knowledge.ingestion.chunkers.tree import Node, Piece, build_tree


@dataclass
class Config:
    max_tokens: int = 512          # 청크 상한 (embed_text 기준). 평가에서 512 / 1024 비교
    min_tokens: int = 64           # 이보다 짧으면 이웃과 합친다
    prompt_limit: int = 8000       # 프롬프트용 문서: 이 안이면 청킹 없이 마크다운 통째로


@dataclass
class Draft:
    path: list
    lines: list = field(default_factory=list)      # [(글, 원래 element 번호, 쪽들, 종류)]
    sections: list = field(default_factory=list)   # 들어 있는 단위 제목들 (합친 청크 추적)
    kind: str = "text"
    table_part: str | None = None
    embed_body: str | None = None                  # 표: 행 풀어 쓴 글 (없으면 content 그대로)

    def text(self) -> str:
        return "\n".join(t for t, *_ in self.lines)


def _prefix(title: str, path: list) -> str:
    return " > ".join([x for x in [title, *path] if x]) + "\n"


# ------------------------------------------------------------------ 마디 → 글 줄
def _own_lines(node: Node) -> list:
    """마디 자신의 줄: 제목 줄(제목 마디) + 표가 아닌 조각."""
    out = []
    if node.is_heading and node.label:
        out.append((node.label, node.el, node.pages, "heading"))
    out += [(p.text, p.el, p.pages, p.kind) for p in node.pieces if p.kind != "table"]
    return out


def _all_lines(node: Node) -> list:
    out = _own_lines(node)
    for c in node.children:
        out += _all_lines(c)
    return out


def _tables(node: Node) -> list:
    out = [p for p in node.pieces if p.kind == "table"]
    for c in node.children:
        out += _tables(c)
    return out


def _tok_lines(lines) -> int:
    return tokens.count("\n".join(t for t, *_ in lines)) if lines else 0


# ------------------------------------------------------------------ 긴 단위 나누기
def _split_sentences(text: str) -> list[str]:
    """문장 끝(., ?, !, 。 뒤 공백)에서 나눈다. '1.5배' 같은 숫자 안 점은 공백이 없어 안 나뉜다."""
    parts = re.split(r"(?<=[.?!。])\s+", text)
    return [p for p in parts if p.strip()]


def _pack_lines(lines: list, budget: int) -> list[list]:
    """줄들을 상한 안에서 차례로 담는다. 한 줄이 넘치면 문장으로, 문장도 넘치면 토큰으로 자른다."""
    out, cur = [], []
    for line in lines:
        text, el, pages, kind = line
        pieces = [line]
        if tokens.count(text) > budget:
            sents = []
            for s in _split_sentences(text):
                sents += tokens.cut(s, budget) if tokens.count(s) > budget else [s]
            pieces = [(s, el, pages, kind) for s in sents]
        for p in pieces:
            if cur and _tok_lines(cur + [p]) > budget:
                out.append(cur)
                cur = []
            cur.append(p)
    if cur:
        out.append(cur)
    return out


def _pack_node(node: Node, budget: int) -> list[list]:
    """마디를 상한 안의 줄 묶음들로. 통째로 들어가면 하나, 아니면 [자기 줄] + 자식 항목들을 경계로 나눈다."""
    lines = _all_lines(node)
    if _tok_lines(lines) <= budget:
        return [lines] if lines else []
    blocks = [("own", _own_lines(node))] + [("child", c) for c in node.children]
    out, cur = [], []
    for what, b in blocks:
        bl = b if what == "own" else _all_lines(b)
        if not bl:
            continue
        if _tok_lines(bl) > budget:
            if cur:
                out.append(cur)
                cur = []
            out += _pack_lines(bl, budget) if what == "own" or not b.children else _pack_node(b, budget)
        elif cur and _tok_lines(cur + bl) > budget:
            out.append(cur)
            cur = list(bl)
        else:
            cur += bl
    if cur:
        out.append(cur)
    return out


# ------------------------------------------------------------------ 단위 → 초안
def _unit_drafts(node: Node, path: list, title: str, cfg: Config) -> list[Draft]:
    budget = cfg.max_tokens - tokens.count(_prefix(title, path))
    label = node.label if node.is_heading else ""
    drafts = [Draft(path, g, [label] if label else []) for g in _pack_node(node, budget)]
    # 제목 줄만 있는 단위(내용 없는 '제1장 총칙')는 청크로 내지 않는다 — 그 제목은 자식 청크들의 경로에 남는다
    drafts = [d for d in drafts if any(k != "heading" for *_, k in d.lines)]
    for p in _tables(node):
        drafts += _table_drafts(p, path, title, cfg)
    return drafts


def _table_drafts(p: Piece, path: list, title: str, cfg: Config) -> list[Draft]:
    intro = [(q.text, q.el, q.pages, q.kind) for q in p.intro]
    t, unit = T.peel_unit_row(p.table or {})          # (12-11) 맨 윗줄 '(단위: 배, %)' 는 열 이름이 아니라 표 제목 쪽
    if unit:
        intro.append((unit, p.el, p.pages, "caption"))
    ctx = (p.context + "\n") if getattr(p, "context", "") else ""   # 표 앞 문장 복사본 → 검색용 글에만
    g, own = T.grid(t, owners=True)
    if not g or not g[0]:
        return [Draft(path, intro + [(p.text, p.el, p.pages, "table")], kind="table")]
    head = T.header_rows(t)
    body = [r for r in range(len(g)) if r not in head]
    fixed = tokens.count(_prefix(title, path)) + _tok_lines(intro) + (tokens.count(ctx) if ctx else 0)
    full = max(tokens.count(T.markdown(g, head, body)), tokens.count(T.serialize_rows(g, head, body, own)))
    groups = [body] if fixed + full <= cfg.max_tokens else T.split_rows(g, head, cfg.max_tokens, tokens.count, fixed, own)
    out = []
    for k, grp in enumerate(groups):
        md = T.markdown(g, head, grp)
        rows = T.serialize_rows(g, head, grp, own) or " | ".join(T.column_names(g, head))
        intro_txt = "\n".join(x for x, *_ in intro)
        out.append(Draft(path, intro + [(md, p.el, p.pages, "table")], kind="table",
                         table_part=f"{k + 1}/{len(groups)}" if len(groups) > 1 else None,
                         # (12-12) 문맥은 첫 조각에만: 조각마다 붙이면 같은 문장으로 시작하는 청크가 여럿 생겨 상위를 몰아 차지했다
                         #   (v6 개발셋 k250053#3 16→23위, k250066#2 4→6위)
                         embed_body=(ctx if k == 0 else "") + (intro_txt + "\n" if intro_txt else "") + rows))
    return out


def _walk(node: Node, path: list, title: str, cfg: Config, out: list):
    here = path + [node.label] if node.is_heading else path
    if not any(c.is_heading for c in node.children):
        out += _unit_drafts(node, here, title, cfg)
        return
    # 자식 제목이 있으면: 자기 글 + 제목 아닌 자식(항목) = 머리 단위, 그다음 제목 자식마다 재귀
    head = Node(node.family, node.kind, node.label, node.depth, node.order, node.pieces,
                [c for c in node.children if not c.is_heading], node.el, node.pages)
    out += _unit_drafts(head, here, title, cfg)
    for c in node.children:
        if c.is_heading:
            _walk(c, here, title, cfg, out)


# ------------------------------------------------------------------ 짧은 청크 합치기
def _common(a: list, b: list) -> list:
    k = 0
    while k < min(len(a), len(b)) and a[k] == b[k]:
        k += 1
    return a[:k]


def _merge_short(drafts: list[Draft], title: str, cfg: Config) -> list[Draft]:
    out = []
    for d in drafts:
        if out and d.kind != "table" and out[-1].kind != "table":
            a = out[-1]
            com = _common(a.path, d.path)
            # 형제(부모 같음)이거나, 부모의 머리 단위와 그 첫 자식일 때만
            near = len(com) >= max(len(a.path), len(d.path)) - 1
            short = _tok_lines(a.lines) < cfg.min_tokens or _tok_lines(d.lines) < cfg.min_tokens
            if near and short:
                # 합친 경로(공통 앞부분)에서 빠지는 제목은 본문 줄로 남긴다 — 그 제목 줄이 청크 안에 없던 경우만
                def lost(x: Draft):
                    return [(lab, None, [], "heading") for lab in x.path[len(com):] if not any(t == lab for t, *_ in x.lines)]
                lines = lost(a) + list(a.lines) + lost(d) + list(d.lines)
                if tokens.count(_prefix(title, com)) + _tok_lines(lines) <= cfg.max_tokens:
                    out[-1] = Draft(com, lines, a.sections + d.sections)
                    continue
        out.append(d)
    return out


# ------------------------------------------------------------------ 각주
_FN_MARK = re.compile(r"^(\*{1,3}|※\s*\d*|주\s*\d+\)|\d{1,2}\)|[①-⑳])")


def _attach_footnotes(drafts: list[Draft], footnotes: list):
    for el, text, pages in footnotes:
        m = _FN_MARK.match(text)
        target = None
        if m:
            mark = m.group(1).strip()
            for d in drafts:
                body = d.text()
                k = body.find(mark)
                if k > 0 and not body[k - 1].isspace():            # 본문 낱말에 붙은 기호 ('규정1)', '금액*')
                    target = d
                    break
        if target is None:                                       # 못 찾으면: 그 각주보다 앞에 나온 마지막 청크
            before = [d for d in drafts if any(e is not None and e < el for _, e, *_ in d.lines)]
            target = before[-1] if before else (drafts[-1] if drafts else None)
        if target is not None:
            target.lines.append((text, el, pages, "footnote"))


# ------------------------------------------------------------------ 바깥 입구
def chunk_document(parsed: dict, cfg: Config | None = None, perms: dict | None = None) -> list[dict]:
    """파서 결과(dict) → 청크 목록 (ERD chunk 열 + 추적용 필드). perms: owner_department_id·scope·security_level."""
    cfg = cfg or Config()
    perms = perms or {}
    elements = parsed.get("elements") or []
    tree = build_tree(elements, Path(parsed.get("file_name") or "").stem)
    drafts: list[Draft] = []
    _walk(tree.root, [], tree.title, cfg, drafts)
    drafts = _merge_short(drafts, tree.title, cfg)
    _attach_footnotes(drafts, tree.footnotes)
    out = []
    for i, d in enumerate(drafts):
        content = d.text()
        prefix = _prefix(tree.title, d.path)
        embed = prefix + (d.embed_body if d.embed_body is not None else content)
        kinds = {k for *_, k in d.lines if k in ("text", "list")}
        kind = d.kind if d.kind == "table" else ("list" if kinds == {"list"} else "mixed" if kinds == {"text", "list"} else "text")
        pages = sorted({p for *_, ps, _ in d.lines for p in (ps or [])})
        out.append({
            "chunk_index": i,
            "document_version_id": parsed.get("document_version_id"),
            "doc_title": tree.title,
            "heading_path": d.path,
            "sections": d.sections,
            "kind": kind,
            "content": content,
            "embed_text": embed,
            "tokens": tokens.count(embed),
            "page": pages[0] if pages else None,        # ERD chunk.page (HWPX 는 쪽이 없어 None)
            "pages": pages,
            "table_part": d.table_part,
            "elements": sorted({e for _, e, *_ in d.lines if e is not None}),
            "owner_department_id": perms.get("owner_department_id"),
            "scope": perms.get("scope"),
            "security_level": perms.get("security_level"),
        })
    return out


def for_prompt(parsed: dict, cfg: Config | None = None) -> dict:
    """프롬프트용 문서: 상한 안이면 마크다운 통째로, 넘으면 청크 목록 (어느 청크를 넣을지는 쓰는 쪽이 고른다)."""
    cfg = cfg or Config()
    md = parsed.get("markdown") or ""
    n = tokens.count(md)
    if n <= cfg.prompt_limit:
        return {"mode": "whole", "tokens": n, "text": md}
    return {"mode": "chunks", "tokens": n, "chunks": chunk_document(parsed, cfg)}
