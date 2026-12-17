"""선 사이에 뭉친 행·열 나누기, 그림으로 읽힌 숫자 표 되살리기 (pdf/stacked_cells.py)."""
from docling_core.types.doc import (BoundingBox, CoordOrigin, DocItemLabel, DoclingDocument, PictureItem, ProvenanceItem, Size,
                                    TableCell, TableData, TableItem)

from knowledge.ingestion.parsers.pdf.pdf_lines import PageLines
from knowledge.ingestion.parsers.pdf.line_fill import pictures_to_tables
from knowledge.ingestion.parsers.pdf.line_tables import LineCandidates
from knowledge.ingestion.parsers.pdf.stacked_cells import split_spans, split_stacked

H = 8.0


def w(text, x, y, width=None):
    """가운데 (x, y) 낱말."""
    half = (width or 4.0 * len(text)) / 2
    return (text, x - half, y - H / 2, x + half, y + H / 2)


def grid(xs, ys, words, spans=()):
    """격자 좌표 → TableData (칸 글자 = 그 자리 낱말). spans: [(r0, r1, c0, c1)]"""
    covered = {(r, c) for r0, r1, c0, c1 in spans for r in range(r0, r1) for c in range(c0, c1)}
    boxes = list(spans) + [(r, r + 1, c, c + 1) for r in range(len(ys) - 1) for c in range(len(xs) - 1) if (r, c) not in covered]
    cells = []
    for r0, r1, c0, c1 in sorted(boxes):
        l, t, r, b = xs[c0], ys[r0], xs[c1], ys[r1]
        ins = sorted((x for x in words if l <= (x[1] + x[3]) / 2 <= r and t <= (x[2] + x[4]) / 2 <= b), key=lambda x: (x[2], x[1]))
        cells.append(TableCell(start_row_offset_idx=r0, end_row_offset_idx=r1, start_col_offset_idx=c0, end_col_offset_idx=c1,
                               row_span=r1 - r0, col_span=c1 - c0, text=" ".join(x[0] for x in ins),
                               bbox=BoundingBox(l=l, t=t, r=r, b=b, coord_origin=CoordOrigin.TOPLEFT)))
    return TableData(num_rows=len(ys) - 1, num_cols=len(xs) - 1, table_cells=cells)


def rows(data):
    out = [[None] * data.num_cols for _ in range(data.num_rows)]
    for c in data.table_cells:
        out[c.start_row_offset_idx][c.start_col_offset_idx] = c.text
    return out


HEAD = [w("연도", 25, 10), w("남자", 75, 10), w("여자", 125, 10)]


def test_rows_between_rules_are_split():
    body = [x for i, y in enumerate((30, 42, 54)) for x in (w(str(2025 + i), 25, y), w(f"1,{i}00", 75, y), w(f"{i}.5", 125, y))]
    new = split_stacked(grid([0, 50, 100, 150], [0, 20, 60], HEAD + body), HEAD + body)
    assert rows(new) == [["연도", "남자", "여자"], ["2025", "1,000", "0.5"], ["2026", "1,100", "1.5"], ["2027", "1,200", "2.5"]]


def test_blank_values_stay_in_their_row():
    body = [w("2025", 25, 30), w("1.0", 75, 30), w("2.0", 125, 30), w("2026", 25, 42), w("3.0", 125, 42),
            w("2027", 25, 54), w("4.0", 75, 54), w("5.0", 125, 54)]
    new = split_stacked(grid([0, 50, 100, 150], [0, 20, 60], HEAD + body), HEAD + body)
    assert rows(new)[2] == ["2026", "", "3.0"]


def test_single_line_label_spans_split_rows():
    body = [w("전체", 25, 42)] + [x for i, y in enumerate((30, 42, 54)) for x in (w(f"{i}.1", 75, y), w(f"{i}.2", 125, y))]
    new = split_stacked(grid([0, 50, 100, 150], [0, 20, 60], HEAD + body), HEAD + body)
    label = next(c for c in new.table_cells if c.text == "전체")
    assert (label.start_row_offset_idx, label.end_row_offset_idx) == (1, 4)


def test_wrapped_text_cells_are_not_split():
    body = [w("작업장", 25, 30), w("정리", 25, 42), w("안전모", 75, 30), w("착용", 75, 42), w("1", 125, 36)]
    assert split_stacked(grid([0, 50, 100, 150], [0, 20, 60], HEAD + body), HEAD + body) is None


def test_value_with_parenthesis_below_is_one_cell():
    body = [w("합계", 25, 36), w("12.3", 75, 30), w("(4.5)", 75, 42), w("45.6", 125, 30), w("(7.8)", 125, 42)]
    assert split_stacked(grid([0, 50, 100, 150], [0, 20, 60], HEAD + body), HEAD + body) is None


def test_masked_text_is_not_a_number():
    body = [w("합계", 25, 36), w("****", 75, 30), w("*", 75, 42), w("****", 125, 30), w("*", 125, 42)]
    assert split_stacked(grid([0, 50, 100, 150], [0, 20, 60], HEAD + body), HEAD + body) is None


def test_columns_without_rules_are_split():
    ws = [w("구분", 25, 10)] + [w(str(2025 + i), 80 + 40 * i, 10) for i in range(3)]
    for r in range(3):
        ws += [w(f"항목{r}", 25, 30 + 20 * r)] + [w(f"{r}{i}.5", 80 + 40 * i, 30 + 20 * r) for i in range(3)]
    new = split_stacked(grid([0, 50, 180], [0, 20, 40, 60, 80], ws), ws)
    assert rows(new)[0] == ["구분", "2025", "2026", "2027"] and rows(new)[2] == ["항목1", "10.5", "11.5", "12.5"]


def test_dates_are_not_split_into_columns():
    ws = [w("이름", 25, 10), w("날짜", 110, 10)]
    for r in range(4):
        ws += [w("김", 25, 30 + 20 * r), w("2025.", 80, 30 + 20 * r), w("12.", 110, 30 + 20 * r), w(f"{r + 1}.", 135, 30 + 20 * r)]
    assert split_stacked(grid([0, 50, 180], [0, 20, 40, 60, 80, 100], ws), ws) is None


def _doc():
    doc = DoclingDocument(name="t")
    doc.add_page(page_no=1, size=Size(width=200, height=300))
    return doc


def _prov(l, t, r, b):
    return ProvenanceItem(page_no=1, charspan=(0, 0), bbox=BoundingBox(l=l, t=t, r=r, b=b, coord_origin=CoordOrigin.TOPLEFT))


def test_line_candidates_split_unless_hancom():
    """선 격자 후보는 뭉친 칸을 나눈 모양으로 나온다. 한컴 PDF(splits=False)는 여러 줄이 진짜 한 칸일 수 있어 그대로."""
    ws = HEAD + [x for i, y in enumerate((30, 42, 54)) for x in (w(str(2025 + i), 25, y), w(f"{i}.1", 75, y), w(f"{i}.5", 125, y))]
    lines = {1: _ruled([0, 50, 100, 150], [0, 20, 60])}
    a, b = (LineCandidates(lines, {1: ws}, splits=x).get(1)[0] for x in (True, False))
    assert (a.get_data().num_rows, b.get_data().num_rows) == (4, 2) and a.flags["split"] == "2x3 → 4x3"


def _ruled(xs, ys):
    return PageLines(300.0, [(y, xs[0], xs[-1]) for y in ys], [(x, ys[0], ys[-1]) for x in xs])


def _picture(doc, ws):
    doc.add_text(label=DocItemLabel.TEXT, text="앞 글", prov=_prov(0, 0, 150, 10))
    pic = doc.add_picture(prov=_prov(0, 50, 150, 170))
    doc.add_text(label=DocItemLabel.TEXT, text="(단위: %)", prov=_prov(100, 40, 150, 48), parent=pic)
    doc.add_text(label=DocItemLabel.TEXT, text=" ".join(x[0] for x in ws), prov=_prov(0, 50, 150, 170), parent=pic)
    doc.add_text(label=DocItemLabel.TEXT, text="뒤 글", prov=_prov(0, 200, 150, 210))


def test_number_table_read_as_picture_becomes_table():
    xs, ys = [0, 50, 100, 150], [50, 70, 90, 110, 130, 150, 170]
    ws = [w(t, x, 60) for t, x in (("연도", 25), ("남자", 75), ("여자", 125))]
    ws += [x for r in range(5) for x in (w(str(2025 + r), 25, 80 + 20 * r), w(f"{r}.1", 75, 80 + 20 * r), w(f"{r}.2", 125, 80 + 20 * r))]
    doc = _doc()
    _picture(doc, ws)
    log, made = pictures_to_tables(doc, LineCandidates({1: _ruled(xs, ys)}, {1: ws}))
    items = [it for it, _ in doc.iterate_items()]
    assert len(made) == 1 and (made[0].data.num_rows, made[0].data.num_cols) == (6, 3)
    assert not any(isinstance(it, PictureItem) for it in items)
    assert [it.text if not isinstance(it, TableItem) else "표" for it in items] == ["앞 글", "(단위: %)", "표", "뒤 글"]


def test_ruled_text_box_stays_a_picture():
    xs, ys = [0, 50, 100, 150], [50, 70, 90, 110, 130, 150, 170]
    ws = [w("내용", x, 60 + 20 * r) for r in range(6) for x in (25, 75, 125)]
    doc = _doc()
    _picture(doc, ws)
    log, made = pictures_to_tables(doc, LineCandidates({1: _ruled(xs, ys)}, {1: ws}))
    assert not made and any(isinstance(it, PictureItem) for it, _ in doc.iterate_items())


# ------------------------------------------------------------------ 여러 열에 걸친 숫자 칸 (12-16)
def test_values_in_spanning_cell_go_to_their_columns():
    body = [w("12", 25, 30), w("34", 75, 30), w("56", 125, 30), w("1", 25, 50), w("2", 75, 50), w("3", 125, 50)]
    data = grid([0, 50, 100, 150], [0, 20, 40, 60], HEAD + body, spans=[(1, 2, 0, 3)])
    assert rows(split_spans(data, HEAD + body)) == [["연도", "남자", "여자"], ["12", "34", "56"], ["1", "2", "3"]]


def test_real_merged_cells_stay():
    """글자가 섞인 칸, 값이 하나뿐인 칸, 한 열에 값이 둘인 칸은 그대로."""
    for body in ([w("합계", 25, 30), w("56", 125, 30)], [w("56", 75, 30)], [w("1", 10, 30), w("2", 30, 30), w("3", 125, 30)]):
        data = grid([0, 50, 100, 150], [0, 20, 40], HEAD + body, spans=[(1, 2, 0, 3)])
        assert split_spans(data, HEAD + body) is None


def test_row_name_and_values_in_spanning_cell():
    """세로선 없는 행에서 이름과 값이 한 칸이 된 경우: 나머지 열이 모두 값 하나씩이면 나눈다. 한 열이라도 비면 그대로."""
    tail = [w("가", 25, 50), w("2", 75, 50), w("3", 125, 50)]
    body = [w("코로나19", 25, 30), w("0.4", 75, 30), w("0.5", 125, 30)] + tail
    data = grid([0, 50, 100, 150], [0, 20, 40, 60], HEAD + body, spans=[(1, 2, 0, 3)])
    assert rows(split_spans(data, HEAD + body))[1] == ["코로나19", "0.4", "0.5"]
    body = [w("제3조", 25, 30), w("0.5", 125, 30)] + tail
    data = grid([0, 50, 100, 150], [0, 20, 40, 60], HEAD + body, spans=[(1, 2, 0, 3)])
    assert split_spans(data, HEAD + body) is None
