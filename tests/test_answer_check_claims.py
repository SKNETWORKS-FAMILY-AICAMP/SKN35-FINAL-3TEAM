"""완료 주장 검사: 쓰기·발송 툴이 성공하지 않았는데 보냈다고 하는 답."""

import pytest

from harness.answer_check import false_completion


@pytest.mark.parametrize("answer", [
    "성공: 메일 발송 준비 완료 (시스템에서 자동 발송)",
    "메일 전송 완료",
    "고객에게 보냈습니다.",
])
def test_send_claims_without_a_send_are_caught(answer):
    assert false_completion(answer, wrote=False)
    assert not false_completion(answer, wrote=True)


# 메일 내용을 설명하는 답("이 메일은 어제 발송되었습니다")은 완료 주장으로 보지 않는다
@pytest.mark.parametrize("answer", ["이대로 보낼까요?", "아직 보내지 않았습니다.", "메일을 보내지 못했습니다.",
                                    "이 메일은 어제 발송되었습니다."])
def test_questions_and_not_sent_are_fine(answer):
    assert not false_completion(answer, wrote=False)


def test_rejection_reply_does_not_dump_json_results():
    """2026-11-25: 승인 거절 안내의 '완료된 작업'에 안내문 준비 결과(고객 이메일·본문 JSON)가 그대로 나왔다."""
    import json

    from contracts.harness import Denial
    from harness.denial import DoneTool, template_reply

    prepared = json.dumps({"notices": [{"loan_id": "L-1", "customer": "홍*동", "to": ["a@example.com"], "body": "고객님"}]})
    text = template_reply(Denial("c1", "send_maturity_notice", "rejected", "승인 거절", "만기 안내 메일 보내기"),
                          [DoneTool("만기 안내문 준비", prepared, "prepare_maturity_notices")])
    assert "보낼 고객 1명 확인" in text and "a@example.com" not in text and "{" not in text


# 2026-12-03 QA E1: 조회 없이 쓴 메일 초안에 지어낸 근거 줄, 엉뚱한 '내일' 날짜, 영문이 섞인 낱말이 나왔다
from datetime import date  # noqa: E402

from harness.answer_check import check_answer, date_problems, drop_citation_lines  # noqa: E402

TODAY = date(2026, 12, 3)   # 목요일
DRAFT = ("박종원 팀장님께 내일(10월 25일) 10시에 진행될 회의에 대해 안내드립니다.\n"
         "- 회의 주제: [메eting 주제 입력]\n\n근거: 영업점 서류 처리 공통 지침 제2절 1항")


def test_ungrounded_draft_with_made_up_citation_date_and_mixed_script_is_caught():
    verdict = check_answer(DRAFT, sources=[], grounded=False, wrote=False, question="박종원 팀장에게 내일 10시 회의 일정 메일 보내 줘",
                           today=TODAY)
    assert verdict.stray and "내일(10월 25일" in "".join(verdict.dates) and "메eting" in verdict.foreign
    assert "2026-12-04(금)" in " ".join(verdict.problems())


def test_citation_line_is_dropped_but_the_draft_is_kept():
    assert drop_citation_lines(DRAFT).endswith("[메eting 주제 입력]")


@pytest.mark.parametrize("answer", ["내일(12월 4일) 10시 회의", "오늘 2026-12-03 기준", "12월 4일(금) 회의", "모레인 12월 5일",
                                    "근거: 검색 결과 없음", "오늘은 3.5% 입니다"])
def test_correct_dates_and_empty_citations_pass(answer):
    assert check_answer(answer, sources=[], grounded=False, wrote=False, today=TODAY).ok


def test_wrong_weekday_is_caught_but_dates_copied_from_sources_are_not():
    assert date_problems("12월 4일(목) 회의", today=TODAY)
    assert not date_problems("12월 4일(목) 회의", today=TODAY, sources=["회의: 12월 4일(목) 회의"])
