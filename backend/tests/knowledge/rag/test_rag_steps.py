# -*- coding: utf-8 -*-
"""knowledge.rag 단계별 확인. 청킹은 KURE-v3 토크나이저가 있어야 해서(EMBEDDING_MODEL_PATH) 없으면 건너뛴다."""
import os
from pathlib import Path

import pytest
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[4] / ".env", override=False)

from knowledge.rag.step3_title import display_text, heading_line  # noqa: E402
from knowledge.rag.step8_prompt import NOT_FOUND, SYSTEM, build_messages  # noqa: E402

need_tok = pytest.mark.skipif(not os.environ.get("EMBEDDING_MODEL_PATH"), reason="EMBEDDING_MODEL_PATH 없음")

PARSED = {"file_name": "휴가규정.hwpx", "elements": [
    {"type": "title", "text": "휴가규정"},
    {"type": "text", "text": "제1장 총칙"},
    {"type": "text", "text": "제1조(목적) 이 규정은 직원의 휴가에 관한 사항을 정함을 목적으로 한다."},
    {"type": "text", "text": "제2장 연차"},
    {"type": "text", "text": "제2조(연차) ① 직원은 연 15일의 연차를 받는다. ② 사용하지 않은 연차는 다음 해로 이월하지 않는다."},
]}


def test_heading_and_display_text():
    assert heading_line(["휴가규정", "제2장 연차", "제2조(연차)"]) == "휴가규정 > 제2장 연차 > 제2조(연차)"
    assert display_text(["휴가규정", "제2조"], "본문") == "휴가규정 > 제2조\n본문"
    assert display_text([], "본문") == "본문" and display_text(None, "본문") == "본문"


def test_prompt_numbers_pieces_with_path():
    rows = [{"title": "휴가규정", "heading_path": ["휴가규정", "제2조(연차)"], "content": "연차 15일"},
            {"title": "여비규정", "heading_path": None, "content": "출장비"}]
    m = build_messages("연차 며칠?", rows)
    assert m[0] == {"role": "system", "content": SYSTEM} and NOT_FOUND in SYSTEM
    assert "[조각 1] (문서: 휴가규정)\n휴가규정 > 제2조(연차)\n연차 15일" in m[1]["content"]
    assert "[조각 2] (문서: 여비규정)\n출장비" in m[1]["content"] and m[1]["content"].endswith("[질문]\n연차 며칠?")


@need_tok
def test_chunk_parsed_uses_team_chunker():
    from knowledge.ingestion.chunkers import chunk_document
    from knowledge.rag.step2_chunk import chunk_parsed
    pieces, raw = chunk_parsed(PARSED), chunk_document(PARSED)
    assert len(pieces) == len(raw) >= 1
    assert [p.index for p in pieces] == list(range(len(pieces)))
    for p, c in zip(pieces, raw):
        assert p.heading[0] == "휴가규정" and p.content == c["content"] and p.embed_text == c["embed_text"]
    assert any("연 15일" in p.content for p in pieces)
    assert all(p.tokens <= 512 for p in pieces)


@need_tok
def test_no_elements_gives_no_pieces():
    from knowledge.rag.step2_chunk import chunk_parsed
    assert chunk_parsed({"file_name": "빈문서.pdf", "elements": []}) == []
