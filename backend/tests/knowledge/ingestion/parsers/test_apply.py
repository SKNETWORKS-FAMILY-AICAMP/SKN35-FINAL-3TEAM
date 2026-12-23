# -*- coding: utf-8 -*-
"""반영 층 (파서 구조 정리 3단계) — 표 넣기는 첫 글 항목 앞·같은 원점, 바꾸기는 자리도 고침, 흡수된 글은 지움."""
from collections import Counter

from docling_core.types.doc import (BoundingBox, CoordOrigin, DocItemLabel, DoclingDocument, ProvenanceItem, Size,
                                    TableCell, TableData)

from knowledge.ingestion.parsers.pdf import apply


def _data(text="가"):
    return TableData(num_rows=1, num_cols=1, table_cells=[TableCell(start_row_offset_idx=0, end_row_offset_idx=1,
                     start_col_offset_idx=0, end_col_offset_idx=1, row_span=1, col_span=1, text=text)])


def _doc():
    d = DoclingDocument(name="t")
    d.add_page(page_no=1, size=Size(width=600, height=800))
    for i, t in enumerate(["앞 문단", "가 나", "다 라"]):
        d.add_text(label=DocItemLabel.TEXT, text=t, prov=ProvenanceItem(page_no=1, charspan=(0, 0),
                   bbox=BoundingBox(l=100, t=700 - 30 * i, r=400, b=680 - 30 * i, coord_origin=CoordOrigin.BOTTOMLEFT)))
    return d


def test_insert_table_before_first_item_with_same_origin():
    d = _doc()
    t = apply.insert_table(d, 1, (100, 120, 400, 200), _data(), d.texts[1])
    assert d.body.children.index(t.get_ref()) == 1                          # '앞 문단' 다음, '가 나' 앞
    b = t.prov[0].bbox
    assert b.coord_origin == CoordOrigin.BOTTOMLEFT and round(b.t) == 680  # 800 − 120


def test_set_table_moves_box_in_original_origin():
    d = _doc()
    t = apply.insert_table(d, 1, (100, 120, 400, 200), _data(), d.texts[1])
    apply.set_table(d, t, _data("새"), (90, 110, 410, 210))
    assert t.data.table_cells[0].text == "새" and round(t.prov[0].bbox.b) == 590 and t.prov[0].bbox.coord_origin == CoordOrigin.BOTTOMLEFT


def test_drop_absorbed_only_items_in_table():
    d = _doc()
    gone = apply.drop_absorbed(d, list(d.texts), Counter("가나다라"), 0.8)
    assert [g.text for g in gone] == ["가 나", "다 라"] and [t.text for t in d.texts] == ["앞 문단"]


def test_remove_items_accepts_the_same_item_twice():
    """두 표가 같은 글 항목을 흡수하면 목록에 두 번 들어온다 — 예외로 문서 전체가 실패하면 안 된다 (12-16)."""
    d = _doc()
    it = d.texts[1]
    apply.remove_items(d, [it, it, d.texts[2]])
    assert [t.text for t in d.texts] == ["앞 문단"]


def test_add_pages_gives_table_the_boxes_of_absorbed_pieces():
    """여러 쪽 표가 뒤 쪽 조각을 흡수하면 그 쪽 위치를 물려받는다 — 쪽마다 하나, 이미 있는 쪽은 그대로."""
    d = _doc()
    d.add_page(page_no=2, size=Size(width=600, height=800))
    for t_, b_ in ((700, 600), (590, 500)):
        d.add_text(label=DocItemLabel.TEXT, text="뒤 쪽", prov=ProvenanceItem(page_no=2, charspan=(0, 0),
                   bbox=BoundingBox(l=100, t=t_, r=400, b=b_, coord_origin=CoordOrigin.BOTTOMLEFT)))
    t = apply.insert_table(d, 1, (100, 120, 400, 200), _data(), d.texts[1])
    apply.add_pages(t, d.texts[1:])
    assert [p.page_no for p in t.prov] == [1, 2] and (t.prov[1].bbox.t, t.prov[1].bbox.b) == (700, 500)
