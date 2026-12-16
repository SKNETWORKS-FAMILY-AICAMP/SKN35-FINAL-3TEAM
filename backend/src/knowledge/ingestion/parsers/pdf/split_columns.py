# -*- coding: utf-8 -*-
"""모델이 둘로 쪼갠 열 잇기 (예전 table_spans 에서 이 부분만 남겼다, 12-16).

왜
  표 모델은 띄어 쓴 머리글 '개 정 안'·'지 원 기 관'을 글자마다 다른 열로 읽는다. 열 수가 쪽마다 달라지면 쪽을 넘는 표도
  이어지지 않는다 (옛 시험셋 r4182 규제영향분석서: 7~11쪽 신구조문표 하나가 셋으로 끊김).
근거: 이웃한 두 열의 글자가 같은 세로선에서 시작하고, 두 열 글자 사이에 세로선이 없다.
쓰지 않는 곳
  - 글자층이 없는 쪽(스캔): 그림에서 찾은 선은 빠진 것이 많아 진짜 두 열을 붙인다 (f88289 5쪽 '목표액'·'결성액').
  - 선 격자로 만든 표: 뭉친 칸 나누기가 나눈 열을 도로 붙인다 (생명표 9쪽).
"""
from __future__ import annotations

from statistics import median_high

from docling_core.types.doc import BoundingBox, DoclingDocument, TableCell, TableData, TableItem

from knowledge.ingestion.parsers.pdf import apply
from knowledge.ingestion.parsers.pdf.pdf_lines import PageLines
from knowledge.ingestion.parsers.pdf.table_merge import _col_starts

X_TOL = 2.0          # 두 열이 같은 세로선에서 시작한다고 보는 x 차이 (pt)


def join_split_columns(doc: DoclingDocument, lines: dict[int, PageLines], words: dict[int, list], skip=()) -> list[dict]:
    """글자층 쪽의 모델 표에서 쪼개진 열을 잇는다. 문서를 고친다. 반환: 기록. skip: 건드리지 않을 표의 id (선 격자 표)."""
    log = []
    for t, _ in doc.iterate_items():
        if not isinstance(t, TableItem) or len(t.prov) != 1 or id(t) in skip:
            continue
        pg = t.prov[0].page_no
        if not words.get(pg) or lines.get(pg) is None:
            continue
        new = _joined(doc, t, lines[pg])
        if new is not None:
            log.append({"page": pg, "ref": t.self_ref, "cols": [t.data.num_cols, new.num_cols]})
            apply.set_table(doc, t, new)
    return log


def _joined(doc: DoclingDocument, t: TableItem, pl: PageLines) -> TableData | None:
    """쪼개진 열을 이은 표. 이을 것이 없거나 확실하지 않으면 None."""
    cs = _col_starts(doc, t, t.prov[0], pl)
    if cs is None or any(x is None for x in cs[0]):
        return None
    starts, xs, _ = cs
    centers = _col_centers(doc, t)
    cmap = [0]                                               # 옛 열 번호 → 새 열 번호
    for c, (a, b) in enumerate(zip(starts, starts[1:])):
        ca, cb = centers.get(c), centers.get(c + 1)
        line_between = ca is not None and cb is not None and any(min(ca, cb) < x < max(ca, cb) for x in xs)
        cmap.append(cmap[-1] + (abs(b - a) > X_TOL or line_between))
    if cmap[-1] + 1 == t.data.num_cols:
        return None
    placed: dict[tuple, list[TableCell]] = {}
    for c in t.data.table_cells:
        key = (c.start_row_offset_idx, c.end_row_offset_idx, cmap[c.start_col_offset_idx], cmap[c.end_col_offset_idx - 1] + 1)
        placed.setdefault(key, []).append(c)
    keys = list(placed)
    if any(p[0] < q[1] and q[0] < p[1] and p[2] < q[3] and q[2] < p[3] for i, p in enumerate(keys) for q in keys[i + 1:]):
        return None                                          # 서로 다른 자리끼리 겹친다
    return TableData(num_rows=t.data.num_rows, num_cols=cmap[-1] + 1, table_cells=[_join(cells, k) for k, cells in placed.items()])


def _col_centers(doc: DoclingDocument, t: TableItem) -> dict[int, float]:
    """열마다 한 열짜리 칸 글자 가운데 x 의 중앙값."""
    xs: dict[int, list[float]] = {}
    for c in t.data.table_cells:
        if c.col_span == 1 and c.text.strip() and c.bbox is not None:
            xs.setdefault(c.start_col_offset_idx, []).append((c.bbox.l + c.bbox.r) / 2)
    return {k: median_high(v) for k, v in xs.items()}


def _join(cells: list[TableCell], at: tuple) -> TableCell:
    """같은 자리에 온 칸들을 한 칸으로. 글자는 왼쪽 열부터 잇는다."""
    cells = sorted(cells, key=lambda c: c.start_col_offset_idx)
    boxes = [c.bbox for c in cells if c.bbox is not None]
    base = next((c for c in cells if c.text.strip()), cells[0])
    r0, r1, c0, c1 = at
    return base.model_copy(update={
        "start_row_offset_idx": r0, "end_row_offset_idx": r1, "row_span": r1 - r0,
        "start_col_offset_idx": c0, "end_col_offset_idx": c1, "col_span": c1 - c0,
        "text": " ".join(c.text.strip() for c in cells if c.text.strip()),
        "bbox": BoundingBox.enclosing_bbox(boxes) if boxes else None})
