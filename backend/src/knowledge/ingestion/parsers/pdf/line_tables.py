# -*- coding: utf-8 -*-
"""선 기반 표 만들기: 표 테두리 선으로 격자를 직접 만들고 칸에 글자를 넣는다 (표 모델 결과 대신).

왜 필요한가
  한국 공문서 표는 대부분 테두리가 그려져 있다. 그런데 표 구조 모델(TableFormer)은 영어 논문·재무 표 위주로 학습돼
  병합 많은 서식표·결재란·넓은 격자에서 행·열을 자주 틀린다(시험셋 v2: 기본형 표 구조 일치 15/62).
  모델 결과를 선으로 고치는 방식(예전 table_spans)은 모델이 처음부터 틀리면 고칠 범위가 좁아 12-16 에 쪼개진 열 잇기(split_columns)만 남기고 뺐다.
  선이 그려진 표는 선 자체가 정답 구조이므로, 선으로 바로 만든다.

방법
  1) 가로·세로 선을 서로 닿는 것끼리 묶어 '선 덩어리'를 만든다 → 가로선 2개·세로선 2개 이상이면 표 후보.
  2) 덩어리 안 가로선 y, 세로선 x를 SNAP pt 안으로 모아 행·열 경계로 쓴다 → 격자.
  3) 이웃 격자 칸 사이 경계에 선이 칸 길이의 COVER 이상 그려져 있지 않으면 같은 칸(병합)으로 잇는다.
     이은 결과가 직사각형이 아니면 그 표는 포기한다(모델 결과를 그대로 둔다).
  4) 낱말 위치(글자층)로 칸마다 글자를 넣는다 — 위→아래, 왼→오른 순서.
  5) 같은 쪽의 Docling 표와 자리가 겹치면(IoU ≥ MATCH_IOU) 그 표의 구조를 선 격자로 바꾼다.
  6) 표 위치를 선 격자 상자로 고치고, 새 표 자리 안의 본문 글자·그림 중 글자가 이미 표에 들어간 것은 지운다(중복).
  7) 예전 Docling 표 자리 안이었지만 선 격자 밖인 낱말(표 아래 서명란 등)은 표 앞·뒤 본문 글자로 되살린다.
  안전장치: 원래 표 글자의 KEEP_CHARS 이상이 바꾼 뒤에도 나오지 않으면 바꾸지 않는다.

  이 파일은 후보를 만들고(line_candidates) 모델 표 자리에 맞는지 본다(line_choice). 근거끼리의 순위는 arbiter 가 정한다.

트인 표
  - 양옆이나 위·아래 테두리가 없으면 먼저 가상 테두리를 놓는다 (OPEN_EDGES, open_edges).
  - 그래도 선 묶음이 모델 표보다 가로로 많이 좁거나(WIDTH_COVER) 가로선이 바깥 세로선 밖으로 나가면(SIDE_TOL·OPEN_MIN) 쓰지 않는다.
엄격 격자와 늘려 만들기
  - 엄격 격자(build_grid)는 바깥 테두리와 열 경계선이 충분히 그려진 표만 만든다. 포기하면 늘려 만들기(build_grid_greedy)를 쓴다.
버리는 것
  - 맨 위·맨 아래의 얇은 빈 행(EDGE_ROW), 위에서 아래까지 빈 칸 하나인 바깥 열.
하지 않는 일
  - 모델이 못 찾은 표 넣기는 line_fill·rule_tables 가 한다. 선이 없는 표, 낱말 위치가 없는 스캔은 건드리지 않는다.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from knowledge.ingestion.parsers.pdf.thresholds import (DUP_CHARS, DUP_INSIDE, GREEDY_IOU, KEEP_CHARS,  # 고르기 기준 (5단계)
                                                       PAIR_IOU as MATCH_IOU, VIRTUAL_IOU)
from knowledge.ingestion.parsers.pdf import apply
from knowledge.ingestion.parsers.pdf.boxes import iou
from knowledge.ingestion.parsers.pdf.candidates import TableCandidate
from knowledge.ingestion.parsers.pdf.open_edges import close_open_edges, close_open_ends
from knowledge.ingestion.parsers.pdf.pdf_lines import PageLines
from knowledge.ingestion.parsers.pdf.stacked_cells import lumped_values, split_lumps, value_cells
from knowledge.ingestion.parsers.pdf.words import order_words
from docling_core.types.doc import BoundingBox, CoordOrigin, DoclingDocument, TableCell, TableData, TableItem

SNAP = 2.0          # 이만큼 안의 선 위치는 같은 경계로 본다 (pt)
TOUCH = 3.0         # 선 끝이 이만큼 안이면 닿았다고 본다 (pt)
PIECE_GAP = 0.5     # 세로선 토막 사이가 이만큼 안이면 이어진 한 선 (pt, _greedy_vkind 의 토막 잇기와 같은 값)
COVER = 0.6         # 경계 길이의 이 비율 이상 선이 있어야 '칸을 가르는 선'
MIN_CELL = 4.0      # 이보다 좁은 행·열은 이중선 틈으로 보고 합친다 (pt)
BORDER = 0.8        # 바깥 테두리 네 변이 각각 이 비율 이상 그려져 있어야 '선이 다 그려진 표'
COL_LINE = 0.5      # 안쪽 열 경계마다 세로선이 표 높이의 이 비율 이상 있어야 한다
WIDTH_COVER = 0.9   # 선 묶음 너비가 Docling 표 너비의 이 비율 미만이면 '양옆이 트인 표'로 보고 손대지 않는다
SIDE_TOL = 6.0      # 가로선이 바깥 세로선보다 이만큼(pt) 넘게 나가면 '튀어나감'
OPEN_MIN = 2        # 튀어나간 가로선이 이 개수 이상이면 그쪽이 트인 표
EDGE_ROW = 20.0     # 맨 위·맨 아래 빈 행이 이보다 얇으면(pt) 쪽에서 잘린 행 조각으로 보고 버린다
OPEN_EDGES = True   # 양옆이 트인 표에 가상 세로 테두리를 합성해 선 격자로 만든다 (open_edges — kordoc 이식)
GREEDY = True       # 우리 격자가 포기한 표를 kordoc createMatrix 방식(build_grid_greedy)으로 다시 만든다
GREEDY_COVER = 0.75 # kordoc: 칸 경계 길이의 75% 이상을 선이 덮어야 칸을 가르는 선
GREEDY_TOL = 4.0    # kordoc: 선 위치 오차 max(4 × 선 굵기, 4) — 굵기 정보가 없어 4


@dataclass
class LineTableLog:
    replaced: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    items: list = field(default_factory=list, repr=False)   # 바꾸거나 넣은 표 객체 (참조 번호는 뒤 삭제로 바뀌므로 객체로 잡는다)


def _clusters(vals: list[float], tol: float) -> list[float]:
    out: list[list[float]] = []
    for v in sorted(vals):
        if out and v - out[-1][-1] <= tol:
            out[-1].append(v)
        else:
            out.append([v])
    return [sum(c) / len(c) for c in out]


def _drop_thin(edges: list[float]) -> list[float]:
    """이중선 사이 아주 좁은 행·열을 없앤다."""
    out = [edges[0]]
    for e in edges[1:]:
        if e - out[-1] < MIN_CELL:
            out[-1] = (out[-1] + e) / 2
        else:
            out.append(e)
    return out


def _groups(pl: PageLines) -> list[tuple[list, list]]:
    """서로 닿는 가로·세로 선 묶음 [(가로선들, 세로선들)]."""
    hs, vs = list(pl.h), list(pl.v)
    n = len(hs) + len(vs)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, (y, x0, x1) in enumerate(hs):
        for j, (x, y0, y1) in enumerate(vs):
            if x0 - TOUCH <= x <= x1 + TOUCH and y0 - TOUCH <= y <= y1 + TOUCH:
                parent[find(i)] = find(len(hs) + j)
    # 글자 줄마다 토막으로 그린 세로선: 가로선에 안 닿는 가운데 토막도 끝이 맞닿은 토막과 한 선이다. 따로 두면 그 토막들이
    # 묶음에서 빠져 이름 열과 첫 숫자 열이 한 칸이 됐다 (v8 임금근로 12~16쪽 '86.보건업 113.5', 2026-12-22)
    order = sorted(range(len(vs)), key=lambda j: vs[j][1])
    for n_, j in enumerate(order):
        x, _, y1 = vs[j]
        for k in order[n_ + 1:]:
            if vs[k][1] > y1 + PIECE_GAP:
                break
            if abs(vs[k][0] - x) <= SNAP:
                parent[find(len(hs) + j)] = find(len(hs) + k)
    out: dict[int, tuple[list, list]] = {}
    for i, h in enumerate(hs):
        out.setdefault(find(i), ([], []))[0].append(h)
    for j, v in enumerate(vs):
        out.setdefault(find(len(hs) + j), ([], []))[1].append(v)
    return [g for g in out.values() if len(g[0]) >= 2 and len(g[1]) >= 2]


def _covered(segs, pos, lo, hi, horizontal: bool) -> bool:
    """pos 위치(가로선이면 y, 세로선이면 x)에서 lo~hi 구간이 선으로 COVER 이상 덮였나."""
    tot = 0.0
    for a, b0, b1 in segs:
        if abs(a - pos) <= SNAP:
            tot += max(0.0, min(b1, hi) - max(b0, lo))
    return tot >= COVER * (hi - lo)


def build_grid(hs, vs):
    """선 묶음 → (행 경계 ys, 열 경계 xs, 칸 목록[(r0, r1, c0, c1)]). 직사각형이 안 되면 None."""
    ys = _drop_thin(_clusters([h[0] for h in hs], SNAP))
    xs = _drop_thin(_clusters([v[0] for v in vs], SNAP))
    nr, nc = len(ys) - 1, len(xs) - 1
    if nr < 1 or nc < 1 or (nr == 1 and nc == 1):
        return None
    # '선이 다 그려진 표'만 선으로 만든다. 양옆이 트인 표·열 경계를 일부 행에만 그은 표는 선이 없는 자리를
    # 병합으로 오판한다(시험셋 v2 진단: 금감원 통계표에서 7열이 5열로 합쳐짐) → 모델 결과를 그대로 둔다.
    W, Hh = xs[-1] - xs[0], ys[-1] - ys[0]
    for pos, lo, hi, segs in ((ys[0], xs[0], xs[-1], hs), (ys[-1], xs[0], xs[-1], hs)):
        if sum(max(0.0, min(b1, hi) - max(b0, lo)) for a, b0, b1 in segs if abs(a - pos) <= SNAP) < BORDER * W:
            return None
    for x in [xs[0], xs[-1]] + xs[1:-1]:
        need = BORDER if x in (xs[0], xs[-1]) else COL_LINE
        if sum(max(0.0, min(b1, ys[-1]) - max(b0, ys[0])) for a, b0, b1 in vs if abs(a - x) <= SNAP) < need * Hh:
            return None
    parent = {(r, c): (r, c) for r in range(nr) for c in range(nc)}

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for r in range(nr):
        for c in range(nc):
            if c + 1 < nc and not _covered(vs, xs[c + 1], ys[r], ys[r + 1], False):
                parent[find((r, c + 1))] = find((r, c))
            if r + 1 < nr and not _covered(hs, ys[r + 1], xs[c], xs[c + 1], True):
                parent[find((r + 1, c))] = find((r, c))
    groups: dict = {}
    for k in parent:
        groups.setdefault(find(k), []).append(k)
    cells = []
    for members in groups.values():
        r0, r1 = min(m[0] for m in members), max(m[0] for m in members) + 1
        c0, c1 = min(m[1] for m in members), max(m[1] for m in members) + 1
        if len(members) != (r1 - r0) * (c1 - c0):
            return None                                  # ㄱ자 모양 칸 → 선을 잘못 읽었거나 복잡한 표: 포기
        cells.append((r0, r1, c0, c1))
    return ys, xs, sorted(cells)


def _greedy_vkind(vs, x, top, bot) -> int:
    """x 위치 세로선이 top~bot 구간을 덮나 — 0 없음, 1 선 하나가 GREEDY_COVER 이상, 2 끝이 맞닿은 토막 셋 이상의 합으로 덮음."""
    h = bot - top
    if h < 0.1:
        return 0
    spans = []
    for a, b0, b1 in vs:
        if abs(a - x) <= GREEDY_TOL:
            lo, hi = max(b0, top), min(b1, bot)
            if hi - lo >= GREEDY_COVER * h:
                return 1
            if hi > lo:
                spans.append((lo, hi))
    if len(spans) < 2:
        return 0
    spans.sort()
    best, (lo, hi), pieces = 0.0, spans[0], 1
    for a, b in spans[1:]:
        if a > hi + 0.5:
            if pieces >= 3:
                best = max(best, hi - lo)
            lo, hi, pieces = a, b, 1
        else:
            hi, pieces = max(hi, b), pieces + 1
    if pieces >= 3:
        best = max(best, hi - lo)
    return 2 if best >= GREEDY_COVER * h else 0


def build_grid_greedy(hs, vs):
    """kordoc cell-extract.ts extractCells(= ODL createMatrix) 이식 — 왼쪽 위 칸부터 훑으며, 오른쪽 경계에 세로선이 없으면
    옆으로, 아래 경계에 가로선이 없으면 아래로 늘린다. 늘 직사각형 칸이 나오고 바깥 테두리를 요구하지 않는다.
    (원본: kordoc MIT, ODL createMatrix Apache-2.0 Copyright 2025-2026 Hancom Inc. — 변경: 우리 선 형식, 좌표 왼쪽 위 원점)"""
    ys = _drop_thin(_clusters([h[0] for h in hs], SNAP))
    xs = _drop_thin(_clusters([v[0] for v in vs], SNAP))
    nr, nc = len(ys) - 1, len(xs) - 1
    if nr < 1 or nc < 1 or (nr == 1 and nc == 1):
        return None
    vk = [[_greedy_vkind(vs, xs[c], ys[r], ys[r + 1]) for c in range(nc + 1)] for r in range(nr)]

    def hline(y, l, r):
        w = r - l
        return w >= 0.1 and any(abs(a - y) <= GREEDY_TOL and min(b1, r) - max(b0, l) >= GREEDY_COVER * w for a, b0, b1 in hs)
    hb = [[hline(ys[r], xs[c], xs[c + 1]) for c in range(nc)] for r in range(nr + 1)]
    occ = [[False] * nc for _ in range(nr)]
    cells = []
    for r in range(nr):
        for c in range(nc):
            if occ[r][c]:
                continue
            cs = rs = 1
            while c + cs < nc and not any(vk[r + dr][c + cs] for dr in range(rs)):
                cs += 1
            while r + rs < nr:
                if any(hb[r + rs][c + dc] for dc in range(cs)):
                    break
                # 토막으로만 덮인 오른쪽 경계는 그 토막이 끊긴 아래 행까지 칸을 늘리지 않는다 (위계 들여쓰기 선)
                if c + cs < nc and vk[r][c + cs] == 2 and not vk[r + rs][c + cs]:
                    break
                rs += 1
            for dr in range(rs):
                for dc in range(cs):
                    occ[r + dr][c + dc] = True
            cells.append((r, r + rs, c, c + cs))
    return ys, xs, sorted(cells)


def _open_side(hs, gl: float, gr: float) -> str | None:
    """가로선 OPEN_MIN개 이상이 맨 바깥 세로선(gl·gr)보다 SIDE_TOL pt 넘게 밖으로 나가면 그쪽이 트였다 ('왼쪽'/'오른쪽')."""
    left = sum(1 for _, x0, _ in hs if x0 < gl - SIDE_TOL)
    right = sum(1 for _, _, x1 in hs if x1 > gr + SIDE_TOL)
    sides = [n for n, k in (("왼쪽", left), ("오른쪽", right)) if k >= OPEN_MIN]
    return "·".join(sides) or None


def _drop_empty_edge_rows(ys, filled):
    """맨 위·맨 아래 행이 모두 비었고 EDGE_ROW pt보다 얇으면 버린다 → (남길 행 시작, 끝(미포함)).

    쪽에서 잘린 행의 빈 조각: 앞 쪽 행이 다음 쪽으로 넘어오면 다음 쪽 표 맨 위에 얇은 빈 행이 선으로 그려진다.
    Docling은 무시하는데 선 격자는 행으로 센다 (시험셋 v3 진단: 사옥임대관리지침 4쪽 맨 위 13pt 빈 행 → 6x3이 7x3).
    filled: 글자가 있는 행 번호 집합(병합 칸은 걸친 행 모두)."""
    lo, hi = 0, len(ys) - 1
    if hi - lo > 1 and lo not in filled and ys[lo + 1] - ys[lo] < EDGE_ROW:
        lo += 1
    if hi - lo > 1 and (hi - 1) not in filled and ys[hi] - ys[hi - 1] < EDGE_ROW:
        hi -= 1
    return lo, hi


def _drop_empty_edge_cols(nr: int, nc: int, cells) -> tuple[int, int]:
    """맨 왼쪽·오른쪽 열이 위에서 아래까지 빈 칸 하나면 버린다 → (남길 열 시작, 끝(미포함)).

    왜: 사진 옆에 표를 붙여 놓으면 사진 자리와 겹테두리 틈이 빈 열로 붙는다 (옛 시험셋 요양원 3쪽: 7x3 이 7x6, 12-16).
    행마다 나뉜 빈 열(채워 넣을 '비고' 칸)은 서식의 열이므로 그대로 둔다."""
    blank = {(c0, c1) for r0, r1, c0, c1, txt in cells if not txt and r0 == 0 and r1 == nr and nr > 1}
    lo, hi, go = 0, nc, True
    while go:
        go = False
        for c0, c1 in blank:
            if c0 == lo and c1 < hi:
                lo, go = c1, True
            elif c1 == hi and c0 > lo:
                hi, go = c0, True
    return lo, hi


def grid_table(hs, vs, words, greedy=False) -> TableData | None:
    g = build_grid_greedy(hs, vs) if greedy else build_grid(hs, vs)
    if g is None:
        return None
    ys, xs, cells = g
    filled_cells = []
    for r0, r1, c0, c1 in cells:
        l, t, r, b = xs[c0], ys[r0], xs[c1], ys[r1]
        inside = order_words([w for w in words if l <= (w[1] + w[3]) / 2 <= r and t <= (w[2] + w[4]) / 2 <= b])
        filled_cells.append((r0, r1, c0, c1, " ".join(w[0] for w in inside)))
    filled = {r for r0, r1, _, _, txt in filled_cells if txt for r in range(r0, r1)}
    lo, hi = _drop_empty_edge_rows(ys, filled)
    xlo, xhi = _drop_empty_edge_cols(len(ys) - 1, len(xs) - 1, filled_cells)
    out = []
    for r0, r1, c0, c1, text in filled_cells:
        r0, r1 = max(r0, lo), min(r1, hi)
        if r1 <= r0:
            continue                                     # 버린 빈 조각 행에만 있던 칸
        if c1 <= xlo or c0 >= xhi:
            continue                                     # 버린 바깥 빈 열
        l, t, r, b = xs[c0], ys[r0], xs[c1], ys[r1]
        out.append(TableCell(start_row_offset_idx=r0 - lo, end_row_offset_idx=r1 - lo, start_col_offset_idx=c0 - xlo, end_col_offset_idx=c1 - xlo,
                             row_span=r1 - r0, col_span=c1 - c0, text=text,
                             bbox=BoundingBox(l=l, t=t, r=r, b=b, coord_origin=CoordOrigin.TOPLEFT)))
    return TableData(num_rows=hi - lo, num_cols=xhi - xlo, table_cells=out)


def _kept_share(old: TableData, new: TableData, words, old_box, new_box) -> float:
    """원래 표 칸 글자(공백 뺌) 중 바꾼 뒤에도 나오는 비율 = 새 표 칸 글자 + 되살릴 낱말(예전 표 자리 안, 새 격자 밖)에 있는 것.

    왜: 낱말 위치가 선 격자 칸과 어긋나는 문서가 있다(시험셋 v3 사옥임대관리지침: 1·2쪽 표가 바뀐 뒤 칸 글자가 0 →
    보존율 0.80 → 0.60).
    원래 표 글자가 없으면(1.0) 막지 않는다."""
    before = Counter("".join("".join(c.text.split()) for c in old.table_cells))
    if not before:
        return 1.0

    def center_in(w, box):
        cx, cy = (w[1] + w[3]) / 2, (w[2] + w[4]) / 2
        return box[0] <= cx <= box[2] and box[1] <= cy <= box[3]

    after = Counter("".join("".join(c.text.split()) for c in new.table_cells))
    after += Counter("".join("".join(w[0].split()) for w in words if center_in(w, old_box) and not center_in(w, new_box)))
    return sum((before & after).values()) / sum(before.values())


# ------------------------------------------------------------------ 후보 (설계: 파서 구조 정리 2단계)
def line_candidates(page_no: int, pl: PageLines, ws: list, virtual: bool, splits: bool = False) -> list:
    """한 쪽의 선 묶음마다 후보 두 개 — 엄격 격자(line)와 늘려 만들기 격자(line_greedy). 문서를 고치지 않는다.

    virtual: 양옆이 트인 표에 가상 세로 테두리를 더한 선으로 묶는다 (kordoc closeOpenTableEdges 이식, open_edges) —
      안쪽 세로선이 가로 괘선 묶음과 실제로 교차할 때만 합성하므로, 선 없는 글 영역에는 생기지 않는다.
    splits: 한 칸에 뭉친 숫자를 나눈 격자를 낸다 (stacked_cells). 나눈 후보는 flags["split"] 에 전후 크기가 남는다.
    격자는 처음 쓸 때 만든다(get_data) — 예전처럼 고른 묶음만 계산한다.
    box: 선 묶음 상자(세로선 x 범위 × 가로선 y 범위), raw: 선 묶음(hs, vs)·묶음 번호."""
    virt: set = set()
    ends: list = []
    if virtual:
        ends = close_open_ends(pl.h, pl.v, ws)                # 위·아래가 트인 표 (쪽 넘김)
        hs = list(pl.h) + ends
        added = close_open_edges(hs, pl.v, ws)
        pl, virt = PageLines(pl.height, hs, list(pl.v) + added), set(added) | set(ends)
    out = []
    for gi, (hs, vs) in enumerate(_groups(pl)):
        box = (min(v[0] for v in vs), min(h[0] for h in hs), max(v[0] for v in vs), max(h[0] for h in hs))
        raw = {"group": gi, "hs": hs, "vs": vs}
        flags = {"virtual_edges": True} if any(x in virt for x in hs + vs) else {}
        if sum(h in ends for h in hs) == 2:
            flags["open_ends"] = True                            # 위·아래가 모두 트임 = 쪽을 넘어가는 표의 중간 쪽
        for source, greedy in (("line", False), ("line_greedy", True)):
            c = TableCandidate(source, page_no, box, None, flags={**flags, **({"greedy": True} if greedy else {})}, raw=raw)
            c.build = lambda c=c, greedy=greedy: _grid(c, ws, greedy, splits)
            out.append(c)
    return out


def _grid(c: TableCandidate, ws: list, greedy: bool, splits: bool) -> TableData | None:
    """후보 c 의 격자. splits 면 뭉친 칸을 나눈 것 — 뒤 단계는 모두 나눈 격자를 보고 판단한다."""
    data = grid_table(c.raw["hs"], c.raw["vs"], ws, greedy)
    new = split_lumps(data, ws) if splits and data is not None else None
    if new is None:
        return data
    c.flags["split"] = f"{data.num_rows}x{data.num_cols} → {new.num_rows}x{new.num_cols}"
    return new


class LineCandidates:
    """문서의 선 격자 후보. 쪽마다 한 번만 만들어 글자층 쪽 채우기·그림 자리·고르기·나란한 상자가 같은 후보를 본다
    (전에는 단계마다 다시 만들었다, 12-16). 후보의 칸은 함께 보므로, 문서에 넣을 때는 사본을 넣는다."""

    def __init__(self, lines: dict | None, words: dict | None, splits: bool = True):
        """splits: 뭉친 칸을 나눌까. 한컴 PDF 는 원본 칸 경계(칸 클립)를 알므로 나누지 않는다."""
        self.lines, self.words, self.splits, self._cache = lines or {}, words or {}, splits, {}

    def get(self, page_no: int) -> list:
        if page_no not in self._cache:
            pl, ws = self.lines.get(page_no), self.words.get(page_no)
            self._cache[page_no] = line_candidates(page_no, pl, ws, OPEN_EDGES, self.splits) if pl is not None and ws else []
        return self._cache[page_no]


def line_choice(doc: DoclingDocument, t: TableItem, pc: list, ws: list):
    """③ 고르기 — 모델 표 t 자리에 쓸 선 격자 후보와 그 칸 구조. 문서를 고치지 않는다.

    pc: 그 쪽 선 격자 후보 (LineCandidates.get). 엄격 격자를 먼저 쓰고, 그것이 포기하면 늘려 만들기를 쓴다.
    반환: (선택 | None, 거절 이유 | None). 짝 선 묶음이 없으면 (None, None) — 기록하지 않는 거절.
      선택 = {cand, data, greedy, gbox(선 묶음 상자), tbox(모델 표 상자), iou, virtual_edges}"""
    p = t.prov[0]
    bb = p.bbox.to_top_left_origin(doc.pages[p.page_no].size.height)
    tbox = (bb.l, bb.t, bb.r, bb.b)
    # Docling 표와 가장 많이 겹치는 선 묶음
    best, best_iou = None, 0.0
    for c in pc:
        if c.source != "line":
            continue
        o = iou(tbox, c.box)
        if o > best_iou:
            best, best_iou = c, o
    if best is None or best_iou < MATCH_IOU:
        return None, None
    greedy_c = next(c for c in pc if c.source == "line_greedy" and c.raw["group"] == best.raw["group"])
    used_virtual = best.flags.get("virtual_edges", False)
    if used_virtual and best_iou < VIRTUAL_IOU:
        return None, f"가상 테두리 격자가 표 자리와 덜 겹침({best_iou:.2f})"
    # 양옆이 트인 표: 맨 왼쪽·오른쪽 열에 세로선이 없으면 안쪽 세로선을 바깥 테두리로 잘못 보고 바깥 열을 버린다.
    # 이때 선 묶음은 Docling 표보다 가로로 좁다(시험셋 v2 진단: 금감원 통계표 0.77·0.83, 공연예술제 13x5 0.76 /
    # 잘 된 표는 약 1.0). 세로로만 다른 경우(Docling이 표 아래 글자까지 잡음, dev 붙임4)는 선 격자가 바로잡으므로 가로만 본다.
    hs, vs = best.raw["hs"], best.raw["vs"]
    gl, gr = min(v[0] for v in vs), max(v[0] for v in vs)
    if gr - gl < WIDTH_COVER * (tbox[2] - tbox[0]):
        return None, f"양옆이 트인 표(선 너비 {(gr - gl) / (tbox[2] - tbox[0]):.2f})"
    # 한쪽만 트인 표: 가로선이 맨 바깥 세로선 밖으로 튀어나가면 그쪽에 세로선 없는 열이 있다.
    # 너비 비율(위)로는 못 잡는다 — 시험셋 v3 진단: 기술금융 평가결과 5x12, 왼쪽 '대형/소형' 열만 트여 너비 0.95 → 첫 열을 버림.
    side = _open_side(hs, gl, gr)
    if side:
        return None, f"한쪽이 트인 표({side})"
    data = best.get_data()
    greedy = False
    if data is None and GREEDY and best_iou >= GREEDY_IOU:
        # 우리 격자가 포기한 표(바깥 테두리 덜 그려짐·ㄱ자 병합)는 kordoc 방식(왼쪽 위부터 늘리기)으로 다시 만든다
        data, greedy = greedy_c.get_data(), True
    if data is None:
        return None, "격자가 직사각형 칸으로 안 나뉨"
    gbox = best.box
    share = _kept_share(t.data, data, ws, tbox, gbox)
    if share < KEEP_CHARS:
        return None, f"글자 보존 안 됨({share:.2f})"
    return {"cand": greedy_c if greedy else best, "data": data, "greedy": greedy, "gbox": gbox, "tbox": tbox,
            "iou": best_iou, "virtual_edges": used_virtual}, None


def lumps_more(old: TableData, new: TableData) -> str | None:
    """선 격자(new)가 모델 표(old)보다 숫자를 한 칸에 더 뭉치면 그 이유, 아니면 None.

    왜: 안쪽 선이 없는 통계표에서 선 격자는 선 없는 행·열의 숫자를 한 칸에 넣는다. 뭉친 칸 나누기로도 안 풀리면 모델이 나눠 읽은 표가 낫다
      (12-16 확인: 장래인구추계 10쪽은 3행 14열의 숫자가 한 칸, 23쪽은 9행 → 4행).
    모델 표가 숫자를 실제로 더 많은 칸에 나눠 놓았을 때만이다 — 내용 없는 모델 표(1x1)는 뭉친 숫자도 0이다."""
    a, b = lumped_values(old), lumped_values(new)
    return f"숫자가 한 칸에 더 뭉침({a} → {b})" if b > a and value_cells(old) > value_cells(new) else None


def put_line_table(doc: DoclingDocument, t: TableItem, ch: dict, ws: list) -> dict:
    """④ 반영 — line_choice 가 고른 격자를 표 t 에 넣는다: 구조·자리 바꾸기 → 자리 안 중복 글 지우기 → 예전 자리 밖 낱말 되살리기.
    반환: 기록."""
    pg, before = t.prov[0].page_no, f"{t.data.num_rows}x{t.data.num_cols}"
    apply.set_table(doc, t, ch["data"].model_copy(deep=True), ch["gbox"])          # 후보는 함께 보므로 표에는 사본
    dropped = apply.drop_duplicates(doc, t, pg, ch["gbox"], DUP_INSIDE, DUP_CHARS)
    restored = apply.restore_outside_words(doc, t, pg, ch["tbox"], ch["gbox"], ws)
    return {"page": pg, "ref": t.self_ref, "before": before, "after": f"{t.data.num_rows}x{t.data.num_cols}", "iou": round(ch["iou"], 2),
            **({"virtual_edges": True} if ch["virtual_edges"] else {}), **({"greedy": True} if ch["greedy"] else {}),
            **({"split": ch["cand"].flags["split"]} if "split" in ch["cand"].flags else {}),
            **({"dropped": dropped} if dropped else {}), **({"restored": restored} if restored else {})}
