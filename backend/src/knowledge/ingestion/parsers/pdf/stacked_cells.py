# -*- coding: utf-8 -*-
"""선 없이 뭉친 칸 나누기 (2026-12-15). 선 격자 후보를 만드는 마지막 걸음이다 (line_tables._grid).

왜
  통계표는 가로선을 몇 행마다 하나씩만 긋거나(5년마다), 안쪽 세로선을 아예 긋지 않는 일이 많다. 선 격자는 선 사이를
  한 칸으로 보므로 여러 행·열의 숫자가 한 칸에 뭉친다 (31행 표가 7행으로). 글자 줄 위치로 다시 나눈다.

근거가 약하면 나누지 않는다
  - 칸 클립·모델 표에는 쓰지 않고, 한컴 PDF 에서는 끈다 (LineCandidates.splits) — 한 칸에 여러 줄을 쓴 진짜 칸일 수 있다.
  - 행: 숫자 칸 둘 이상이 여러 줄이고, 그 줄들의 높이가 서로 맞아야 한다. 어긋나면(줄바꿈한 이름표 등) 그 행은 그대로.
    괄호만 있는 줄(값 아래 표준오차·비율)이 섞여 있어도 그대로.
  - 열: 같은 열의 숫자 줄들이 같은 자리에서 비어 있어야 한다. 날짜('2025. 12. 1.')처럼 값이 아닌 낱말이 있으면 그대로.
  - 여러 열에 걸친 칸: 값만 둘 이상 들어 있고 값마다 다른 열 자리에 있을 때만 열마다 나눈다 (split_spans).
  - 나눈 뒤 글자가 하나라도 달라지면 원래 표를 쓴다.
"""
from __future__ import annotations

import re
from collections import Counter
from statistics import median

from docling_core.types.doc import BoundingBox, CoordOrigin, TableCell, TableData

from knowledge.ingestion.parsers.pdf.words import word_lines

# 숫자 값 하나: 12 · 1,234.5 · -0.3 · △1.2 · 85% · 2026* · '15 · 2024p) · 빈 값 표시(-, …). 가린 글자('****')는 값이 아니다
VALUE = re.compile(r"^(?:[-–−+△▲▽▼]?[‘’']?\d[\d,]*(?:\.\d+)?(?:%|[*†]|[pe]?\))?|[-–−…·])$")
PAREN = re.compile(r"^[(\[].*[)\]]$")
NUMERIC = 0.6          # 낱말의 이 비율 이상이 값이면 숫자 칸
ALIGN = 0.5            # 줄 높이의 이 배수 안이면 같은 행
MIN_PITCH = 0.9        # 행 간격이 줄 높이의 이 배수보다 좁으면 엇갈린 줄로 보고 나누지 않는다
MIN_STACKED = 2        # 여러 줄인 숫자 칸이 이만큼 있어야 행을 나눈다
COL_LINES = 3          # 숫자 줄이 이만큼 있어야 열을 나눈다
COL_FULL = 0.6         # 숫자 줄의 이 비율 이상이 나눈 열을 모두 채워야 한다
COL_GAP = 0.3          # 열 사이 빈 폭 (줄 높이 배수)


def _cy(w) -> float:
    return (w[2] + w[4]) / 2


def _cx(w) -> float:
    return (w[1] + w[3]) / 2


def _numeric(ws) -> bool:
    return any(ch.isdigit() for w in ws for ch in w[0]) and sum(bool(VALUE.match(w[0])) for w in ws) >= NUMERIC * len(ws)


def _cell_words(data: TableData, words: list) -> list[list]:
    """칸마다 그 자리 낱말 (가운데가 칸 안). 낱말 하나는 한 칸에만."""
    out, used = [], set()
    for c in data.table_cells:
        b, got = c.bbox, []
        if b is not None:
            for i, w in enumerate(words):
                if i not in used and b.l <= _cx(w) <= b.r and b.t <= _cy(w) <= b.b:
                    used.add(i)
                    got.append(w)
        out.append(got)
    return out


# ------------------------------------------------------------------ 행
def _row_slots(members: list[list]) -> list[float] | None:
    """한 격자 행의 칸들(낱말 목록) → 나눌 행들의 가운데 y. 나눌 근거가 없으면 None."""
    stacked = [word_lines(ws) for ws in members if _numeric(ws)]
    if sum(len(ls) >= 2 for ls in stacked) < MIN_STACKED:
        return None
    flat = [(median(_cy(w) for w in ln), ln) for ls in stacked for ln in ls]
    if any(all(PAREN.match(w[0]) for w in ln) for _, ln in flat):
        return None                                          # 값 아래 괄호 값 — 한 칸
    h = median(w[4] - w[2] for _, ln in flat for w in ln) or 1.0
    flat.sort(key=lambda x: x[0])
    groups: list[list[float]] = []
    for y, _ in flat:
        if groups and y - groups[-1][0] <= ALIGN * h:
            groups[-1].append(y)
        else:
            groups.append([y])
    slots = [median(g) for g in groups]
    if len(slots) < 2 or min(b - a for a, b in zip(slots, slots[1:])) < MIN_PITCH * h:
        return None
    if sum(len(g) >= 2 for g in groups) < len(groups) / 2:    # 절반 넘는 행이 숫자 하나뿐이면 줄이 서로 맞지 않는 것
        return None
    return slots


def _place_lines(ws: list, slots: list[float]) -> list[int] | None:
    """칸의 줄마다 들어갈 행 번호. None = 나누지 않고 모든 행에 걸친 칸으로 둔다."""
    ls = word_lines(ws)
    ys = [median(_cy(w) for w in ln) for ln in ls]
    if not _numeric(ws):
        if len(ls) < 2 or all(len("".join(w[0] for w in ln)) <= 1 for ln in ls):
            return None                                      # 가운데 한 줄 이름표 · 세로로 쓴 글자('현/재/연/령')
        if len(ls) < len(slots) / 2:
            return None                                      # 여러 행에 걸친 이름표가 몇 줄로 줄바꿈된 것
    elif len(ls) == 1 and len(slots) > 2 and abs(ys[0] - (slots[0] + slots[-1]) / 2) < ALIGN * (ws[0][4] - ws[0][2]) and VALUE.match(ls[0][0][0]) is None:
        return None
    return [min(range(len(slots)), key=lambda i: abs(slots[i] - y)) for y in ys]


# ------------------------------------------------------------------ 열
def _col_cuts(lines: list[list]) -> list[float] | None:
    """한 격자 열의 줄들 → 나눌 x. 나눌 근거가 없으면 None."""
    rows = [ln for ln in lines if ln and all(VALUE.match(w[0]) for w in ln)]
    if len(rows) < COL_LINES or max(len(r) for r in rows) < 2:
        return None
    h = median(w[4] - w[2] for r in rows for w in r) or 1.0
    spans: list[list[float]] = []                            # 숫자 줄들의 x 자리를 겹쳐 놓은 것
    for l, r in sorted((w[1], w[3]) for ln in rows for w in ln):
        if spans and l - spans[-1][1] < COL_GAP * h:
            spans[-1][1] = max(spans[-1][1], r)
        else:
            spans.append([l, r])
    if len(spans) < 2:
        return None
    if any(sum(a <= _cx(w) <= b for w in ln) > 1 for ln in rows for a, b in spans):
        return None                                          # 한 자리에 값이 둘 — 자리가 맞지 않는다
    if sum(len(ln) == len(spans) for ln in rows) < COL_FULL * len(rows):
        return None
    return [(a[1] + b[0]) / 2 for a, b in zip(spans, spans[1:])]


# ------------------------------------------------------------------ 표
def split_stacked(data: TableData, words: list) -> TableData | None:
    """선 격자 표(칸 bbox = 격자 칸, 왼쪽 위 원점)의 뭉친 행·열을 나눈 새 표. 나눌 것이 없거나 확실하지 않으면 None."""
    cells = data.table_cells
    if not words or any(c.bbox is None or c.bbox.coord_origin != CoordOrigin.TOPLEFT for c in cells if c.text.strip()):
        return None
    cw = _cell_words(data, words)
    if any(_norm(c.text) != _norm("".join(w[0] for ln in word_lines(ws) for w in ln)) for c, ws in zip(cells, cw)):
        return None                                          # 칸 글자가 낱말과 다르다 → 위치를 믿을 수 없다
    slots, cuts = {}, {}
    for r in range(data.num_rows):
        s = _row_slots([ws for c, ws in zip(cells, cw) if c.start_row_offset_idx == r and c.row_span == 1])
        if s:
            slots[r] = s
    for k in range(data.num_cols):
        x = _col_cuts([ln for c, ws in zip(cells, cw) if c.start_col_offset_idx == k and c.col_span == 1 for ln in word_lines(ws)])
        if x:
            cuts[k] = x
    if not slots and not cuts:
        return None
    row0, col0 = [0], [0]                                    # 옛 행·열 번호 → 새 번호
    for r in range(data.num_rows):
        row0.append(row0[-1] + len(slots.get(r, [0])))
    for k in range(data.num_cols):
        col0.append(col0[-1] + len(cuts.get(k, [])) + 1)

    out = []
    for c, ws in zip(cells, cw):
        r0, r1, c0, c1 = c.start_row_offset_idx, c.end_row_offset_idx, c.start_col_offset_idx, c.end_col_offset_idx
        ss = slots.get(r0) if c.row_span == 1 else None
        xs = cuts.get(c0) if c.col_span == 1 else None
        lns = word_lines(ws)
        rows = _place_lines(ws, ss) if ss and ws else None
        if xs and any(w[1] < x < w[3] for w in ws for x in xs):
            xs = None                                        # 새 경계를 가로지르는 글자 = 여러 열에 걸친 머리 칸
        if xs and ws and not any(VALUE.match(w[0]) for w in ws):
            if len({sum(_cx(w) > x for x in xs) for w in ws}) == 1:
                xs = None                                    # 한쪽에만 든 이름표 = 걸친 머리 칸
        split_r, split_c = bool(ss) and (rows is not None or not ws), bool(xs)
        if not split_r and not split_c:
            out.append(c.model_copy(update=_at(row0[r0], row0[r1], col0[c0], col0[c1])))
            continue
        put: dict = {}
        for i, ln in enumerate(lns):
            for w in ln:
                put.setdefault((rows[i] if split_r else 0, sum(_cx(w) > x for x in xs) if split_c else 0), []).append(w)
        b = c.bbox
        ye = [b.t] + [(p + q) / 2 for p, q in zip(ss, ss[1:])] + [b.b] if split_r else [b.t, b.b]
        xe = [b.l] + xs + [b.r] if split_c else [b.l, b.r]
        for i in range(len(ye) - 1):
            for j in range(len(xe) - 1):
                text = " ".join(w[0] for ln in word_lines(put.get((i, j), [])) for w in ln)
                out.append(c.model_copy(update={
                    **_at(row0[r0] + i if split_r else row0[r0], row0[r0] + i + 1 if split_r else row0[r1],
                          col0[c0] + j if split_c else col0[c0], col0[c0] + j + 1 if split_c else col0[c1]),
                    "text": text, "bbox": BoundingBox(l=xe[j], t=ye[i], r=xe[j + 1], b=ye[i + 1], coord_origin=CoordOrigin.TOPLEFT)}))
    if _chars(cells) != _chars(out):
        return None
    return TableData(num_rows=row0[-1], num_cols=col0[-1], table_cells=out)


def split_spans(data: TableData, words: list) -> TableData | None:
    """여러 열에 걸친 칸에 값이 열마다 하나씩 들어 있으면 열로 나눈다. 나눌 것이 없으면 None.

    왜: 아래 행에만 세로선이 있는 통계표는 선 격자가 세로선 없는 행의 열들을 병합 칸 하나로 읽는다 —
      '1,234 567 89' 가 한 칸에 들어간다 (12-15 진단, v7 장래인구추계 3,998칸).
    근거: 낱말이 모두 값(VALUE)이고 둘 이상이며, 표의 다른 칸에서 얻은 열 왼쪽 경계로 볼 때 값마다 서로 다른 열에 있다.
      첫 열에 이름이 함께 든 칸('코로나19 0.4 0.4 …')은 나머지 열이 모두 값 하나씩으로 찰 때만 나눈다 (12-16, 생명표 14쪽).
      그 밖에 글자가 섞인 칸('합계 12', '2026년 10월')은 진짜 병합 칸일 수 있어 건드리지 않는다."""
    cells = data.table_cells
    if not words or any(c.bbox is None or c.bbox.coord_origin != CoordOrigin.TOPLEFT for c in cells if c.text.strip()):
        return None
    left: dict[int, float] = {}
    for c in cells:
        if c.bbox is not None:
            left.setdefault(c.start_col_offset_idx, c.bbox.l)
    out, changed = [], False
    for c, ws in zip(cells, _cell_words(data, words)):
        a, b = c.start_col_offset_idx, c.end_col_offset_idx
        edges = [left.get(k) for k in range(a, b)]
        ws = [w for ln in word_lines(ws) for w in ln]
        if (b - a < 2 or len(ws) < 2 or None in edges or not any(ch.isdigit() for w in ws for ch in w[0]) or _norm(c.text) != _norm("".join(w[0] for w in ws))):
            out.append(c)
            continue
        col = [sum(_cx(w) > e for e in edges[1:]) for w in ws]
        vals = [q for w, q in zip(ws, col) if VALUE.match(w[0])]
        named = len(vals) < len(ws)                          # 이름(글자)이 든 칸: 이름은 첫 열, 나머지 열은 모두 값 하나씩
        if (named and (b - a < 3 or sorted(q for q in col if q) != list(range(1, b - a)) or any(q for w, q in zip(ws, col) if not VALUE.match(w[0])))
                or not named and len(set(col)) < len(col)):  # 한 열에 값이 둘 — 자리가 맞지 않는다
            out.append(c)
            continue
        changed = True
        edges.append(c.bbox.r)
        for k in range(b - a):
            out.append(c.model_copy(update={
                **_at(c.start_row_offset_idx, c.end_row_offset_idx, a + k, a + k + 1),
                "text": " ".join(w[0] for w, q in zip(ws, col) if q == k),
                "bbox": BoundingBox(l=edges[k], t=c.bbox.t, r=edges[k + 1], b=c.bbox.b, coord_origin=CoordOrigin.TOPLEFT)}))
    if not changed or _chars(cells) != _chars(out):
        return None
    return TableData(num_rows=data.num_rows, num_cols=data.num_cols, table_cells=out)


def _at(r0, r1, c0, c1) -> dict:
    return {"start_row_offset_idx": r0, "end_row_offset_idx": r1, "start_col_offset_idx": c0, "end_col_offset_idx": c1,
            "row_span": r1 - r0, "col_span": c1 - c0}


def _norm(s: str) -> str:
    return "".join(s.split())


def _chars(cells: list[TableCell]) -> Counter:
    return Counter("".join(_norm(c.text) for c in cells))


def split_lumps(data: TableData, words: list) -> TableData | None:
    """행·열 나누기(split_stacked) → 여러 열 칸 나누기(split_spans). 나눌 것이 없으면 None."""
    rows = split_stacked(data, words)
    return split_spans(rows or data, words) or rows


def lumped_values(data: TableData) -> int:
    """여러 칸의 숫자가 한 칸에 뭉친 정도: 값만 든 칸과 여러 열에 걸친 칸에서, 하나를 넘는 값의 수."""
    n = 0
    for c in data.table_cells:
        ts = c.text.split()
        vals = sum(bool(VALUE.match(t)) for t in ts)
        if vals >= 2 and (vals == len(ts) or c.col_span > 1):
            n += vals - 1
    return n


def value_cells(data: TableData) -> int:
    """값만 든 칸의 수."""
    return sum(bool(c.text.split()) and all(VALUE.match(t) for t in c.text.split()) for c in data.table_cells)
