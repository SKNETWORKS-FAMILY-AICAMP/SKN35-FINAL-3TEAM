# -*- coding: utf-8 -*-
"""선 없이 뭉친 칸 나누기 + 그림으로 읽힌 숫자 표 되살리기 (2026-12-15).

왜
  통계표는 가로선을 몇 행마다 하나씩만 긋거나(5년마다), 안쪽 세로선을 아예 긋지 않는 일이 많다. 선 격자는 선 사이를
  한 칸으로 보므로 여러 행·열의 숫자가 한 칸에 뭉친다 (31행 표가 7행으로). 글자 줄 위치로 다시 나눈다.
  또 배치 모델이 큰 숫자 표를 그림으로 보면 표 전체가 본문 글자로 나온다. 그 자리에 선 격자 숫자 표가 있으면 표로 바꾼다.

근거가 약하면 나누지 않는다
  - 원본 칸 경계를 아는 표(칸 클립)·한컴 PDF·모델 표는 부르는 쪽(pipeline)이 빼고 부른다 — 한 칸에 여러 줄을 쓴 진짜 칸일 수 있다.
  - 행: 숫자 칸 둘 이상이 여러 줄이고, 그 줄들의 높이가 서로 맞아야 한다. 어긋나면(줄바꿈한 이름표 등) 그 행은 그대로.
    괄호만 있는 줄(값 아래 표준오차·비율)이 섞여 있어도 그대로.
  - 열: 같은 열의 숫자 줄들이 같은 자리에서 비어 있어야 한다. 날짜('2025. 12. 1.')처럼 값이 아닌 낱말이 있으면 그대로.
  - 나눈 뒤 글자가 하나라도 달라지면 원래 표를 쓴다.
"""
from __future__ import annotations

import re
from collections import Counter
from statistics import median

from docling_core.types.doc import BoundingBox, CoordOrigin, DoclingDocument, PictureItem, TableCell, TableData, TableItem, TextItem

from knowledge.ingestion.parsers.pdf import apply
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
# 그림 → 표
PIC_OVERLAP = 0.6      # 그림 자리와 선 격자 표 자리가 서로 이만큼 겹쳐야 한다
PIC_ROWS, PIC_COLS = 5, 3
PIC_VALUES = 0.7       # 글자 있는 칸 중 숫자 칸 비율
PIC_FILLED = 0.3       # 전체 칸 중 글자 있는 칸 비율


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


def _at(r0, r1, c0, c1) -> dict:
    return {"start_row_offset_idx": r0, "end_row_offset_idx": r1, "start_col_offset_idx": c0, "end_col_offset_idx": c1,
            "row_span": r1 - r0, "col_span": c1 - c0}


def _norm(s: str) -> str:
    return "".join(s.split())


def _chars(cells: list[TableCell]) -> Counter:
    return Counter("".join(_norm(c.text) for c in cells))


def split_stacked_tables(doc: DoclingDocument, words: dict, sources: dict) -> list[dict]:
    """선 격자에서 온 표만 나눈다 (sources: id(표) → {source}). 문서를 고친다. 반환: 기록."""
    log = []
    for t, _ in list(doc.iterate_items()):
        if not isinstance(t, TableItem) or len(t.prov) != 1 or not sources.get(id(t), {}).get("source", "").startswith("선 격자"):
            continue
        new = split_stacked(t.data, words.get(t.prov[0].page_no) or [])
        if new is not None:
            log.append({"page": t.prov[0].page_no, "ref": t.self_ref, "before": f"{t.data.num_rows}x{t.data.num_cols}",
                        "after": f"{new.num_rows}x{new.num_cols}"})
            apply.set_table(doc, t, new)
    return log


# ------------------------------------------------------------------ 그림으로 읽힌 표
def _number_table(data: TableData, words: list) -> bool:
    """(뭉친 칸을 나눠 보았을 때) 숫자 표인가 — 그래프·흐름도·글상자를 표로 만들지 않으려고."""
    d = split_stacked(data, words) or data
    filled = [c for c in d.table_cells if c.text.strip()]
    if d.num_rows < PIC_ROWS or d.num_cols < PIC_COLS or len(filled) < PIC_FILLED * d.num_rows * d.num_cols:
        return False
    return sum(all(VALUE.match(x) for x in c.text.split()) for c in filled) >= PIC_VALUES * len(filled)


def pictures_to_tables(doc: DoclingDocument, lines: dict, words: dict) -> tuple[list[dict], list[TableItem]]:
    """본문 그림 중 같은 자리에 선 격자 숫자 표가 있는 것을 표로 바꾼다 → (기록, 새 표). 그림 글자 꺼내기보다 먼저 부른다.
    그림에 딸린 글자 중 표 밖 글자(제목·단위)는 본문 글자로 남긴다."""
    from knowledge.ingestion.parsers.pdf.light_read import line_tables_on_page

    log, made, cache = [], [], {}
    pics = [p for p, _ in doc.iterate_items() if isinstance(p, PictureItem) and len(p.prov) == 1]
    for pic in pics:
        pg = pic.prov[0].page_no
        if lines.get(pg) is None or not words.get(pg):
            continue
        H = doc.pages[pg].size.height
        b = pic.prov[0].bbox.to_top_left_origin(H)
        pbox = (b.l, b.t, b.r, b.b)
        if pg not in cache:
            cache[pg] = line_tables_on_page(pg, lines[pg], words[pg])
        hit = next((x for x in cache[pg] if apply.inside(x[0], pbox) >= PIC_OVERLAP and apply.inside(pbox, x[0]) >= PIC_OVERLAP), None)
        if hit is None or not _number_table(hit[1], words[pg]):
            continue
        box, data = hit
        taken = [t for t, _ in doc.iterate_items() if isinstance(t, TableItem) and any(p.page_no == pg for p in t.prov)]
        if any(apply.inside(_tl(p.bbox, H), box) > 0.1 for t in taken for p in t.prov if p.page_no == pg):
            continue                                         # 이미 표가 있는 자리
        table = apply.insert_table(doc, pg, box, data.model_copy(deep=True), pic)
        kids = [k.resolve(doc) for k in pic.children]
        for k in kids:
            if isinstance(k, TextItem) and k.prov and k.text.strip() and apply.inside(_tl(k.prov[0].bbox, H), box) < 0.5:
                below = _tl(k.prov[0].bbox, H)[1] >= box[3]
                doc.insert_text(sibling=table, label=k.label, text=k.text, orig=k.orig, prov=k.prov[0], after=below)
        apply.remove_items(doc, kids + [pic])
        apply.drop_duplicates(doc, table, pg, box)
        cache[pg].remove(hit)
        made.append(table)
        log.append({"page": pg, "size": f"{data.num_rows}x{data.num_cols}"})
    return log, made


def _tl(bbox, H) -> tuple:
    b = bbox.to_top_left_origin(H)
    return (b.l, b.t, b.r, b.b)
