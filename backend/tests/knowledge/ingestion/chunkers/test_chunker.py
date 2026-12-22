# -*- coding: utf-8 -*-
"""구조 기반 청킹 단위 테스트 — 가상의 규정 조각만 쓴다 (실제 문서 내용 없음)."""
import pytest

from knowledge.ingestion.chunkers import Config, chunk_document, for_prompt
from knowledge.ingestion.chunkers import tables as T
from knowledge.ingestion.chunkers.marks import find_mark, split_inline_circled
from knowledge.ingestion.chunkers.tree import build_tree


def el(text, typ="text", page=1, path=None, **kw):
    return {"type": typ, "text": text, "page": page, "pages": [page], "heading_path": path or [], **kw}


def table_el(rows, header=True, page=1):
    cells = [{"r": r, "c": c, "rs": 1, "cs": 1, "text": v, "h": header and r == 0}
             for r, row in enumerate(rows) for c, v in enumerate(row)]
    return {"type": "table", "text": " ".join(v for row in rows for v in row), "page": page, "pages": [page],
            "heading_path": [], "table": {"rows": len(rows), "cols": len(rows[0]), "cells": cells, "source": "test"}}


LONG = "부서장은 소관 업무의 처리 결과를 정해진 기한까지 보고하여야 하며 그 내용을 기록으로 남겨야 한다. " * 12


# ------------------------------------------------------------------ 번호 기호
def test_article_mark_needs_title_or_heading():
    m = find_mark("제3조(보고) 부서장은 보고하여야 한다.")
    assert m.family == "law" and m.kind == "조" and m.label == "제3조(보고)" and m.rest.startswith("부서장은")
    assert find_mark("제3조에 따라 보고한다.") is None                    # 본문 인용은 제목이 아니다
    assert find_mark("제3조의2(특례)").label == "제3조의2(특례)"
    assert find_mark("제3조", is_heading=True).kind == "조"


def test_chapter_and_root_marks():
    assert find_mark("제1장 총칙").kind == "장"
    assert find_mark("제2절 책임").kind == "절"
    assert find_mark("부칙").family == "root"
    assert find_mark("[별표 1] 분류 기준").family == "root"
    assert find_mark("서식을 제출하여야 한다.") is None


def test_item_marks():
    assert find_mark("① 회사는 둔다.").kind == "circled"
    assert find_mark("1. 정보자산").kind == "num_dot"
    assert find_mark("가. 서버").kind == "hangul_dot"
    assert find_mark("(1) 첫째").kind == "paren_num"
    assert find_mark("1.5배로 늘린다") is None
    assert find_mark("○ 주요 내용") is None                              # 글머리 기호는 항목 아님


def test_inline_circled_split_only_in_sequence():
    assert split_inline_circled("① 첫째 항이다. ② 둘째 항이다. ③ 셋째.") == ["① 첫째 항이다.", "② 둘째 항이다.", "③ 셋째."]
    assert split_inline_circled("① 이 항은 ①에 따른다.") == ["① 이 항은 ①에 따른다."]


# ------------------------------------------------------------------ 나무
def test_tree_law_and_items():
    els = [el("규정", "title"), el("제1장 총칙", "section_header"), el("제1조(목적) 목적을 정한다."),
           el("제2조(정의) 뜻은 다음과 같다."), el("1. 정보"), el("가. 세부"), el("나. 세부2"), el("2. 시스템"),
           el("제2장 조직", "section_header"), el("제3조(책임) ① 첫째. ② 둘째.")]
    t = build_tree(els)
    assert t.title == "규정"
    ch1, ch2 = t.root.children
    assert ch1.label == "제1장 총칙" and [a.label for a in ch1.children] == ["제1조(목적)", "제2조(정의)"]
    art2 = ch1.children[1]
    assert [i.label for i in art2.children] == ["1.", "2."]                    # 1. 과 2. 는 형제
    assert [i.label for i in art2.children[0].children] == ["가.", "나."]       # 가. 나. 는 1. 의 자식
    assert [i.label for i in ch2.children[0].children] == ["①", "②"]          # 붙어 나온 ①② 도 나뉨


# ------------------------------------------------------------------ 청크
def test_articles_become_chunks_with_path_prefix():
    els = [el("규정", "title"), el("제1장 총칙", "section_header"), el("제1조(목적) " + LONG), el("제2조(정의) " + LONG)]
    cs = chunk_document({"elements": els, "document_version_id": 7})
    assert [c["heading_path"] for c in cs] == [["제1장 총칙", "제1조(목적)"], ["제1장 총칙", "제2조(정의)"]]
    assert cs[0]["embed_text"].startswith("규정 > 제1장 총칙 > 제1조(목적)\n")
    assert cs[0]["content"].startswith("제1조(목적)\n") and cs[0]["document_version_id"] == 7


def test_short_siblings_merge_long_ones_do_not():
    els = [el("제1장 총칙", "section_header"), el("제1조(목적) 짧다."), el("제2조(정의) 짧다."), el("제3조(보고) " + LONG * 2)]
    cs = chunk_document({"elements": els})
    assert cs[0]["sections"] == ["제1조(목적)", "제2조(정의)"] and cs[0]["heading_path"] == ["제1장 총칙"]
    assert cs[1]["heading_path"] == ["제1장 총칙", "제3조(보고)"]


def test_long_article_splits_at_paragraph_marks():
    cfg = Config(max_tokens=200, min_tokens=10)
    els = [el("제5조(보고) " + "① " + LONG[:300]), el("② " + LONG[:300]), el("③ " + LONG[:300])]
    cs = chunk_document({"elements": els}, cfg)
    assert len(cs) >= 2 and all(c["tokens"] <= cfg.max_tokens for c in cs)
    starts = [c["content"].split("\n")[0] for c in cs]
    assert all(s.startswith(("제5조", "①", "②", "③")) for s in starts)        # 항 경계에서 나뉨 (문장 중간 아님)


def test_table_chunk_takes_intro_and_serializes_rows():
    els = [el("제8조(분류) 분류는 다음과 같다:"),
           table_el([["등급", "기밀성", "무결성"], ["1등급", "상", "상"], ["2등급", "중", "하"]])]
    cs = chunk_document({"elements": els})
    tab = [c for c in cs if c["kind"] == "table"][0]
    assert tab["content"].startswith("분류는 다음과 같다:\n| 등급 |")
    assert "기밀성: 상; 무결성: 상" in tab["embed_text"]                        # 값이 같아도 다른 칸이면 둘 다
    assert all("다음과 같다" not in c["content"] for c in cs if c["kind"] != "table")   # 안내 문장은 옮겨 감 (중복 없음)


def test_big_table_split_repeats_header():
    rows = [["항목", "내용"]] + [[f"항목{i}", LONG[:120]] for i in range(12)]
    cs = chunk_document({"elements": [table_el(rows)]}, Config(max_tokens=300))
    parts = [c for c in cs if c["kind"] == "table"]
    assert len(parts) >= 2 and parts[0]["table_part"] == f"1/{len(parts)}"
    assert all(p["content"].startswith("| 항목 | 내용 |") for p in parts)


def test_footnote_attached_to_mentioning_chunk():
    els = [el("제1조(목적) " + LONG), el("제2조(기준) 기준금액1)을 넘으면 보고한다. " + LONG), el("1) 기준금액은 1억원", "footnote")]
    cs = chunk_document({"elements": els})
    assert "1) 기준금액은 1억원" in cs[1]["content"] and "1) 기준금액" not in cs[0]["content"]


def test_every_text_kept_once():
    els = [el("규정", "title"), el("제1장 총칙", "section_header"), el("제1조(목적) 목적을 정한다."),
           el("제2조(정의) " + LONG), el("1. 정보"), el("부칙", "section_header"), el("제1조(시행일) 공포한 날부터 시행한다.")]
    cs = chunk_document({"elements": els})
    body = "\n".join(c["content"] for c in cs)
    for t in ["목적을 정한다.", "1. 정보", "공포한 날부터 시행한다."]:
        assert body.count(t) == 1
    assert cs[-1]["heading_path"][0] == "부칙"


def test_prompt_whole_when_short():
    p = for_prompt({"markdown": "# 규정\n짧은 문서", "elements": []})
    assert p["mode"] == "whole" and p["text"].startswith("# 규정")


# ------------------------------------------------------------------ 12-11: 상자 표·표 앞 문맥·단위 행
def test_box_table_becomes_text_and_merges():
    """1칸·1행 상자 표는 글로 다뤄 같은 절 글과 함께 담긴다 (짧은 표 청크로 혼자 떨어지지 않음)."""
    els = [el("설명회를 총 2회 개최합니다."), table_el([["◈ (참가신청) 각 회차별 약 350명 내외"]], header=False)]
    cs = chunk_document({"elements": els})
    assert len(cs) == 1 and cs[0]["kind"] != "table"
    assert "설명회" in cs[0]["content"] and "350명" in cs[0]["content"]


def test_table_gets_previous_sentence_as_context_in_embed_only():
    els = [el("◈ (개요) 설명회를 총 2회 개최합니다."),
           table_el([["구 분", "일 시"], ["1회차", "12.7."], ["2회차", "12.14."]])]
    cs = chunk_document({"elements": els})
    tab = [c for c in cs if c["kind"] == "table"][0]
    assert "총 2회 개최" in tab["embed_text"] and "총 2회 개최" not in tab["content"]
    assert any("총 2회 개최" in c["content"] for c in cs if c["kind"] != "table")   # 원래 글 청크에도 그대로


def test_unit_row_is_not_column_name():
    els = [table_el([["(단위: 배, %)", "", ""], ["", "지니계수", "5분위배율"], ["2025년", "0.327", "5.80"]], header=False)]
    tab = chunk_document({"elements": els})[0]
    assert "(단위: 배, %):" not in tab["embed_text"] and "지니계수: 0.327" in tab["embed_text"]
    assert "(단위: 배, %)" in tab["content"]


def test_context_only_on_first_part_of_split_table():
    rows = [["항목", "내용"]] + [[f"항목{i}", LONG[:120]] for i in range(12)]
    cs = chunk_document({"elements": [el("대손비용은 4.9조원이다."), table_el(rows)]}, Config(max_tokens=300))
    parts = [c for c in cs if c["kind"] == "table"]
    assert len(parts) >= 2
    assert "4.9조원" in parts[0]["embed_text"] and all("4.9조원" not in p["embed_text"] for p in parts[1:])


# ------------------------------------------------------------------ 12-21: 표 맨 위의 제목 줄
def _table(rows, cells):
    """cells: (행, 열, 글, 세로 병합, 가로 병합). 엑셀처럼 0행만 머리행으로 표시한다."""
    cs = [{"r": r, "c": c, "rs": rs, "cs": w, "text": t, "h": r == 0} for r, c, t, rs, w in cells]
    return {"rows": rows, "cols": max(c["c"] + c["cs"] for c in cs), "cells": cs}


BODY_ROWS = [(3, 0, "1.10", 1, 1), (3, 1, "2.80", 1, 1), (3, 2, "350", 1, 1), (3, 3, "120", 1, 1),
             (4, 0, "2.10", 1, 1), (4, 1, "2.90", 1, 1), (4, 2, "360", 1, 1), (4, 3, "130", 1, 1)]


def test_title_rows_are_not_column_names():
    """제목 + 단위 줄 아래 2단 머리(세로 병합)가 진짜 열 이름이다. 뗀 제목은 청크 앞에 남는다."""
    t = _table(5, [(0, 0, "10년물", 1, 1), (0, 3, "(단위 : 억원,%)", 1, 1),
                   (1, 0, "입찰일", 2, 1), (1, 1, "금리", 2, 1), (1, 2, "경쟁입찰", 1, 2), (2, 2, "응찰액", 1, 1), (2, 3, "낙찰액", 1, 1)] + BODY_ROWS)
    e = table_el([["a"]])
    e["table"] = t
    tab = [c for c in chunk_document({"elements": [e], "file_name": "가상.xlsx"}) if c["kind"] == "table"][0]
    assert "입찰일: 1.10; 금리: 2.80; 경쟁입찰 응찰액: 350; 경쟁입찰 낙찰액: 120" in tab["embed_text"]
    assert "10년물:" not in tab["embed_text"] and "10년물 (단위 : 억원,%)" in tab["content"]


def test_title_with_button_text_and_empty_row():
    t = _table(5, [(0, 0, "월별 계수", 1, 3), (0, 3, "숨기기", 1, 1), (1, 0, "(2026년 12월)", 1, 3),
                   (2, 0, "종목", 1, 1), (2, 1, "가", 1, 1), (2, 2, "나", 1, 1), (2, 3, "다", 1, 1)] + BODY_ROWS)
    rest, top = T.peel_top_rows(t)
    assert top == "월별 계수 숨기기\n(2026년 12월)" and rest["rows"] == 3 and T.header_rows(rest) == [0]
    rest, top = T.peel_top_rows(_table(5, [(2, 0, "종목", 1, 1), (2, 1, "가", 1, 1), (2, 2, "나", 1, 1)] + BODY_ROWS))
    assert top == "" and rest["rows"] == 3


@pytest.mark.parametrize("cells", [
    [(0, 0, "구분", 1, 1), (0, 1, "가", 1, 1), (0, 2, "나", 1, 1), (0, 3, "다", 1, 1)],     # 보통 머리행
    [(0, 1, "2025년", 1, 3), (1, 0, "구분", 1, 1), (1, 1, "가", 1, 1), (1, 2, "나", 1, 1)],     # 첫 열이 빈 윗단 머리
    [(0, 0, "구분", 1, 3), (0, 3, "비고", 3, 1), (1, 0, "가", 1, 1), (1, 1, "나", 1, 1), (1, 2, "다", 1, 1)],     # 세로 병합이 걸친 머리
    [(0, 0, "2.4", 1, 1), (1, 0, "가", 1, 1), (1, 1, "나", 1, 1), (1, 2, "다", 1, 1)],     # 숫자뿐인 칸
    [(0, 0, "1. 첫째 과제", 1, 4), (1, 0, "가", 1, 1), (1, 1, "나", 1, 1), (1, 2, "다", 1, 1), (2, 0, "2. 둘째 과제", 1, 4)],     # 구획 줄이 이어지는 목록
    [(0, 0, "신청서", 1, 4), (1, 0, "이름", 1, 1), (1, 1, "홍길동", 1, 3)],     # 이름|값 서식
])
def test_other_first_rows_stay(cells):
    t = _table(5, cells + BODY_ROWS)
    assert T.peel_top_rows(t) == (t, "")
