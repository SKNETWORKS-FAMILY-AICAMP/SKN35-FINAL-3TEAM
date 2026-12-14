# -*- coding: utf-8 -*-
"""표 → 표 청크 글.

  content    : 마크다운 표 (사람·LLM 이 읽는 모양)
  embed_text : 행마다 '열이름: 값; 열이름: 값' (검색용 — 값이 어느 열인지 글로 남겨야 '보고 기한' 같은 질문에 맞는다)
큰 표(상한 초과)는 본문 행을 묶음으로 나누고, 묶음마다 머리행을 다시 붙인다.
병합 칸은 격자로 펼쳐 덮는 행·열마다 같은 값을 넣는다 (나뉜 묶음에서도 값이 빠지지 않게).
"""
from __future__ import annotations

import re


def grid(table: dict, owners: bool = False):
    """파서 table(rows, cols, cells[r,c,rs,cs,text]) → 펼친 격자 (병합 칸은 덮는 칸마다 같은 글).
    owners=True 면 (격자, 칸 번호 격자)를 돌려준다 — 가로 병합으로 반복된 값인지 '같은 칸'으로 가리기 위해."""
    R, C = table.get("rows") or 0, table.get("cols") or 0
    g = [["" for _ in range(C)] for _ in range(R)]
    own = [[-1 for _ in range(C)] for _ in range(R)]
    for k, cell in enumerate(table.get("cells", [])):
        for r in range(cell["r"], min(R, cell["r"] + max(1, cell.get("rs", 1)))):
            for c in range(cell["c"], min(C, cell["c"] + max(1, cell.get("cs", 1)))):
                g[r][c] = (cell.get("text") or "").strip()
                own[r][c] = k
    return (g, own) if owners else g


_UNIT = re.compile(r"^[\(\[<〈［]?\s*단위\s*[:：]")


def peel_unit_row(table: dict):
    """맨 윗줄이 글 든 칸 하나뿐인 단위 표시('(단위: 배, %)')면 그 줄을 떼어 (남은 표, 단위 글)을 돌려준다. (12-11)
    왜: 떼지 않으면 첫 행이 머리행이 되어 모든 값 앞에 '(단위: 배, %):' 가 열 이름으로 붙었다 (v6 개발셋 k250315).
    그 줄을 덮는 세로 병합 칸이 있으면(단위 칸이 머리칸을 겸함) 떼지 않는다."""
    cells = table.get("cells") or []
    R = table.get("rows") or 0
    top = [c for c in cells if c["r"] == 0 and (c.get("text") or "").strip()]
    if R < 3 or len(top) != 1 or not _UNIT.match(top[0]["text"].strip()):
        return table, ""
    if any(c["r"] == 0 and max(1, c.get("rs", 1)) > 1 for c in cells):
        return table, ""
    rest = [dict(c, r=c["r"] - 1) for c in cells if c["r"] > 0]
    return dict(table, rows=R - 1, cells=rest), top[0]["text"].strip()


def header_rows(table: dict) -> list[int]:
    """머리행: 파서가 표시한 행(h)이 위에서부터 이어진 만큼. 표시가 없으면 첫 행 (행이 2개 이상일 때만)."""
    R = table.get("rows") or 0
    marked = {c["r"] + k for c in table.get("cells", []) if c.get("h") for k in range(max(1, c.get("rs", 1)))}
    rows = []
    for r in range(R):
        if r in marked:
            rows.append(r)
        else:
            break
    if not rows and R >= 2:
        # 표시가 없으면 첫 행. 첫 행 칸이 아래로 병합돼 있으면(2단 머리: '보안등급' 아래 세부 칸) 그 병합이 덮는 행까지
        last = max((c["r"] + max(1, c.get("rs", 1)) - 1 for c in table.get("cells", []) if c["r"] == 0), default=0)
        rows = list(range(0, min(last, R - 2) + 1))      # 본문 행이 하나는 남게
    return rows


def _esc(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def markdown(g: list[list[str]], head: list[int], body: list[int]) -> str:
    if not g or not g[0]:
        return ""
    C = len(g[0])
    rows = [g[r] for r in head] + [g[r] for r in body]
    if not head:                                   # 머리행 없는 표: 빈 머리로 마크다운 모양만 맞춘다
        rows = [[""] * C] + rows
        head = [None]
    lines = ["| " + " | ".join(_esc(x) for x in rows[0]) + " |", "|" + "---|" * C]
    for row in rows[1:]:
        lines.append("| " + " | ".join(_esc(x) for x in row) + " |")
    return "\n".join(lines)


def column_names(g: list[list[str]], head: list[int]) -> list[str]:
    """열 이름: 머리행이 여러 줄이면 위에서 아래로 이어 붙인다 (같은 글 반복은 한 번만 — 병합 머리칸)."""
    if not g:
        return []
    names = []
    for c in range(len(g[0])):
        parts = []
        for r in head:
            t = g[r][c]
            if t and (not parts or parts[-1] != t):
                parts.append(t)
        names.append(" ".join(parts))
    return names


def serialize_rows(g: list[list[str]], head: list[int], body: list[int], own=None) -> str:
    names = column_names(g, head)
    out = []
    for r in body:
        cells = []
        for c, v in enumerate(g[r]):
            # 빈 칸, 가로 병합으로 반복된 같은 칸은 한 번만 (값이 같아도 다른 칸이면 둘 다 쓴다)
            if not v or (own is not None and c > 0 and own[r][c] == own[r][c - 1] and own[r][c] >= 0):
                continue
            out_name = names[c] if c < len(names) else ""
            cells.append(f"{out_name}: {v}" if out_name and out_name != v else v)
        if cells:
            out.append("; ".join(cells))
    return "\n".join(out)


def split_rows(g, head, max_tokens: int, count, fixed: int = 0, own=None) -> list[list[int]]:
    """본문 행을 묶음으로: 각 묶음이 마크다운(content)으로도, 행 풀어쓰기(embed_text)로도 상한 안에 들게.
    fixed: 경로·안내 문장 등 고정 토큰. 풀어쓰기는 열 이름이 행마다 반복돼 마크다운보다 길 수 있다."""
    R = len(g)
    body = [r for r in range(R) if r not in head]
    if not body:
        return [[]]
    # 토큰은 줄마다 더해진다고 보고(줄바꿈 경계라 거의 정확) 머리 부분 + 행 줄 토큰을 쌓는다 — 큰 표에서도 빠르게
    base = fixed + count(markdown(g, head, []))
    groups, cur, used = [], [], base
    for r in body:
        t = max(count("| " + " | ".join(_esc(x) for x in g[r]) + " |"), count(serialize_rows(g, head, [r], own))) + 1
        if cur and used + t > max_tokens:
            groups.append(cur)
            cur, used = [], base
        cur.append(r)
        used += t
    if cur:
        groups.append(cur)
    return groups
