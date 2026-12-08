"""파싱본 → 원문 보기 블록 (knowledge/doc_files.view_blocks). DB 없이 돈다."""

from __future__ import annotations

from knowledge.doc_files import view_blocks

PARSED = {"elements": [
    {"type": "page_header", "text": "머리말", "heading_path": []},
    {"type": "title", "text": "휴가규정", "heading_path": ["휴가규정"]},
    {"type": "section_header", "text": "제1장 총칙", "heading_path": ["휴가규정", "제1장 총칙"]},
    {"type": "section_header", "text": "제3조(연차휴가)", "heading_path": ["휴가규정", "제1장 총칙", "제3조(연차휴가)"]},
    {"type": "text", "text": "전년도중 8할이상 근무한 자 : 15일", "marker": "1.",
     "heading_path": ["휴가규정", "제1장 총칙", "제3조(연차휴가)"]},
    {"type": "text", "text": "  ", "heading_path": ["휴가규정"]},
    {"type": "table", "text": "구분 일비", "heading_path": ["휴가규정", "별표"], "table": {"rows": 3, "cols": 2, "cells": [
        {"r": 1, "c": 0, "rs": 2, "cs": 1, "text": "임원", "h": False},
        {"r": 0, "c": 0, "rs": 1, "cs": 1, "text": "구분", "h": True},
        {"r": 0, "c": 1, "rs": 1, "cs": 1, "text": "일비", "h": True},
        {"r": 1, "c": 1, "rs": 1, "cs": 1, "text": "25,000", "h": False},
        {"r": 2, "c": 1, "rs": 1, "cs": 1, "text": "30,000"}]}},
    {"type": "table", "text": "", "heading_path": [], "table": {"rows": 1, "cols": 1, "cells": [{"r": 0, "c": 0, "text": ""}]}},
]}


def test_blocks_keep_headings_paragraphs_and_tables():
    blocks = view_blocks(PARSED)
    assert [b["type"] for b in blocks] == ["heading", "heading", "heading", "text", "table"]   # 머리말·빈 글·빈 표 빠짐
    title, part, article, para, table = blocks
    assert (title["level"], part["level"], article["level"]) == (0, 1, 2)
    assert para["text"] == "1. 전년도중 8할이상 근무한 자 : 15일"                                # 목록 번호를 다시 붙인다
    assert para["path"] == ["휴가규정", "제1장 총칙", "제3조(연차휴가)"]
    assert [[c["text"] for c in row] for row in table["rows"]] == [["구분", "일비"], ["임원", "25,000"], ["30,000"]]
    assert table["rows"][1][0]["rs"] == 2 and table["rows"][0][0]["h"] is True


def test_empty_or_missing_elements():
    assert view_blocks({}) == []
    assert view_blocks({"elements": [{"type": "text", "text": "가.", "marker": "가."}]})[0]["text"] == "가."
