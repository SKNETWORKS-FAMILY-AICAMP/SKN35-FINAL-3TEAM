# -*- coding: utf-8 -*-
"""모델이 쪼갠 열 잇기 (split_columns) + 선 읽기 (스캔 그림의 선, 점선)."""
from docling_core.types.doc import BoundingBox, CoordOrigin, DoclingDocument, ProvenanceItem, Size, TableCell, TableData, TableItem

from knowledge.ingestion.parsers.pdf.pdf_lines import PageLines
from knowledge.ingestion.parsers.pdf.split_columns import join_split_columns

W, H = 600, 800
# 열 경계(세로선 x)와 행 경계(가로선 y). 칸 (r, c)는 X[c]~X[c+1], Y[r]~Y[r+1]
X = [100, 160, 360, 460]
Y = [100, 130, 160, 190, 220]


def _lines(nr, nc=3, skip_h=(), skip_v=()):
    """완전한 격자 선. skip_h: 빼는 (경계 행 r, 열 c) — r행과 r+1행 사이 c열 가로선.
    skip_v: 빼는 (행 r, 경계 c) — r행에서 c열과 c+1열 사이 세로선."""
    pl = PageLines(height=H)
    for r in range(nr + 1):
        for c in range(nc):
            if (r - 1, c) not in skip_h:
                pl.h.append((Y[r], X[c], X[c + 1]))
    for c in range(nc + 1):
        for r in range(nr):
            if (r, c - 1) not in skip_v:
                pl.v.append((X[c], Y[r], Y[r + 1]))
    return {1: pl}


def _table(d):
    return next(t for t, _ in d.iterate_items() if isinstance(t, TableItem))


def _cx(r, c, txt, x0, x1, y0=None, h=12, rs=1, cs=1):
    """글자 위치를 직접 주는 칸."""
    y0 = Y[r] + 8 if y0 is None else y0
    return TableCell(start_row_offset_idx=r, end_row_offset_idx=r + rs, start_col_offset_idx=c,
                     end_col_offset_idx=c + cs, row_span=rs, col_span=cs, text=txt,
                     bbox=BoundingBox(l=x0, t=y0, r=x1, b=y0 + h, coord_origin=CoordOrigin.TOPLEFT))


def _doc_box(cells, nr, nc, l=X[0], r=X[3], b=None):
    d = DoclingDocument(name="t")
    d.add_page(page_no=1, size=Size(width=W, height=H))
    d.add_table(data=TableData(num_rows=nr, num_cols=nc, table_cells=cells),
                prov=ProvenanceItem(page_no=1, charspan=(0, 0),
                                    bbox=BoundingBox(l=l, t=Y[0], r=r, b=b or Y[nr], coord_origin=CoordOrigin.TOPLEFT)))
    return d


WORDS = {1: [("글자층", 106, 108, 130, 120)]}             # 글자층이 있는 쪽


def _split_doc():
    """한 열('지 원')을 모델이 두 열로 쪼갠 표: 두 열이 같은 세로선에서 시작한다 (붙임2)."""
    return _doc_box([_cx(0, 0, "연번", 106, 130), _cx(0, 1, "기관", 166, 200), _cx(0, 2, "지", 380, 390), _cx(0, 3, "원", 410, 420),
                     _cx(1, 0, "1", 106, 112), _cx(1, 1, "본청", 166, 190), _cx(1, 2, "재무과", 366, 400)], 2, 4)


def test_split_columns_joined_when_same_line():
    d = _split_doc()
    log = join_split_columns(d, _lines(2), WORDS)
    assert [c.text for c in _table(d).data.grid[0]] == ["연번", "기관", "지 원"] and log[0]["cols"] == [4, 3]


def test_columns_not_joined_when_line_between_text():
    """칸 상자가 선보다 왼쪽에서 시작해 같은 선에 맞춰져도, 두 열 글자 사이에 선이 있으면 다른 열 (신구조문)."""
    d = _doc_box([_cx(0, 0, "준칙 조항", 106, 150), _cx(0, 1, "검토의견 수정사항", 150, 350), _cx(0, 2, "사유", 366, 400),
                  _cx(1, 0, "가", 106, 120), _cx(1, 1, "나", 150, 340), _cx(1, 2, "다", 366, 380)], 2, 3)
    assert join_split_columns(d, _lines(2), WORDS) == [] and _table(d).data.num_cols == 3


def test_scan_pages_and_line_grid_tables_are_left_alone():
    """스캔 쪽은 찾은 선이 빠져 있어 진짜 두 열을 붙이고, 선 격자 표는 나눈 열을 도로 붙인다 (12-16)."""
    d = _split_doc()
    assert join_split_columns(d, _lines(2), {1: []}) == []
    assert join_split_columns(d, _lines(2), WORDS, skip={id(_table(d))}) == []
    assert _table(d).data.num_cols == 4


def test_image_lines_found_and_text_strokes_ignored():
    """스캔 그림에서 긴 직선만 표 선으로 찾는다. 짧은 글자 획은 버린다."""
    import numpy as np

    from knowledge.ingestion.parsers.pdf.image_lines import _lines_from_image

    img = np.full((400, 400), 255, dtype=np.uint8)
    for x in (50, 150, 350):                     # 세로선 3개 (y 40~300)
        img[40:300, x:x + 2] = 0
    for y in (40, 170, 300):                     # 가로선 3개 (x 50~352)
        img[y:y + 2, 50:352] = 0
    img[100:102, 200:206] = 0                    # 짧은 획 (글자)
    img[95:105, 260:262] = 0
    pl = _lines_from_image(img, scale=1.0, height_pt=400)
    assert [round(x) for x in pl.verticals_in(50, 40, 352, 302)] == [51, 151, 351]
    ys = sorted({round(y) for y, x0, x1 in pl.h if x1 - x0 > 200})
    assert ys == [41, 171, 301]
    assert all(x1 - x0 >= 12 for _, x0, x1 in pl.h) and all(y1 - y0 >= 12 for _, y0, y1 in pl.v)


def test_dashed_line_pieces_chained():
    """점선 조각(짧은 대시) 여럿은 선 하나로, 떨어진 점 하나는 선이 아니다."""
    from knowledge.ingestion.parsers.pdf.pdf_lines import _chain_dashes

    dashes = [(100 + i * 4, 200, 102 + i * 4, 200.5) for i in range(20)]        # 2pt 대시, 2pt 틈 → 80pt 점선
    dashes.append((400, 300, 401, 301))                                         # 외딴 점
    lines = _chain_dashes(dashes, horizontal=True)
    assert len(lines) == 1
    y, x0, x1 = lines[0]
    assert round(y) == 200 and x0 == 100 and x1 == 178
