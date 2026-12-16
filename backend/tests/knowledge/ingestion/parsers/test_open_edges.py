# -*- coding: utf-8 -*-
"""양옆이 트인 표 닫기(open_edges, kordoc closeOpenTableEdges 이식) 단위 테스트."""
from knowledge.ingestion.parsers.pdf.open_edges import chain_collinear, close_open_edges, close_open_ends

# 가로 괘선 4줄(전폭 100~400), 안쪽 세로선 2개(200, 300)만 있고 바깥 세로 테두리는 없는 표
HS = [(100.0, 100.0, 400.0), (130.0, 100.0, 400.0), (160.0, 100.0, 400.0), (190.0, 100.0, 400.0)]
VS = [(200.0, 100.0, 190.0), (300.0, 100.0, 190.0)]


def test_virtual_borders_added_on_both_open_sides():
    out = close_open_edges(HS, VS)
    assert sorted(round(v[0]) for v in out) == [100, 400] and all((v[1], v[2]) == (100.0, 190.0) for v in out)


def test_closed_side_not_duplicated():
    """왼쪽에 이미 세로선이 있으면 오른쪽만 합성한다."""
    out = close_open_edges(HS, VS + [(100.0, 100.0, 190.0)])
    assert [round(v[0]) for v in out] == [400]


def test_no_interior_vertical_means_not_a_table():
    """가로선만 있는 영역(밑줄·구분선)에는 테두리를 만들지 않는다."""
    assert close_open_edges(HS, []) == []


def test_chain_joins_cell_by_cell_rules():
    assert chain_collinear([(100.0, 100.0, 200.0), (100.5, 201.0, 300.0)]) == [(100.0, 100.0, 300.0)]


# ------------------------------------------------------------------ 표 사이에서 끊기 · 괘선 사이마다 판단 (12-16)
def _w(text, y, x=250.0):
    return (text, x - 20, y - 5, x + 20, y + 5)


# 위 표(100~160) · 사이(160~260) · 아래 표(260~320). 괘선은 모두 전폭, 세로선은 표 안에만
STACK_H = [(y, 100.0, 400.0) for y in (100.0, 130.0, 160.0, 260.0, 290.0, 320.0)]
STACK_V = [(250.0, 100.0, 160.0), (250.0, 260.0, 320.0)]


def test_virtual_border_stops_at_paragraph_between_tables():
    """두 표 사이에 여러 줄 높이의 글 → 위·아래 표에 따로 긋는다 (관통하면 두 표가 붙는다)."""
    out = close_open_edges(STACK_H, STACK_V, [_w("설명", 190), _w("문단", 210)])
    assert sorted(out) == [(100.0, 100.0, 160.0), (100.0, 260.0, 320.0), (400.0, 100.0, 160.0), (400.0, 260.0, 320.0)]


def test_low_full_width_row_stays_in_table():
    """한 줄 높이 전폭 행('휴식'·소제목)은 표 안의 행이다."""
    hs = [(y, 100.0, 400.0) for y in (100.0, 130.0, 150.0, 180.0)]
    out = close_open_edges(hs, [(250.0, 100.0, 130.0), (250.0, 150.0, 180.0)], [_w("휴식", 140)])
    assert sorted(out) == [(100.0, 100.0, 180.0), (400.0, 100.0, 180.0)]


def test_vertical_of_another_box_does_not_close_the_side():
    """위쪽 닫힌 표의 세로선이 있어도 아래 트인 표의 바깥 변은 긋는다. 두 표 사이 틈에는 긋지 않는다."""
    closed = [(100.0, 100.0, 160.0), (400.0, 100.0, 160.0)]
    hs = [(y, 100.0, 400.0) for y in (100.0, 130.0, 160.0, 180.0, 210.0, 240.0)]
    out = close_open_edges(hs, closed + [(250.0, 100.0, 160.0), (250.0, 180.0, 240.0)], [])
    assert sorted(out) == [(100.0, 180.0, 240.0), (400.0, 180.0, 240.0)]


def test_frame_around_table_is_not_its_side():
    """괘선 끝에서 떨어져 있는 글상자 테두리는 표의 변이 아니다."""
    out = close_open_edges(HS, VS + [(92.0, 50.0, 300.0), (408.0, 50.0, 300.0)])
    assert sorted(round(v[0]) for v in out) == [100, 400]


def test_open_bottom_is_closed():
    """머리 행만 있고 아래 가로선이 없는 표(쪽 넘김) → 세로선이 끝나는 높이에 가로선."""
    hs = [(100.0, 100.0, 400.0), (120.0, 100.0, 400.0)]
    vs = [(x, 100.0, 600.0) for x in (100.0, 250.0, 400.0)]
    ws = [_w("현행", 300, 175), _w("개정안", 300, 325)]
    assert close_open_ends(hs, vs, ws) == [(600.0, 100.0, 400.0)]
    assert close_open_ends(hs, vs, []) == []                                  # 글이 없으면 그래프 눈금선일 수 있다
    assert close_open_ends(hs + [(600.0, 100.0, 400.0)], vs, ws) == []         # 이미 닫힌 표


def test_inner_column_is_not_closed_across_merged_cell():
    """짧은 가로선 묶음의 왼끝(160)은 표 안쪽 열 경계다. 전폭 가로선이 지나는 병합 칸 자리(150~200)에는 긋지 않는다."""
    hs = [(y, 100.0, 400.0) for y in (100.0, 160.0, 190.0, 250.0)] + [(y, 160.0, 400.0) for y in (115.0, 130.0, 145.0, 205.0, 220.0, 235.0)]
    vs = [(100.0, 100.0, 250.0), (400.0, 100.0, 250.0), (300.0, 100.0, 250.0), (160.0, 100.0, 160.0), (160.0, 190.0, 250.0)]
    assert close_open_edges(hs, vs, [_w("예산", 175, 200)]) == []
