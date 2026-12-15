# -*- coding: utf-8 -*-
"""knowledge.rag 단계별 확인. 청킹은 KURE-v3 토크나이저가 있어야 해서(EMBEDDING_MODEL_PATH) 없으면 건너뛴다."""
import os
from pathlib import Path

import pytest
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[4] / ".env", override=False)

from knowledge.rag.step3_title import search_text, title_of  # noqa: E402
from knowledge.rag.step8_prompt import NOT_FOUND, SYSTEM, build_messages  # noqa: E402

need_tok = pytest.mark.skipif(not os.environ.get("EMBEDDING_MODEL_PATH"), reason="EMBEDDING_MODEL_PATH 없음")

DOC = "# 휴가규정\n\n제1조(목적) 이 규정은 휴가에 관한 사항을 정한다.\n\n제2조(연차) ① 직원은 연 15일의 연차를 받는다.\n② 사용하지 않은 연차는 이월하지 않는다.\n\n" \
      "| 구분 | 일수 |\n|---|---|\n| 결혼 | 5 |\n| 출산 | 10 |\n\n부칙\n이 규정은 2026년 1월 1일부터 시행한다.\n"


def test_title_and_search_text():
    assert title_of(DOC) == "휴가규정"
    assert title_of("<p>12. 3.</p>\n그림 1\n**외국환 규정**") == "외국환 규정"
    assert search_text("휴가규정", "조각") == "휴가규정\n조각"
    assert search_text("", "조각") == "조각"


def test_prompt_numbers_pieces():
    rows = [{"title": "휴가규정", "content": "연차 15일"}, {"title": "여비규정", "content": "출장비"}]
    m = build_messages("연차 며칠?", rows)
    assert m[0] == {"role": "system", "content": SYSTEM} and NOT_FOUND in SYSTEM
    assert "[조각 1] (문서: 휴가규정)\n연차 15일" in m[1]["content"]
    assert "[조각 2] (문서: 여비규정)" in m[1]["content"] and m[1]["content"].endswith("[질문]\n연차 며칠?")


@need_tok
def test_chunks_keep_every_character_and_limit():
    from knowledge.rag.step2_chunk import chunk_text
    long_doc = DOC + "".join(f"\n제{n}조(조항{n}) " + "가나다라마바사 아자차카타파하. " * 40 + "\n" for n in range(3, 30))
    pieces = chunk_text(long_doc)
    assert all(p.tokens <= 512 + 3 for p in pieces)                       # 한 글자가 여러 토큰이면 경계에서 최대 3 넘음
    assert all(long_doc[p.start:p.end] == p.text for p in pieces)        # 조각 = 원문 구간 그대로
    assert all(a.end <= b.start for a, b in zip(pieces, pieces[1:]))     # 겹침 없음
    assert [p.index for p in pieces] == list(range(len(pieces)))


@need_tok
def test_short_doc_is_one_piece():
    from knowledge.rag.step2_chunk import chunk_text
    pieces = chunk_text(DOC)
    assert len(pieces) == 1 and pieces[0].text == DOC
