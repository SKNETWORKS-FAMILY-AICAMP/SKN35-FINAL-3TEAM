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


_UNIT = re.compile(r"^[\(\[<〈［]?\s*(단위|unit)\s*[:：]", re.I)
TOP_MAX = 5               # 표 제목·단위 줄로 볼 수 있는 맨 위 줄 수
HEAD_MIN = 3              # 그 아래 머리행에 있어야 할 글 든 칸 수 (이름|값 두 칸짜리 표에서 값을 열 이름으로 만들지 않게)


def _title_row(row: list[dict], cols: int) -> bool:
    """열 이름이 아닌 줄인가: 빈 줄, 단위 표시만 있는 줄, 표 제목 줄.
    제목 줄 = 첫 열에서 시작하는 글 하나뿐(단위 표시는 세지 않음)이거나, 첫 열에서 시작해 HEAD_MIN 열·표 너비의 절반을 넘는 칸 + 다른 글 한 종류.
    첫 열이 비고 뒤 열에만 글이 있으면 제목이 아니라 윗단 머리('' | '2025년')일 수 있어 아니라고 본다."""
    texts = [c for c in row if not _UNIT.match(c["text"].strip())]
    if not texts:
        return True
    first = min(texts, key=lambda c: c["c"])
    if first["c"] != 0 or not re.search(r"[^\W\d_]", first["text"]):      # 숫자뿐인 칸은 제목이 아니라 값이다
        return False
    others = {c["text"].strip() for c in texts if c is not first}
    width = max(1, first.get("cs", 1))
    return not others or (len(others) == 1 and width >= HEAD_MIN and width * 2 > cols)


def peel_top_rows(table: dict):
    """맨 위의 표 제목·단위·빈 줄을 떼어 (남은 표, 뗀 글)을 돌려준다. 뗄 것이 없으면 (table, "").

    왜: 떼지 않으면 그 줄이 머리행이 되어 모든 값 앞에 '(단위: 배, %):' 나 표 제목이 열 이름으로 붙고, 진짜 열 이름은 본문 행이 된다.
      단위 줄(12-11, v6 개발셋 k250315) → 제목 줄까지 (12-21, v7 엑셀: 제목 → '(2026년 12월)' → 기준년도 → 진짜 열 이름).
      Docling 은 엑셀 표의 0행만 머리행으로 표시하므로 표시(h)는 믿을 근거가 못 된다.
    조건: 뗀 줄 바로 아래가 글 든 칸 HEAD_MIN 개 이상인 줄이고, 그 아래 본문이 한 줄은 남아야 한다. 아니면 단위 줄만 뗀다.
      아래 본문에도 표 너비를 다 덮는 줄이 있으면('1. …' '2. …' 구획 줄이 이어지는 목록) 맨 윗줄도 구획이라 떼지 않는다. 표 끝에 이어진 것은 각주라 보지 않는다.
      뗄 줄에 걸친 세로 병합 칸이 있으면(제목 칸이 머리칸을 겸함) 거기서 멈춘다."""
    cells, R, C = table.get("cells") or [], table.get("rows") or 0, table.get("cols") or 0
    by_row = [[] for _ in range(R)]
    for c in cells:
        if (c.get("text") or "").strip() and c["r"] < R:
            by_row[c["r"]].append(c)
    tall = min((c["r"] for c in cells if max(1, c.get("rs", 1)) > 1), default=R)
    units = n = 0
    while n < min(TOP_MAX, R - 2, tall) and _title_row(by_row[n], C):
        n += 1
        if units == n - 1 and all(_UNIT.match(c["text"].strip()) for c in by_row[n - 1]):
            units = n
    wide = [len(row) == 1 and max(1, row[0].get("cs", 1)) >= C for row in by_row[n + 1:]]
    while wide and wide[-1]:
        wide.pop()
    sections = any(wide)
    if n > units and (sections or len(by_row[n]) < HEAD_MIN):
        n = units
    if not n:
        return table, ""
    top = [" ".join(c["text"].strip() for c in sorted(row, key=lambda c: c["c"])) for row in by_row[:n]]
    rest = [dict(c, r=c["r"] - n) for c in cells if c["r"] >= n]
    return dict(table, rows=R - n, cells=rest), "\n".join(t for t in top if t)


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
