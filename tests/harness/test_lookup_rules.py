"""조회 규칙 목록(harness/grounding.py)과 최종 답 검사(harness/answer_check.py)."""

from __future__ import annotations

import json
import re

import pytest

from contracts.harness import ToolSpec
from contracts.permission import Principal
from harness import create_harness
from harness.answer_check import check_answer, drop_sentences_with, false_completion, unknown_answer_numbers
from harness.domains import lookup_for
from harness.grounding import DEFAULT_RULES, RequireSearch
from tests.fakes import FakeRegistry, FakeTool, FixedApprover, MemoryAudit, ScriptedChecker, ScriptedLLM


def body(result):
    """기준일 줄(조회 결과에 as_of 가 있으면 서버가 답 맨 앞에 붙인다)을 뺀 답."""
    return re.sub(r"^기준일: [^\n]*\n\n", "", result.final_message.content)

KIM = Principal("E1001")
LOANS = json.dumps({"as_of": "2026-11-23", "total": 6, "counts": {"만기 경과": 1, "7일 이내": 2, "8~30일": 3},
                    "items": [{"customer": "홍*동", "maturity_date": "2026-11-18"}]}, ensure_ascii=False)
EMPTY = '{"query": "휴가", "matches": []}'
FOUND = '{"query": "휴가", "matches": [{"title": "인사규정", "location": "제12조(연차)", "preview": "연차는 15일"}]}'


@pytest.fixture(autouse=True)
def answer_log(tmp_path, monkeypatch):
    monkeypatch.setenv("ANSWER_CHECK_LOG_PATH", str(tmp_path / "answer_checks.jsonl"))
    return tmp_path / "answer_checks.jsonl"


def tool(name, output="ok", effect="read", log=None):
    fake = FakeTool(name, output=output, log=log)
    fake.spec = ToolSpec(name=name, description=f"fake {name}", effect=effect)
    return fake


def harness(script, tools, max_turns=6):
    llm = ScriptedLLM(script)
    return create_harness(llm=llm, tools=FakeRegistry(tools), checker=ScriptedChecker({}), approver=FixedApprover(True),
                          audit=MemoryAudit(), max_turns=max_turns, lookup_rules=DEFAULT_RULES), llm


def test_rules_pick_the_right_lookup():
    loans, market, docs = lookup_for("loans_maturing"), lookup_for("market_snapshot"), RequireSearch()
    assert loans.needed("7일 안에 만기되는 대출 몇 건이야?", "") and loans.arguments("7일 안에 만기 대출") == {"days": 7}
    assert loans.arguments("만기 대출 알려줘") == {"days": 30} and loans.arguments("200일 만기 대출") == {"days": 90}
    assert not loans.needed("만기 연장 규정은 어떻게 돼?", "")  # 규정 질문은 문서 검색 규칙
    assert market.needed("오늘 원달러 환율 얼마야?", "") and not market.needed("기준금리란 뭐야?", "")
    assert market.arguments("2026-11-18 환율") == {"base_date": "2026-11-18", "codes": ["USD", "JPY", "EUR", "CNY"]}
    assert market.arguments("달러 환율") == {"codes": ["USD"]} and market.arguments("금리·환율") == {
        "codes": ["USD", "JPY", "EUR", "CNY", "BASE_RATE"]}
    assert docs.needed("연차 규정 알려줘", "") and docs.retry_arguments("연차 휴가 규정 알려줘", {"연차 휴가"}) == {"query": "연차"}


def test_rules_skip_rate_words_and_writing_requests():
    """2026-12-10 라우팅 평가: '기준금리'의 '기준'(M03), 만기 안내 문구를 써 달라는 글 쓰기(L07)."""
    loans, notices, docs = lookup_for("loans_maturing"), lookup_for("prepare_maturity_notices"), RequireSearch()
    for question in ("한국은행 기준금리 몇 %야?", "기준환율 알려줘", "기준일이 언제야?"):
        assert not docs.needed(question, ""), question
    assert docs.needed("출장비 지급 기준 알려줘", "") and docs.needed("대손충당금 적립 기준은?", "")
    for question in ("만기 다가온 고객한테 보낼 안내 문구 예시 하나 써줘", "만기 연장 안내 문안 다듬어 줘"):
        assert not loans.needed(question, "") and not notices.needed(question, ""), question
    # 보내 달라는 말이 있으면 실제 발송 요청이다
    assert notices.needed("7일 이내 만기 고객에게 안내 메일 써서 보내 줘", "")
    assert loans.needed("30일 이내 만기 대출 고객 알려줘", "")


async def test_loan_answer_without_lookup_is_dropped_and_lookup_forced():
    log = []
    runner, llm = harness([
        {"content": "만기 대출은 12건입니다."},  # 조회 없이 지어낸 답
        {"content": "조회 안 할래요"},  # 조회 툴만 줬는데도 안 부름 → 하네스가 직접 부른다
        {"content": "30일 안에 만기되는 대출은 6건입니다. 만기 경과 1건(홍*동, 11.18)을 먼저 보세요."},
    ], [tool("loans_maturing", LOANS, log=log), tool("send_maturity_alert", effect="write")])
    result = await runner.run("만기 대출 몇 건이야?", KIM, "s")
    assert log == ["loans_maturing"] and "6건" in result.final_message.content
    forced = next(m for m in result.messages if m.tool_calls)
    assert forced.tool_calls[0].arguments == {"days": 30}
    assert all("12건" not in m.content for m in result.messages)
    assert [t.name for t in llm.calls[1][1]] == ["loans_maturing"]


async def test_wrong_number_after_lookup_is_rewritten_then_dropped(answer_log):
    runner, llm = harness([
        {"tool_calls": [{"id": "l1", "name": "loans_maturing", "arguments": {"days": 30}}]},
        {"content": "총 47건입니다. 홍*동 고객을 먼저 보세요."},
        {"content": "총 47건입니다. 홍*동 고객을 먼저 보세요."},  # 다시 써도 같은 숫자
    ], [tool("loans_maturing", LOANS)])
    result = await runner.run("만기 대출 정리해줘", KIM, "s")
    assert body(result) == "홍*동 고객을 먼저 보세요."  # 틀린 숫자가 든 문장만 뺀다
    assert "조회 결과에 없는 숫자: 47" in llm.calls[2][0][-1].content
    logged = [json.loads(line) for line in answer_log.read_text(encoding="utf-8").splitlines()]
    assert len(logged) == 2 and logged[0]["problems"] == ["조회 결과에 없는 숫자: 47"]


async def test_false_send_claim_gets_a_second_chance_to_really_send():
    log = []
    runner, llm = harness([
        {"tool_calls": [{"id": "p1", "name": "prepare_maturity_notices", "arguments": {"days": 7}}]},
        {"content": "L-1002 고객에게 메일을 보냈습니다."},  # 보내지 않고 보냈다고 함
        {"tool_calls": [{"id": "s1", "name": "send_maturity_notice", "arguments": {"loan_id": "L-1002"}}]},
        {"content": "L-1002 고객에게 메일을 보냈습니다."},
    ], [tool("prepare_maturity_notices", LOANS, log=log), tool("send_maturity_notice", '{"sent": true}', "send", log)])
    result = await runner.run("L-1002 보내줘", KIM, "s")
    assert log == ["prepare_maturity_notices", "send_maturity_notice"]
    assert body(result) == "L-1002 고객에게 메일을 보냈습니다."
    assert "실제로 실행하지 않은 작업" in llm.calls[2][0][-1].content


async def test_false_send_claim_twice_becomes_fixed_text():
    runner, _ = harness([{"content": "메일을 보냈습니다."}, {"content": "메일을 보냈습니다."}],
                        [tool("send_maturity_notice", effect="send")])
    result = await runner.run("L-1002 보내줘", KIM, "s")
    assert result.final_message.content.startswith("요청한 작업을 실제로 실행하지 못했습니다")


async def test_empty_search_is_retried_once_then_fixed_text():
    log = []
    runner, _ = harness([
        {"tool_calls": [{"id": "s1", "name": "search_doc", "arguments": {"query": "연차 휴가"}}]},
        {"content": "규정에 없습니다."},
        {"content": "규정에 없습니다."},
    ], [tool("search_doc", EMPTY, log=log)])
    result = await runner.run("연차 휴가 규정 알려줘", KIM, "s")
    assert log == ["search_doc", "search_doc"]
    research = [m for m in result.messages if m.tool_calls][-1].tool_calls[0]
    assert research.call_id.startswith("research_") and research.arguments == {"query": "연차"}
    assert result.final_message.content == "등록된 규정에서 근거를 찾지 못했습니다."


async def test_made_up_article_is_not_shown():
    runner, _ = harness([
        {"tool_calls": [{"id": "s1", "name": "search_doc", "arguments": {"query": "연차"}}]},
        {"content": "연차는 15일입니다.\n근거: 인사규정 제99조"},
        {"content": "연차는 15일입니다.\n근거: 인사규정 제99조"},
    ], [tool("search_doc", FOUND)])
    result = await runner.run("연차 규정 알려줘", KIM, "s")
    assert result.final_message.content == "등록된 규정에서 근거를 찾지 못했습니다."


async def test_grounded_answer_passes_untouched():
    runner, llm = harness([
        {"tool_calls": [{"id": "s1", "name": "search_doc", "arguments": {"query": "연차"}}]},
        {"content": "1. 연차는 15일입니다. [1]\n근거: 인사규정 제12조"},
    ], [tool("search_doc", FOUND)])
    result = await runner.run("연차 규정 알려줘", KIM, "s")
    assert result.final_message.content.startswith("1. 연차는 15일") and len(llm.calls) == 2


def test_answer_check_pieces():
    assert unknown_answer_numbers("1. 홍*동(11.18) 6건 [2]", [LOANS]) == set()
    assert unknown_answer_numbers("12월 3일 만기", [LOANS]) == {"12"}
    assert drop_sentences_with("6건입니다. 47건이 급합니다.\n확인하세요.", {"47"}) == "6건입니다. 확인하세요."
    assert false_completion("알림함으로 보냈습니다.", False) and not false_completion("알림함으로 보냈습니다.", True)
    assert not false_completion("메일은 보내지 않았습니다.", False) and not false_completion("회의록을 정리했습니다.", False)
    assert check_answer("만기 12건", sources=[LOANS], grounded=False, wrote=False).ok  # 조회 안 한 답은 숫자를 보지 않는다


async def test_notice_agent_is_forced_to_prepare_when_it_only_talks():
    """UC-05 에이전트에는 loans_maturing 이 없다. 말로만 답하면 안내문 준비 툴로 조회를 강제한다 (실측 실패 사례)."""
    log = []
    runner, llm = harness([
        {"content": "7일 안에 만기되는 고객의 안내 메일을 준비해드릴게요. 이대로 보낼까요?"},
        {"tool_calls": [{"id": "p1", "name": "prepare_maturity_notices", "arguments": {"days": 7}}]},
        {"content": "안내 메일 3건을 준비했습니다. 이대로 보낼까요?"},
    ], [tool("prepare_maturity_notices", LOANS, log=log), tool("send_maturity_notice", effect="send")])
    result = await runner.run("7일 안에 만기되는 고객 안내 메일 준비해줘", KIM, "s")
    assert log == ["prepare_maturity_notices"] and body(result).startswith("안내 메일 3건")
    assert [t.name for t in llm.calls[1][1]] == ["prepare_maturity_notices"]
    assert "prepare_maturity_notices 툴만" in llm.calls[1][0][-1].content


async def test_notice_request_is_not_finished_by_a_plain_loan_lookup():
    """실측: 커스텀 에이전트가 만기 대출 조회만 하고 '준비해 드리겠습니다'로 끝냄 → 안내문 준비를 강제한다."""
    log = []
    runner, llm = harness([
        {"tool_calls": [{"id": "l1", "name": "loans_maturing", "arguments": {"days": 7}}]},
        {"content": "7일 이내 만기 고객의 안내문을 준비해 드리겠습니다."},
        {"content": "알겠습니다."},  # 준비 툴만 줬는데도 안 부름 → 하네스가 직접
        {"content": "안내 메일 3건을 준비했습니다. 이대로 보낼까요?"},
    ], [tool("loans_maturing", LOANS, log=log), tool("prepare_maturity_notices", LOANS, log=log),
        tool("send_maturity_notice", effect="send")])
    result = await runner.run("7일 안에 만기되는 고객 안내 메일 준비해줘", KIM, "s")
    assert log == ["loans_maturing", "prepare_maturity_notices"]
    forced = [m for m in result.messages if m.tool_calls][-1].tool_calls[0]
    assert forced.call_id.startswith("forced_") and forced.arguments == {"days": 7}
    assert body(result).startswith("안내 메일 3건")


def test_notice_rule_only_for_notice_requests():

    rule = lookup_for("prepare_maturity_notices")
    assert rule.needed("만기 고객에게 안내 메일 보내줘", "") and rule.arguments("만기 고객 안내 준비") == {"days": 7}
    assert not rule.needed("만기 대출 몇 건이야?", "") and not rule.needed("만기 안내 규정은 어떻게 돼?", "")


async def test_report_request_is_not_finished_by_a_plain_loan_lookup():
    """실측: 커스텀 에이전트가 만기 대출 조회만 하고 'PDF/워드 문서로 제공합니다'로 끝냄 → fill_document 강제."""
    log = []
    runner, _ = harness([
        {"tool_calls": [{"id": "l1", "name": "loans_maturing", "arguments": {"days": 30}}]},
        {"content": "30일 이내 만기 대출 6건을 정리해 PDF/워드 문서로 제공합니다."},
        {"content": "그렇게 하겠습니다."},
        {"content": "정리표를 만들었습니다. 화면의 PDF·DOCX 버튼으로 받으세요."},
    ], [tool("loans_maturing", LOANS, log=log), tool("fill_document", '{"created": true}', "write", log)])
    result = await runner.run("30일 이내 만기 대출 정리표 만들어줘", KIM, "s")
    assert log == ["loans_maturing", "fill_document"]
    forced = [m for m in result.messages if m.tool_calls][-1].tool_calls[0]
    assert forced.arguments == {"form_id": "maturity-report", "params": {"days": 30}}
    assert body(result).startswith("정리표를 만들었습니다")


def test_draft_drops_rules_the_user_did_not_ask_for():
    from services.agent_draft import drop_invented_rules

    prompt = ("내 담당 대출을 조회합니다. 만기 경과 대출은 포함하지 않습니다. 요약문이 없으면 알림을 보내지 않습니다. "
              "알림함으로 보냅니다. 그 일은 아직 할 수 없다고 안내한다")
    assert drop_invented_rules(prompt, "만기 대출을 알림함으로 보내줘") == "내 담당 대출을 조회합니다. 알림함으로 보냅니다."
    assert "포함하지 않습니다" in drop_invented_rules(prompt, "만기 경과 건은 빼고 보내줘")
