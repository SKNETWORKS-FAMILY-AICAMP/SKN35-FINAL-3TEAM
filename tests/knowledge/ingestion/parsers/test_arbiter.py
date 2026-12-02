# -*- coding: utf-8 -*-
"""고르기 층(arbiter.arrange_tables) — 근거 순위: 칸 클립 > 선 격자 > 모델. 같은 자리에 둘 다 통과하면 칸 클립."""
from docling_core.types.doc import (BoundingBox, CoordOrigin, DoclingDocument, ProvenanceItem, Size, TableCell,
                                    TableData)

from knowledge.ingestion.parsers.pdf.arbiter import arrange_tables
from knowledge.ingestion.parsers.pdf.candidates import TableCandidate
from knowledge.ingestion.parsers.pdf.pdf_lines import PageLines

HS = [(100, 100, 400), (130, 100, 400), (160, 100, 400)]
VS = [(100, 100, 160), (250, 100, 160), (400, 100, 160)]
WS = {1: [("가", 110, 105, 130, 125), ("나", 260, 105, 280, 125), ("다", 110, 135, 130, 155), ("라", 260, 135, 280, 155)]}


def _cells(rows):
    return [TableCell(start_row_offset_idx=r, end_row_offset_idx=r + 1, start_col_offset_idx=c, end_col_offset_idx=c + 1,
                      row_span=1, col_span=1, text=t) for r, row in enumerate(rows) for c, t in enumerate(row)]


def _doc():
    d = DoclingDocument(name="t")
    d.add_page(page_no=1, size=Size(width=600, height=800))
    d.add_table(data=TableData(num_rows=1, num_cols=1, table_cells=_cells([["가나다라"]])),        # 모델이 틀린 표
                prov=ProvenanceItem(page_no=1, charspan=(0, 0), bbox=BoundingBox(l=100, t=100, r=400, b=160, coord_origin=CoordOrigin.TOPLEFT)))
    return d


def _run(d, clips):
    src = {}
    log = arrange_tables(d, {1: PageLines(height=800, h=HS, v=VS)}, WS, clips, lambda o, **kw: src.update({id(o): kw}))
    return log, src


def test_line_grid_beats_model():
    d = _doc()
    log, src = _run(d, [])
    assert d.tables[0].data.num_rows == 2 and src[id(d.tables[0])]["source"] == "선 격자"
    assert log["arbiter"][0]["chose"].startswith("선 격자")


def test_clip_beats_line_grid():
    d = _doc()
    clip = TableCandidate("clip", 1, (100, 100, 400, 160),
                          TableData(num_rows=2, num_cols=2, table_cells=_cells([["가", "나"], ["다", "라"]])))
    log, src = _run(d, [clip])
    assert src[id(d.tables[0])]["source"] == "칸 클립" and log["arbiter"][0] == {**log["arbiter"][0], "chose": "칸 클립"}
    assert log["arbiter"][0]["line"] is not None                     # 선 격자도 통과했지만 순위에서 짐


def test_clip_split_stacked_tables():
    """모델이 위아래로 쌓인 두 표를 한 자리로 잡았고 칸 클립 후보는 따로일 때 → 자리를 둘로 나눔 (1:N 짝, 위 → 아래 순서)."""
    d = _doc()
    top = TableCandidate("clip", 1, (100, 100, 400, 130), TableData(num_rows=1, num_cols=2, table_cells=_cells([["가", "나"]])))
    bot = TableCandidate("clip", 1, (100, 130, 400, 160), TableData(num_rows=1, num_cols=2, table_cells=_cells([["다", "라"]])))
    log, src = _run(d, [bot, top])                                    # 후보 순서가 뒤바뀌어도 위 → 아래로
    assert [[c.text for c in t.data.table_cells] for t in d.tables] == [["가", "나"], ["다", "라"]]
    assert all(src[id(t)]["source"] == "칸 클립" for t in d.tables)
    assert log["clip_tables"]["replaced"][0]["pair"] == "나눔"


def test_clip_split_needs_char_coverage():
    """나눠 덮어도 그 자리 글자를 KEEP_CHARS 이상 담지 못하면 나누지 않는다 (아래 표 후보 없음 → 선 격자)."""
    d = _doc()
    top = TableCandidate("clip", 1, (100, 100, 400, 130), TableData(num_rows=1, num_cols=2, table_cells=_cells([["가", "나"]])))
    other = TableCandidate("clip", 1, (100, 130, 400, 160), TableData(num_rows=1, num_cols=2, table_cells=_cells([["마", "바"]])))
    log, src = _run(d, [top, other])
    assert len(d.tables) == 1 and src[id(d.tables[0])]["source"] == "선 격자"
