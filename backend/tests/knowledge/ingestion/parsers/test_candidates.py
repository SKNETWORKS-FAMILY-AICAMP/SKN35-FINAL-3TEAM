# -*- coding: utf-8 -*-
"""후보 층 (파서 구조 정리 2단계) — 후보 생성기는 문서를 고치지 않고, 격자는 처음 쓸 때 만든다."""
from docling_core.types.doc import (BoundingBox, CoordOrigin, DoclingDocument, ProvenanceItem, Size, TableCell,
                                    TableData)

from knowledge.ingestion.parsers.pdf.candidates import TableCandidate
from knowledge.ingestion.parsers.pdf.line_tables import LineCandidates, line_candidates
from knowledge.ingestion.parsers.pdf.pdf_lines import PageLines
from knowledge.ingestion.parsers.pdf.table_spans import model_candidates

HS = [(100, 100, 400), (130, 100, 400), (160, 100, 400)]
VS = [(100, 100, 160), (250, 100, 160), (400, 100, 160)]
WS = [("가", 110, 105, 130, 125), ("나", 260, 105, 280, 125), ("다", 110, 135, 130, 155), ("라", 260, 135, 280, 155)]


def test_line_candidates_pair_per_group_and_lazy():
    cs = line_candidates(1, PageLines(height=800, h=HS, v=VS), WS, virtual=False)
    assert [c.source for c in cs] == ["line", "line_greedy"]
    assert cs[0].data is None and cs[0].box == (100, 100, 400, 160)          # 아직 안 만듦
    d = cs[0].get_data()
    assert d.num_rows == 2 and d.num_cols == 2 and cs[0].get_data() is d       # 한 번만 만든다
    assert cs[0].rank == 2 and cs[1].rank == 3


def test_line_candidate_cache_shared():
    lc = LineCandidates({1: PageLines(height=800, h=HS, v=VS)}, {1: WS})
    assert lc.get(1, False) is lc.get(1, False) and lc.get(2, False) == []


def test_model_candidates_do_not_touch_document():
    d = DoclingDocument(name="t")
    d.add_page(page_no=1, size=Size(width=600, height=800))
    cells = [TableCell(start_row_offset_idx=r, end_row_offset_idx=r + 1, start_col_offset_idx=0, end_col_offset_idx=1,
                       row_span=1, col_span=1, text=t) for r, t in enumerate(["가", ""])]
    d.add_table(data=TableData(num_rows=2, num_cols=1, table_cells=cells),
                prov=ProvenanceItem(page_no=1, charspan=(0, 0), bbox=BoundingBox(l=100, t=100, r=400, b=160, coord_origin=CoordOrigin.TOPLEFT)))
    before = d.tables[0].data.model_dump()
    for c in model_candidates(d, {1: PageLines(height=800, h=[], v=[])}, {1: []}):
        assert c.model is d.tables[0] and c.source == "model_spans"
    assert d.tables[0].data.model_dump() == before


def test_from_dict_keeps_old_shape():
    c = TableCandidate.from_dict({"page": 3, "box": (1, 2, 3, 4), "data": None, "pages": [3, 4], "continues": True})
    assert (c.source, c.page, c.pages, c.flags) == ("clip", 3, [3, 4], {"continues": True})
