# -*- coding: utf-8 -*-
"""고르기 층(arbiter.arrange_tables) — 근거 순위: 칸 클립 > 선 격자 > 모델. 같은 자리에 둘 다 통과하면 칸 클립."""
from docling_core.types.doc import (BoundingBox, CoordOrigin, DoclingDocument, ProvenanceItem, Size, TableCell,
                                    TableData)

from knowledge.ingestion.parsers.pdf.arbiter import arrange_tables
from knowledge.ingestion.parsers.pdf.candidates import TableCandidate
from knowledge.ingestion.parsers.pdf.line_tables import LineCandidates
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
    log = arrange_tables(d, LineCandidates({1: PageLines(height=800, h=HS, v=VS)}, WS), clips, lambda o, **kw: src.update({id(o): kw}))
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


def test_model_stays_when_line_grid_lumps_numbers():
    """안쪽 선이 없는 자리의 숫자를 선 격자가 한 칸에 뭉치면, 숫자를 나눠 읽은 모델 표를 그대로 둔다 (12-16)."""
    rows = [["구분", "2025"], ["전체 남자", "46.7"], ["", "45.2"]]
    d = DoclingDocument(name="t")
    d.add_page(page_no=1, size=Size(width=600, height=800))
    d.add_table(data=TableData(num_rows=3, num_cols=2, table_cells=_cells(rows)),
                prov=ProvenanceItem(page_no=1, charspan=(0, 0), bbox=BoundingBox(l=100, t=100, r=400, b=160, coord_origin=CoordOrigin.TOPLEFT)))
    ws = {1: [("구분", 110, 105, 130, 125), ("2025", 260, 105, 280, 125), ("전체", 110, 132, 130, 142), ("남자", 135, 132, 155, 142),
              ("46.7", 260, 132, 280, 142), ("45.2", 260, 147, 280, 157)]}
    log = arrange_tables(d, LineCandidates({1: PageLines(height=800, h=HS, v=VS)}, ws), [], lambda o, **kw: None)
    assert log["arbiter"][0]["chose"] == "모델" and d.tables[0].data.num_rows == 3
    assert "뭉침" in log["line_tables"]["skipped"][0]["why"]


def test_lumped_grid_still_beats_empty_model_table():
    """모델 표가 내용 없는 1x1이면 '덜 뭉쳤다'고 남기지 않는다."""
    from knowledge.ingestion.parsers.pdf.line_tables import lumps_more
    lumped = TableData(num_rows=1, num_cols=2, table_cells=_cells([["1 2 3", "4 5"]]))
    assert lumps_more(TableData(num_rows=1, num_cols=1, table_cells=_cells([[""]])), lumped) is None
    assert lumps_more(TableData(num_rows=1, num_cols=5, table_cells=_cells([["1", "2", "3", "4", "5"]])), lumped) is not None


def test_side_by_side_tables_are_split():
    """모델이 나란한 표 둘을 한 표로 읽음 + 떨어진 선 묶음 둘 → 열에서 나눈다. 사이를 걸치는 칸이 있으면 그대로."""
    xs = [100, 150, 200, 220, 270, 320]
    hs = [(y, a, b) for y in (100, 130, 160) for a, b in ((100, 200), (220, 320))]
    pl = {1: PageLines(height=800, h=hs, v=[(x, 100, 160) for x in xs])}
    txt = [["가", "1", "나", "2"], ["다", "3", "라", "4"]]
    mid = [125, 175, 245, 295]
    ws = {1: [(t, mid[c] - 5, 110 + 30 * r, mid[c] + 5, 120 + 30 * r) for r, row in enumerate(txt) for c, t in enumerate(row)]}

    def doc(span):
        d = DoclingDocument(name="t")
        d.add_page(page_no=1, size=Size(width=600, height=800))
        cells = _cells(txt)
        for c in cells:
            x = mid[c.start_col_offset_idx]
            c.bbox = BoundingBox(l=x - 5, t=110, r=x + 5, b=120, coord_origin=CoordOrigin.TOPLEFT)
        if span:
            cells[1].end_col_offset_idx, cells[1].col_span = 3, 2
            del cells[2]
        d.add_table(data=TableData(num_rows=2, num_cols=4, table_cells=cells),
                    prov=ProvenanceItem(page_no=1, charspan=(0, 0), bbox=BoundingBox(l=100, t=100, r=320, b=160, coord_origin=CoordOrigin.TOPLEFT)))
        return d
    d = doc(False)
    log = arrange_tables(d, LineCandidates(pl, ws), [], lambda o, **kw: None)
    assert log["side_split"][0]["after"] == ["2x2", "2x2"]
    got = [t for t, _ in d.iterate_items()]
    assert [[c.text for c in t.data.table_cells] for t in got] == [["가", "1", "다", "3"], ["나", "2", "라", "4"]]
    assert arrange_tables(doc(True), LineCandidates(pl, ws), [], lambda o, **kw: None)["side_split"] == []


def test_slot_grows_when_lines_and_clip_agree():
    """모델이 아래 행을 놓친 자리: 선 묶음과 칸 클립이 같은 큰 자리를 가리킬 때만 넓힌다."""
    def doc():
        d = DoclingDocument(name="t")
        d.add_page(page_no=1, size=Size(width=600, height=800))
        d.add_table(data=TableData(num_rows=1, num_cols=2, table_cells=_cells([["가", "나"]])),
                    prov=ProvenanceItem(page_no=1, charspan=(0, 0), bbox=BoundingBox(l=100, t=100, r=400, b=128, coord_origin=CoordOrigin.TOPLEFT)))
        return d
    clip = TableCandidate("clip", 1, (100, 100, 400, 160), TableData(num_rows=2, num_cols=2, table_cells=_cells([["가", "나"], ["다", "라"]])), pages=[1])
    d = doc()
    log, src = _run(d, [clip])
    assert len(log["grown"]) == 1 and d.tables[0].data.num_rows == 2 and src[id(d.tables[0])]["source"] == "칸 클립"
    assert _run(doc(), [])[0]["grown"] == []
