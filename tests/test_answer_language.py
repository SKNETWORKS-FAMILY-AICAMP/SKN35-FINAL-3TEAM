"""답에 일본어·중국어가 섞이면 답 검사가 걸러낸다."""

import pytest

from harness.answer_check import check_answer, drop_foreign_sentences
from harness.runner import AgentRunner

# 2026-12-03 실제로 나온 답
MIXED = ('검색 결과가 없습니다. "영업비밀시험"이라는 키워드로 드라이브에서 파일을 찾을 수ませんでした.\n'
         "- 검색어를 확인해보세요.")


def check(answer, question="드라이브에서 영업비밀시험 검색해줘", sources=()):
    return check_answer(answer, sources=list(sources), grounded=False, wrote=False, question=question)


def test_japanese_in_the_answer_is_caught_and_the_sentence_is_dropped():
    verdict = check(MIXED)
    assert not verdict.ok and verdict.foreign == {"ませんでした"}
    assert "한국어로만" in verdict.nudge() and "툴" not in verdict.nudge()
    assert drop_foreign_sentences(MIXED, verdict.foreign) == "검색 결과가 없습니다.\n- 검색어를 확인해보세요."
    assert AgentRunner._fallback(MIXED, verdict, None).startswith("검색 결과가 없습니다.")
    assert "ませ" not in AgentRunner._fallback(MIXED, verdict, None)
    only = check("見つかりません")
    assert AgentRunner._fallback("見つかりません", only, None) == "답을 한국어로 만들지 못했습니다. 다시 요청해 주세요."


def test_chinese_phrase_is_caught():
    assert check("파일을 找不到 상태입니다.").foreign == {"找不到"}


@pytest.mark.parametrize("answer,question,sources", [
    ("회의 자료·보고서・요약을 찾았습니다. 甲 과 美 금리 표기입니다.", "자료 찾아줘", ()),
    ("안녕하세요는 こんにちは 입니다.", "안녕하세요를 일본어로 번역해줘", ()),
    ("파일 이름은 議事録 입니다.", "파일 이름 알려줘", ('{"name": "議事録"}',)),
    ("요청하신 会議 라는 말은 회의라는 뜻입니다.", "会議 가 무슨 뜻이야", ()),
])
def test_expected_foreign_text_is_allowed(answer, question, sources):
    assert check(answer, question, sources).ok
