"""플래너 하네스 (harness/planner.py · plan_runner.py · steps.py)."""

from __future__ import annotations

import json

import pytest

from contracts.harness import Message, ToolSpec
from contracts.permission import Decision, Principal
from harness import create_harness
from harness.grounding import DEFAULT_RULES
from harness.market_grounding import CLARIFY_DATE
from harness.planner import Plan, PlanStep, check_plan, parse_plan
from tests.fakes import FakeRegistry, FakeTool, FixedApprover, MemoryAudit, ScriptedChecker, ScriptedLLM
from tests.harness.test_attachment_grounding import prepare
from tests.api.test_uploads import HEADERS, setup  # noqa: F401  (fixture)
from tests.tools.test_market_tools import KIM as MARKET_KIM, bridge, market_db, market_tools, service  # noqa: F401  (fixtures)
from tools.registry import SimpleToolRegistry

KIM = Principal("E1001")
LOANS = json.dumps({"as_of": "2026-11-23", "total": 6, "counts": {"만기 경과": 1, "7일 이내": 2, "8~30일": 3},
                    "items": [{"customer": "홍*동", "maturity_date": "2026-11-18"}]}, ensure_ascii=False)
EMPTY = '{"query": "휴가", "matches": []}'
FOUND = '{"query": "연차", "matches": [{"title": "인사규정", "location": "제12조(연차)", "preview": "연차는 15일"}]}'


@pytest.fixture(autouse=True)
def answer_log(tmp_path, monkeypatch):
    monkeypatch.setenv("ANSWER_CHECK_LOG_PATH", str(tmp_path / "answer_checks.jsonl"))


def tool(name, output="ok", effect="read", log=None):
    fake = FakeTool(name, output=output, log=log)
    fake.spec = ToolSpec(name=name, description=f"fake {name}", effect=effect)
    return fake


def spec(name, effect="read"):
    return ToolSpec(name=name, description=name, effect=effect)


def plan_reply(*tools):
    return {"content": json.dumps({"steps": [{"tool": t, "goal": f"{t} 단계"} for t in tools]})}


def harness(script, tools, max_turns=6, checker=None):
    llm = ScriptedLLM(script)
    return create_harness(llm=llm, tools=FakeRegistry(tools), checker=checker or ScriptedChecker({}),
                          approver=FixedApprover(True), audit=MemoryAudit(), max_turns=max_turns,
                          lookup_rules=DEFAULT_RULES, planner=True), llm


# ── 계획 읽기·검사 ────────────────────────────────────────

def test_parse_plan_reads_json_inside_text_and_rejects_garbage():
    text = '계획입니다\n```json\n{"steps": [{"tool": "search_doc", "goal": "찾기"}, "fill_document"]}\n```'
    assert [s.tool for s in parse_plan(text)] == ["search_doc", "fill_document"]
    assert parse_plan("모르겠어요") is None and parse_plan('{"answer": 1}') is None
    assert parse_plan('{"steps": []}') == []


def check(tools, question, specs, history=None):
    return check_plan(Plan([PlanStep(t) for t in tools]), question, specs, DEFAULT_RULES, limit=6, history=history)


def test_check_plan_drops_unknown_duplicate_and_unrequested_write_steps():
    specs = [spec("loans_maturing"), spec("send_maturity_alert", "write")]
    plan = check(["loans_maturing", "loans_maturing", "nope", "send_maturity_alert"], "만기 대출 몇 건이야?", specs)
    assert plan.tools == ["loans_maturing"] and len(plan.notes) == 3


def test_check_plan_adds_missing_lookup_from_rules():
    specs = [spec("search_doc"), spec("get_doc_chunk")]
    plan = check([], "연차 규정 알려줘", specs)
    assert plan.tools == ["search_doc"] and plan.steps[0].added_by == "rule"


def test_check_plan_puts_required_steps_first():
    specs = [spec(n) for n in ("search_report_templates", "get_report_template", "market_snapshot")] + [
        spec("save_morning_report", "write")]
    plan = check(["save_morning_report"], "2026-11-18 금리·환율 리포트 만들어줘", specs)
    assert plan.tools == ["search_report_templates", "get_report_template", "market_snapshot", "save_morning_report"]
    assert {s.added_by for s in plan.steps[:3]} == {"requires"}
    # 조회만 물으면 저장 단계는 빠진다
    assert check(["market_snapshot", "save_morning_report"], "2026-11-18 환율 조회", specs).tools == ["market_snapshot"]
    # 리포트를 만들어 달라는데 계획에 저장이 없으면 넣는다
    assert check(["market_snapshot"], "금리·환율 리포트 만들어줘", specs).tools[-1] == "save_morning_report"
    assert check(["market_snapshot"], "오늘 아침 리포트 좀 줘", specs).tools[-1] == "save_morning_report"
    # 리포트를 원하지 않는다는 말 (2026-12-10 라우팅 평가 M08: '보여줘'의 '줘'를 리포트 요청으로 봤다)
    for question in ("환율만 보여줘, 리포트는 필요 없어", "리포트 말고 환율 알려줘", "환율만 보여줘"):
        assert check(["market_snapshot", "save_morning_report"], question, specs).tools == ["market_snapshot"], question


def test_notice_mail_is_sent_only_after_the_list_was_shown():
    specs = [spec("prepare_maturity_notices"), spec("send_maturity_notice", "send")]
    first = check(["prepare_maturity_notices", "send_maturity_notice"], "7일 이내 만기 고객에게 안내 메일 보내 줘", specs)
    assert first.tools == ["prepare_maturity_notices"]
    # 목록을 본 뒤의 발송 요청: 같은 조건으로 다시 준비하고 보낸다 (플래너가 발송 단계를 빠뜨려도)
    both = ["prepare_maturity_notices", "send_maturity_notice"]
    assert check(["send_maturity_notice"], "응 보내 줘", specs).tools == both
    assert check([], "홍*동 고객에게만 보내 줘", specs).tools == both
    assert check([], "네", specs).tools == both
    assert check([], "초안만 보내 줘", specs).tools == []


def test_follow_up_send_needs_the_list_shown_in_the_previous_answer():
    """2026-12-10 라우팅 평가 E03: 만기와 상관없는 메일 발송에 안내문 준비·발송을 붙였다."""
    from contracts.harness import LLMToolCall

    specs = [spec("prepare_maturity_notices"), spec("send_maturity_notice", "send"), spec("send_mail", "send")]
    shown = [Message("user", "7일 이내 만기 고객에게 안내 메일 보내 줘"),
             Message("assistant", "", tool_calls=(LLMToolCall("c1", "prepare_maturity_notices", {"days": 7}),)),
             Message("tool", "{}", tool_call_id="c1"), Message("assistant", "이대로 보낼까요?")]
    both = ["prepare_maturity_notices", "send_maturity_notice"]
    assert check([], "응 보내 줘", specs, shown).tools == both
    assert check(["send_mail"], "박종원 팀장님께 회의 자료 확인 부탁드린다고 메일 보내줘", specs, []).tools == ["send_mail"]
    assert check([], "보내 줘", specs, [Message("user", "안녕"), Message("assistant", "안녕하세요")]).tools == []


async def test_notice_send_binds_only_after_a_shown_list_and_picks_named_customers():
    from contracts.harness import LLMToolCall, Message
    from harness.steps import Calls, Finish, StepContext, bind_prepare_maturity_notices, bind_send_maturity_notice

    shown = [Message("user", "7일 이내 만기 고객에게 안내 메일 보내 줘"),
             Message("assistant", "", tool_calls=(LLMToolCall("c1", "prepare_maturity_notices", {"days": 7}),)),
             Message("tool", "{}", tool_call_id="c1"), Message("assistant", "이대로 보낼까요?")]
    notices = {"notices": [{"loan_id": "L-1", "customer": "홍*동"}, {"loan_id": "L-3", "customer": "김*지"}]}

    def ctx(question, history):
        c = StepContext(question, None, {}, later=["send_maturity_notice"], history=history)
        c.results["prepare_maturity_notices"] = notices
        return c

    assert (await bind_prepare_maturity_notices(ctx("보내 줘", shown))).arguments == {"days": 7}
    assert (await bind_send_maturity_notice(ctx("홍*동 고객에게만 보내 줘", shown))).arguments == [{"loan_id": "L-1"}]
    assert (await bind_send_maturity_notice(ctx("홍*동 빼고 보내 줘", shown))).arguments == [{"loan_id": "L-3"}]
    assert isinstance(await bind_send_maturity_notice(ctx("응", shown)), Calls)
    # 바로 앞 답에서 목록을 보여 주지 않았으면 보내지 않는다
    assert isinstance(await bind_send_maturity_notice(ctx("보내 줘", [])), Finish)
    later = [*shown, Message("user", "고마워"), Message("assistant", "네")]
    assert isinstance(await bind_send_maturity_notice(ctx("보내 줘", later)), Finish)


def test_notice_list_is_written_by_code_not_the_model():
    from harness.steps import notice_list_text

    text = notice_list_text({"days": 7, "notices": [
        {"loan_id": "L-1", "customer": "홍*동", "maturity_date": "2026-11-18", "subject": "[대출 만기 안내] 가계일반자금대출 만기일 안내"}],
        "already": [{"customer": "(주)한빛정밀", "maturity_date": "2026-11-26", "status": "이미 발송함", "at": "2026-11-24"}],
        "skipped": []})
    assert "고객님" not in text and "아직 보내지 않았습니다" in text
    assert "- 홍*동 · 가계일반자금대출 · 만기 2026-11-18" in text and "(주)한빛정밀" in text and "L-1" not in text


def test_mail_send_step_only_for_send_requests_not_drafts():
    specs = [spec("search_doc"), spec("send_mail", "send")]
    assert check(["send_mail"], "팀장님께 보낼 휴가 신청 메일 초안 작성해 줘", specs).tools == []
    assert check(["send_mail"], "휴가 신청 메일 작성해 줘", specs).tools == []  # 보내 달라는 말이 없음
    assert check(["send_mail"], "박종원 팀장에게 회의 일정 메일 보내 줘", specs).tools == ["send_mail"]
    assert check([], "박종원 팀장에게 회의 일정 메일 보내 줘", specs).tools == ["send_mail"]  # 플래너가 빠뜨려도 넣음


DIRECTORY = [{"user_id": "E1002", "name": "박종원", "email": "park@example.com"},
             {"user_id": "E2001", "name": "나치훈", "email": "na@example.com"}]


class MailTool:
    def __init__(self):
        self.spec = ToolSpec("send_mail", "메일 보내기", effect="send", display_name="메일 보내기")
        self.calls = []

    async def run(self, call):
        from contracts.harness import ToolResult

        self.calls.append(call)
        return ToolResult(call.call_id, True, json.dumps({"status": "simulated"}))


def mail_runner(script, directory=DIRECTORY, approve=True):
    mail = MailTool()
    llm = ScriptedLLM(script)

    async def recipients(principal):
        return directory

    runner = create_harness(llm=llm, tools=FakeRegistry([mail]), checker=ScriptedChecker({"send_mail": Decision.ASK}),
                            approver=FixedApprover(approve), audit=MemoryAudit(), max_turns=6,
                            lookup_rules=DEFAULT_RULES, planner=True, mail_recipients=recipients)
    return runner, llm, mail


async def test_mail_recipient_comes_from_directory_not_from_the_model():
    runner, llm, mail = mail_runner([
        plan_reply("send_mail"),
        {"tool_calls": [{"id": "m1", "name": "send_mail", "arguments": {
            "to": ["someone@evil.example"], "cc": ["x@evil.example"], "subject": "회의 일정", "body": "내일 10시 회의입니다."}}]},
    ])
    result = await runner.run("박종원 팀장에게 내일 10시 회의 일정 메일 보내 줘", KIM, "s")
    sent = mail.calls[0].arguments
    assert sent["to"] == ["park@example.com"] and sent["cc"] == [] and sent["subject"] == "회의 일정"
    assert "박종원" in llm.calls[1][0][-1].content  # 단계 안내에 받는 사람을 알려 줌
    assert result.final_message.content.startswith("시험 발송 모드라 실제 메일은")


async def test_mail_without_named_recipient_is_not_sent_and_draft_is_answered():
    runner, llm, mail = mail_runner([
        plan_reply("send_mail"),
        {"content": "제목: 휴가 신청\n\n12월 1일 연차를 신청합니다."},
    ])
    result = await runner.run("휴가 신청 메일 보내 줘", KIM, "s")
    assert not mail.calls and len(llm.calls) == 2
    text = result.final_message.content
    assert text.startswith("제목: 휴가 신청") and "받는 사람을 찾지 못해 보내지 않았습니다" in text


async def test_mail_to_ambiguous_name_is_not_sent():
    twins = [*DIRECTORY, {"user_id": "E3001", "name": "박종원", "email": "park2@example.com"}]
    runner, _, mail = mail_runner([plan_reply("send_mail"), {"content": "제목: 회의\n\n회의 안내입니다."}], directory=twins)
    result = await runner.run("박종원에게 회의 메일 보내 줘", KIM, "s")
    assert not mail.calls and "여러 명" in result.final_message.content


async def test_rejected_mail_approval_stops_without_sending():
    runner, _, mail = mail_runner([
        plan_reply("send_mail"),
        {"tool_calls": [{"id": "m1", "name": "send_mail", "arguments": {"to": [], "subject": "회의", "body": "안내"}}]},
    ], approve=False)
    result = await runner.run("나치훈 대리에게 회의 메일 보내 줘", KIM, "s")
    assert result.stop_reason == "denied" and not mail.calls


async def test_mail_draft_request_writes_a_draft_without_sending():
    log = []
    runner, llm = harness([plan_reply("send_mail"), {"content": "제목: 휴가 신청\n\n팀장님, 12월 1일 연차를 신청합니다."}],
                          [tool("send_mail", '{"status": "sent"}', "send", log)])
    result = await runner.run("팀장님께 보낼 휴가 신청 메일 초안 써 줘", KIM, "s")
    assert not log and result.final_message.content.startswith("제목: 휴가 신청")
    assert llm.calls[1][1] == []  # 답 쓰기에는 발송 도구를 주지 않는다


# ── 규정 안내 ─────────────────────────────────────────────

async def test_regulation_runs_planned_search_with_only_that_tool_then_answers_without_tools():
    log = []
    runner, llm = harness([
        plan_reply("search_doc"),
        {"tool_calls": [{"id": "s1", "name": "search_doc", "arguments": {"query": "연차"}}]},
        {"content": "연차는 15일입니다.\n근거: 인사규정 제12조(연차)"},
    ], [tool("search_doc", FOUND, log=log)])   # 원문 열람 툴이 없는 에이전트: 근거 번호 답(원문 필요) 대신 일반 답
    result = await runner.run("연차 규정 알려줘", KIM, "s")
    assert log == ["search_doc"] and result.stop_reason == "completed"
    assert [t.name for t in llm.calls[1][1]] == ["search_doc"]  # 단계에는 그 툴 하나만
    assert llm.calls[2][1] == []  # 답 쓰기에는 툴을 주지 않는다
    assert result.final_message.content.startswith("연차는 15일") and result.llm_calls == 3


async def test_unreadable_plan_falls_back_to_rules_and_empty_search_retries_once():
    log = []
    runner, llm = harness([
        {"content": "음... 계획을 못 쓰겠어요"},  # JSON 아님 → 규칙으로 계획
        {"content": "검색 안 할래요"},  # 단계에서도 툴을 안 부름 → 규칙의 인자(질문 핵심 단어)로
    ], [tool("search_doc", EMPTY, log=log)])
    result = await runner.run("휴가 규정 알려줘", KIM, "s")
    assert log == ["search_doc", "search_doc"]  # 0건이라 검색어를 바꿔 한 번 더
    queries = [m.tool_calls[0].arguments["query"] for m in result.messages if m.tool_calls]
    assert len(set(queries)) == 2
    assert result.final_message.content == "등록된 규정에서 근거를 찾지 못했습니다." and len(llm.calls) == 2


# ── 만기 대출 정리표 ───────────────────────────────────────

async def test_maturity_report_steps_use_rule_arguments_when_model_skips_the_tool():
    log = []
    runner, llm = harness([
        plan_reply("loans_maturing", "fill_document"),
        # 만기 조회 인자(days)는 업무 설정(config/domains/loans.yaml)대로 코드가 질문에서 뽑는다 (LLM 호출 없음)
        {"content": "정리표는 곧 만들겠습니다."},  # 문서 단계에서 툴을 안 부름
        {"content": "30일 이내 만기 대출 6건으로 정리표를 만들었습니다. 화면의 PDF·DOCX 버튼으로 받으세요."},
    ], [tool("loans_maturing", LOANS, log=log), tool("fill_document", '{"created": true}', "write", log)])
    result = await runner.run("30일 이내 만기 대출 정리표 만들어줘", KIM, "s")
    assert log == ["loans_maturing", "fill_document"]
    looked = [m for m in result.messages if m.tool_calls][0].tool_calls[0]
    assert looked.arguments == {"days": 30}
    made = [m for m in result.messages if m.tool_calls][-1].tool_calls[0]
    assert made.arguments == {"form_id": "maturity-report", "params": {"days": 30}}
    assert [t.name for t in llm.calls[1][1]] == ["fill_document"]
    assert "6건" in result.final_message.content


async def test_denied_step_stops_the_plan_with_server_text():
    log = []
    runner, llm = harness([
        plan_reply("loans_maturing", "fill_document"),
        {"tool_calls": [{"id": "f1", "name": "fill_document", "arguments": {"form_id": "maturity-report"}}]},
    ], [tool("loans_maturing", LOANS, log=log), tool("fill_document", "", "write", log)],
        checker=ScriptedChecker({"fill_document": Decision.DENY}))
    result = await runner.run("만기 대출 정리표 만들어줘", KIM, "s")
    assert result.stop_reason == "denied" and log == ["loans_maturing"] and len(llm.calls) == 2


# ── 금리·환율 리포트 (실제 시장 툴) ─────────────────────────

def market_harness(script, service, bridge, names=None, **options):  # noqa: F811
    llm = ScriptedLLM(script)
    tools = market_tools(service, bridge, *([names] if names else []))
    return create_harness(llm=llm, tools=SimpleToolRegistry(tools), checker=ScriptedChecker({}),
                          approver=FixedApprover(True), audit=MemoryAudit(), max_turns=6, planner=True, **options), llm


async def test_market_report_plan_fills_template_snapshot_and_save_from_results(service, bridge):  # noqa: F811
    runner, llm = market_harness([
        plan_reply("market_snapshot", "save_morning_report"),
        {"content": "USD는 1,338.80원입니다. 기준금리는 3.00%입니다."},  # 요약
    ], service, bridge)
    result = await runner.run("2026-11-18 금리·환율 리포트 만들어줘", MARKET_KIM, "s")
    called = [m.tool_calls[0].tool_name for m in result.messages if m.tool_calls]
    assert called == ["market_snapshot", "search_report_templates", "get_report_template", "save_morning_report"]
    saved = json.loads(result.messages[-2].content)
    assert result.final_message.content == saved["text"] and "1,338.80" in saved["text"]
    assert len(llm.calls) == 2  # 계획 + 요약 (인자는 모두 코드가 앞 단계 결과에서 채움)


async def test_market_lookup_only_answers_the_asked_item_from_the_bundle(service, bridge):  # noqa: F811
    """조회만 물으면 서버 표 전체가 아니라 물은 항목으로 답한다 (항목은 질문에서 코드가 고른다, 숫자는 조회 결과와 대조)."""
    runner, llm = market_harness([plan_reply("market_snapshot"), {"content": "2026-11-18 달러 환율은 1,338.80원입니다."}],
                                 service, bridge, lookup_rules=DEFAULT_RULES)
    result = await runner.run("2026-11-18 달러 환율 얼마야?", MARKET_KIM, "s")
    looked = json.loads(next(m.content for m in result.messages if m.role == "tool"))
    assert looked["kind"] == "data_bundle" and [i["key"] for i in looked["items"]] == ["USD"]
    assert result.final_message.content.endswith("2026-11-18 달러 환율은 1,338.80원입니다.") and len(llm.calls) == 2


async def test_market_answer_with_unknown_numbers_falls_back_to_the_bundle_table(service, bridge):  # noqa: F811
    wrong = {"content": "달러 환율은 1,400.00원입니다."}
    runner, _ = market_harness([plan_reply("market_snapshot"), wrong, wrong], service, bridge, lookup_rules=DEFAULT_RULES)
    result = await runner.run("2026-11-18 달러 환율 얼마야?", MARKET_KIM, "s")
    assert "1,400" not in result.final_message.content and "1,338.80" in result.final_message.content
    assert "답 문장을 조회 결과와 맞춰 확인하지 못해" in result.final_message.content


@pytest.mark.parametrize("question,expected", [
    ("12월 5일 금리 환율 리포트 만들어서 보여줘", {"base_date": "2026-12-05"}),  # 연도 없으면 올해 (12/08 사용자 신고)
    ("12/5 환율 조회", {"base_date": "2026-12-05"}),
    ("2026년 12월 5일 리포트", {"base_date": "2026-12-05"}),
    ("2026.12.05 리포트", {"base_date": "2026-12-05"}),
    ("12월 25일 환율", {"base_date": "2025-12-25"}),  # 올해로 치면 미래 → 작년
    ("어제 환율", {"base_date": "2026-12-07"}),
    ("2월 30일 환율", None),  # 없는 날짜는 되묻는다
    ("지난주 금요일 리포트", None),
    ("금리·환율 리포트 만들어줘", {}),  # 날짜 없음 → 오늘
    ("USD 1/100엔 단위 설명", {}),
])
def test_market_date_is_read_from_question(question, expected):
    from datetime import date
    from harness.market_grounding import base_date_args
    assert base_date_args(question, date(2026, 12, 8)) == expected


async def test_market_month_day_report_uses_that_date(service, bridge):  # noqa: F811
    runner, _ = market_harness([plan_reply("market_snapshot", "save_morning_report"), {"content": ""}], service, bridge)
    result = await runner.run("11월 18일 금리 환율 리포트 만들어서 보여줘", MARKET_KIM, "s")
    snapshot = json.loads(next(m.content for m in result.messages if m.role == "tool" and '"snapshot_id"' in m.content))
    assert snapshot["as_of"] == "2026-11-18"


async def test_market_relative_date_is_asked_not_guessed(service, bridge):  # noqa: F811
    runner, _ = market_harness([plan_reply("market_snapshot", "save_morning_report")], service, bridge)
    result = await runner.run("지난주 금요일 금리·환율 리포트 만들어줘", MARKET_KIM, "s")
    assert result.final_message.content == CLARIFY_DATE
    assert not any(m.tool_calls for m in result.messages)


# ── 첨부 문서 ─────────────────────────────────────────────

def test_check_plan_reads_attachment_first_only_when_it_is_referred_to():
    specs = [spec("parse_doc"), spec("search_doc")]
    old = [{"file_id": "f1", "filename": "규정.hwpx", "new": False}]
    assert check(["parse_doc"], "안녕", specs).tools == []  # 첨부가 없으면 읽을 것도 없다
    plan = check_plan(Plan([PlanStep("search_doc")]), "이 문서 내용이 내규에 맞아?", specs, DEFAULT_RULES, limit=6, files=old)
    assert plan.tools == ["parse_doc", "search_doc"]
    later = check_plan(Plan([]), "오늘 날씨 어때", specs, DEFAULT_RULES, limit=6, files=old)
    assert later.tools == []  # 지난 턴의 첨부를 가리키지 않으면 읽지 않는다
    new = [{**old[0], "new": True}]
    assert check_plan(Plan([]), "핵심만 알려줘", specs, DEFAULT_RULES, limit=6, files=new).tools == ["parse_doc"]


def test_attachment_does_not_replace_corporate_search_when_rules_are_asked():
    specs = [spec("parse_doc"), spec("search_doc")]
    new = [{"file_id": "f1", "filename": "신청서.pdf", "new": True}]
    compare = check_plan(Plan([]), "첨부한 신청서가 우리 서류 보완 규정에 맞는지 봐 줘", specs, DEFAULT_RULES, limit=6, files=new)
    assert compare.tools == ["parse_doc", "search_doc"]
    only = check_plan(Plan([]), "이 문서에서 보완 기한 며칠이야?", specs, DEFAULT_RULES, limit=6, files=new)
    assert only.tools == ["parse_doc"]
    # 첨부를 가리키지 않는 규정 질문: 플래너가 지난 첨부를 읽겠다고 해도 사내 검색은 한다
    old = [{**new[0], "new": False}]
    rule = check_plan(Plan([PlanStep("parse_doc")]), "서류 반려 사유는 어떻게 적어?", specs, DEFAULT_RULES, limit=6, files=old)
    assert rule.tools == ["parse_doc", "search_doc"]


async def test_slow_planner_falls_back_to_rules(monkeypatch):
    import asyncio

    import harness.planner as planner

    class Slow(ScriptedLLM):
        async def chat(self, messages, tools):
            if not self.calls:
                self.calls.append((messages, tools))
                await asyncio.sleep(1)
            return await super().chat(messages, tools)

    monkeypatch.setattr(planner, "PLANNER_TIMEOUT", 0.01)
    log = []
    llm = Slow([{}, {"tool_calls": [{"id": "s1", "name": "search_doc", "arguments": {"query": "연차"}}]},
                {"content": "연차는 15일입니다.\n근거: 인사규정 제12조(연차)"}])
    runner = create_harness(llm=llm, tools=FakeRegistry([tool("search_doc", FOUND, log=log)]), checker=ScriptedChecker({}),
                            approver=FixedApprover(True), audit=MemoryAudit(), max_turns=6, lookup_rules=DEFAULT_RULES,
                            planner=True)
    result = await runner.run("연차 규정 알려줘", KIM, "s")
    assert log == ["search_doc"] and result.final_message.content.startswith("연차는 15일")


async def ask(setup, script, content):  # noqa: F811
    svc, item, client, searched = await prepare(setup, script)
    svc.use_planner = True
    (await svc.tools.get("search_doc")).spec = spec("search_doc")  # 가짜 툴 기본값(write) 대신 실제처럼 조회
    async with client:
        body = (await client.post("/api/chat/messages", headers=HEADERS,
                                  json={"content": content, "file_ids": [item["file_id"]]})).json()
    return svc, body, searched


async def test_attachment_question_is_planned_read_by_server_then_answered_without_tools(setup):  # noqa: F811
    svc, body, searched = await ask(setup, [
        plan_reply("parse_doc"),
        {"content": "보존 기간은 7년입니다. 근거: 규정.hwpx 제2조"},
    ], "첨부 문서의 보존 기간은?")
    assert "7년" in body["message"] and [e["tool_name"] for e in body["tool_events"]] == ["parse_doc"]
    assert svc.llm.calls[1][1] == [] and len(svc.llm.calls) == 2  # 파일·인자는 서버가 정해 단계 LLM 호출 없음
    assert "규정.hwpx" in svc.llm.calls[0][0][1].content  # 플래너는 첨부 파일 이름을 본다
    assert not searched


async def test_attachment_plus_corporate_search_runs_both_steps(setup):  # noqa: F811
    svc, body, searched = await ask(setup, [
        plan_reply("parse_doc", "search_doc"),
        {"tool_calls": [{"id": "s1", "name": "search_doc", "arguments": {"query": "보존 기간"}}]},
        {"content": "첨부 문서의 보존 기간은 7년입니다."},
    ], "첨부 문서의 보존 기간이 사내 규정과 같은지 찾아 줘")
    assert [e["tool_name"] for e in body["tool_events"]] == ["parse_doc", "search_doc"] and searched == ["search_doc"]
    assert "7년" in body["message"]


class PagedParser:
    """첫 읽기에는 답이 없고 남은 부분이 있다고 알려 주는 첨부 파서."""

    def __init__(self):
        self.spec = ToolSpec("parse_doc", "첨부 읽기", effect="read")
        self.offsets = []

    async def run(self, call):
        from contracts.harness import ToolResult

        offset = call.arguments.get("offset", 0)
        self.offsets.append(offset)
        first = offset == 0
        payload = {"file_id": call.arguments["file_id"],
                   "text": "1. 일반 사항\n사내 업무 자료를 관리한다." if first else "제2조(보존 기간) 서류 보존 기간은 7년이다.",
                   "read_status": {"document_complete": False, "has_more": first, "next_offset": 3 if first else None}}
        return ToolResult(call.call_id, True, json.dumps(payload, ensure_ascii=False))


async def test_attachment_answer_reads_the_rest_once_when_the_first_part_lacks_evidence():
    parser = PagedParser()
    llm = ScriptedLLM([plan_reply("parse_doc"), {"content": "보존 기간은 7년입니다."}, {"content": "보존 기간은 7년입니다."}])
    runner = create_harness(llm=llm, tools=FakeRegistry([parser]), checker=ScriptedChecker({}), approver=FixedApprover(True),
                            audit=MemoryAudit(), max_turns=6, lookup_rules=DEFAULT_RULES, planner=True)
    result = await runner.run("첨부 문서의 보존 기간은?", KIM, "s",
                              attachments=[{"file_id": "f1", "filename": "규정.pdf", "new": True}])
    assert parser.offsets == [0, 3]  # 첫 답이 근거 검사에 걸려 남은 부분을 이어 읽음
    assert result.final_message.content == "보존 기간은 7년입니다." and len(llm.calls) == 3


# ── 규정 모드 (dy UC-1 수정) ───────────────────────────────

def regulation_runner(script, rows=None):
    from tests.harness.test_regulation_evidence import ROW, DocTool

    search = DocTool("search_doc", [ROW] if rows is None else rows)
    reader = DocTool("get_doc_chunk", [ROW] if rows is None else rows)
    llm = ScriptedLLM(list(script))
    runner = create_harness(llm=llm, tools=FakeRegistry([search, reader]), checker=ScriptedChecker({}),
                            approver=FixedApprover(True), audit=MemoryAudit(), max_turns=6, lookup_rules=DEFAULT_RULES,
                            planner=True, regulation_mode=True)
    return runner, llm, search, reader


async def test_planned_regulation_answer_is_a_verified_quote():
    from tests.harness.test_regulation_evidence import TEXT, selection

    written = {"content": "보유기간이 지난 개인신용정보는 지체 없이 삭제해야 합니다. [1]"}
    runner, llm, search, reader = regulation_runner([plan_reply("search_doc"), selection(answer="무제한 보관 가능"), written])
    result = await runner.run("개인신용정보 삭제 규정", KIM, "s")
    text = result.final_message.content
    assert text.startswith(written["content"]) and TEXT in text and "무제한" not in text  # 답 + 근거 각주(원문)
    assert search.calls[0].arguments == {"query": "개인신용정보 삭제 규정"}  # 검색어는 코드가 정함
    assert len(reader.calls) == 2 and len(llm.calls) == 3  # 원문 읽기 + 고른 인용 재확인 / 계획 + 인용 선택 + 답 쓰기


async def test_planned_regulation_without_relevant_evidence_says_unavailable():
    from harness.regulation import UNAVAILABLE
    from tests.harness.test_regulation_evidence import ROW

    low = [{**ROW, "title": "예금규정", "preview": "예금의 이자를 지급한다.", "text": "예금의 이자를 지급한다.", "score": .18}]
    insufficient = {"content": '{"status":"insufficient_evidence","evidence":[]}'}
    runner, llm, search, reader = regulation_runner([plan_reply("search_doc", "get_doc_chunk"), insufficient], rows=low)
    result = await runner.run("추심 연락 일주일에 몇 번?", KIM, "s")
    assert result.final_message.content == UNAVAILABLE
    # 점수 하한이 없어 엉뚱한 후보도 읽지만, 모델이 근거 없음을 고르면 고정 문구 (계획 + 선택 = 모델 2번)
    assert len(reader.calls) == 1 and len(llm.calls) == 2


async def test_planned_regulation_rejects_free_form_answer():
    from harness.regulation import UNAVAILABLE

    runner, _, _, _ = regulation_runner([plan_reply("search_doc"), {"content": "보유기간이 지나도 보관할 수 있습니다."}])
    result = await runner.run("개인신용정보 삭제 규정", KIM, "s")
    assert result.final_message.content == UNAVAILABLE


async def test_unusable_attachment_answer_becomes_real_excerpt(setup):  # noqa: F811
    _, body, _ = await ask(setup, [{"content": "계획 없음"}] + [{"content": "보존 기간은 5년입니다."}] * 2,
                           "첨부 문서의 보존 기간은?")
    assert "7년" in body["message"] and "발췌" in body["message"] and "5년" not in body["message"]


async def test_plan_and_quote_choice_use_fixed_temperature(monkeypatch):
    """계획·근거 고르기는 temperature 0 (LLM_PLAN_TEMPERATURE 기본값)."""
    from tests.fakes import OptionLLM
    from tests.harness.test_regulation_evidence import ROW, DocTool, selection

    monkeypatch.delenv("LLM_PLAN_TEMPERATURE", raising=False)
    written = {"content": "보유기간이 지나면 지체 없이 삭제합니다. [1]"}
    llm = OptionLLM(ScriptedLLM([plan_reply("search_doc"), selection(), written]))
    runner = create_harness(llm=llm, tools=FakeRegistry([DocTool("search_doc", [ROW]), DocTool("get_doc_chunk", [ROW])]),
                            checker=ScriptedChecker({}), approver=FixedApprover(True), audit=MemoryAudit(), max_turns=6,
                            lookup_rules=DEFAULT_RULES, planner=True, regulation_mode=True)
    result = await runner.run("개인신용정보 삭제 규정", KIM, "s")
    assert result.final_message.content.startswith(written["content"])
    assert llm.options == [{"temperature": 0.0}] * 3  # 계획 + 인용 선택 + 근거로 답 쓰기


async def test_answer_writing_keeps_server_temperature(monkeypatch):
    """답을 쓰는 호출은 temperature 를 주지 않는다 (서버 기본값)."""
    from tests.fakes import OptionLLM

    monkeypatch.delenv("LLM_PLAN_TEMPERATURE", raising=False)
    call = {"tool_calls": [{"id": "c1", "name": "lookup", "arguments": {}}]}
    llm = OptionLLM(ScriptedLLM([plan_reply("lookup"), call, {"content": "조회 결과는 ok 입니다."}]))
    runner = create_harness(llm=llm, tools=FakeRegistry([tool("lookup")]), checker=ScriptedChecker({}),
                            approver=FixedApprover(True), audit=MemoryAudit(), max_turns=6,
                            lookup_rules=DEFAULT_RULES, planner=True)
    await runner.run("lookup 해줘", KIM, "s")
    assert llm.options == [{"temperature": 0.0}, {}, {}]  # 계획만 0, 툴 인자 정하기·답 쓰기는 서버 기본값


async def test_doc_only_plan_without_regulation_mode_answers_with_citations():
    """규정 모드가 아니어도(질문에 '규정'이 없어도) 사내 문서만 찾는 계획이면 근거 번호를 단 답으로 답한다."""
    from harness.regulation import split_citations
    from tests.harness.test_regulation_evidence import ROW, TEXT, WRITTEN, DocTool, selection

    search, reader = DocTool("search_doc", [ROW]), DocTool("get_doc_chunk", [ROW])
    llm = ScriptedLLM([plan_reply("search_doc", "get_doc_chunk"), selection(), WRITTEN])
    runner = create_harness(llm=llm, tools=FakeRegistry([search, reader]), checker=ScriptedChecker({}),
                            approver=FixedApprover(True), audit=MemoryAudit(), max_turns=6, lookup_rules=DEFAULT_RULES,
                            planner=True)
    result = await runner.run("보유기간 지난 신용정보는 어떻게 처리해?", KIM, "s")
    body, cited = split_citations(result.final_message.content)
    assert body == WRITTEN["content"] and cited[0].quote == TEXT
    assert search.calls[0].arguments == {"query": "보유기간 지난 신용정보는 어떻게 처리해?"}


async def test_doc_only_followup_adds_plan_goal_to_the_question():
    from tests.harness.test_regulation_evidence import ROW, WRITTEN, DocTool, selection

    search, reader = DocTool("search_doc", [ROW]), DocTool("get_doc_chunk", [ROW])
    plan = {"content": json.dumps({"steps": [{"tool": "search_doc", "goal": "개인신용정보 삭제 예외 규정 찾기"}]})}
    llm = ScriptedLLM([plan, selection(), WRITTEN])
    runner = create_harness(llm=llm, tools=FakeRegistry([search, reader]), checker=ScriptedChecker({}),
                            approver=FixedApprover(True), audit=MemoryAudit(), max_turns=6, lookup_rules=DEFAULT_RULES,
                            planner=True)
    history = [Message("user", "개인신용정보 삭제 규정 알려줘"), Message("assistant", "보유기간이 지나면 삭제합니다. [1]")]
    await runner.run("그럼 예외는?", KIM, "s", history)
    assert "개인신용정보 삭제 예외 규정 찾기" in search.calls[0].arguments["query"]
    assert "앞 대화를 반영한 질문: 개인신용정보 삭제 예외 규정 찾기" in llm.calls[2][0][1].content


# ── 이어지는 질문 (2026-12-09): 처음부터 규정 모드인 에이전트도 앞 대화를 반영한 질문으로 찾고 고른다 ──

FOLLOW_HISTORY = [Message("user", "당좌예금 개설할 때 어떤 서류 받아?"), Message("assistant", "실명확인증표를 받습니다. [1]")]


def regulation_harness(script, rows=None):
    from tests.harness.test_regulation_evidence import ROW, DocTool

    search, reader = DocTool("search_doc", [ROW] if rows is None else rows), DocTool("get_doc_chunk", [ROW])
    llm = ScriptedLLM(script)
    runner = create_harness(llm=llm, tools=FakeRegistry([search, reader]), checker=ScriptedChecker({}),
                            approver=FixedApprover(True), audit=MemoryAudit(), max_turns=6, lookup_rules=DEFAULT_RULES,
                            planner=True, regulation_mode=True)
    return runner, llm, search


def plan_with_question(question):
    return {"content": json.dumps({"question": question, "steps": [{"tool": "search_doc", "goal": "규정 찾기"}]},
                                  ensure_ascii=False)}


async def test_regulation_followup_searches_and_selects_with_rewritten_question():
    from tests.harness.test_regulation_evidence import WRITTEN, selection

    runner, llm, search = regulation_harness([plan_with_question("가계당좌예금 개설할 때 받는 서류"), selection(), WRITTEN])
    await runner.run("가계당좌는?", KIM, "s", FOLLOW_HISTORY)
    assert search.calls[0].arguments == {"query": "가계당좌예금 개설할 때 받는 서류"}   # 원문이 아니라 다시 쓴 질문으로
    assert "앞 대화를 반영한 질문: 가계당좌예금 개설할 때 받는 서류" in llm.calls[1][0][1].content   # 근거 고르기
    assert "앞 대화를 반영한 질문" in llm.calls[2][0][1].content                                   # 답 쓰기


async def test_regulation_first_question_still_searches_with_the_question_itself():
    from tests.harness.test_regulation_evidence import WRITTEN, selection

    runner, llm, search = regulation_harness([plan_with_question("다른 말로 바꾼 질문"), selection(), WRITTEN])
    await runner.run("당좌예금 개설할 때 어떤 서류 받아?", KIM, "s")
    assert search.calls[0].arguments == {"query": "당좌예금 개설할 때 어떤 서류 받아?"}   # 앞 대화가 없으면 그대로
    assert "앞 대화를 반영한" not in llm.calls[1][0][1].content


async def test_regulation_followup_retries_with_original_question_when_nothing_found():
    from tests.harness.test_regulation_evidence import ROW, DocTool, WRITTEN, selection

    class EmptyFirst(DocTool):
        async def run(self, call):
            rows, self.rows = self.rows, ([] if not self.calls else self.rows)
            try:
                return await super().run(call)
            finally:
                self.rows = rows

    runner, llm, _ = regulation_harness([plan_with_question("가계당좌예금 개설할 때 받는 서류"), selection(), WRITTEN])
    search = EmptyFirst("search_doc", [ROW])
    runner.tools = FakeRegistry([search, DocTool("get_doc_chunk", [ROW])])
    await runner.run("가계당좌는?", KIM, "s", FOLLOW_HISTORY)
    assert [c.arguments["query"] for c in search.calls] == ["가계당좌예금 개설할 때 받는 서류", "가계당좌는?"]


async def test_regulation_followup_without_planner_joins_previous_question():
    from tests.harness.test_regulation_evidence import ROW, DocTool, WRITTEN, selection

    search, reader = DocTool("search_doc", [ROW]), DocTool("get_doc_chunk", [ROW])
    llm = ScriptedLLM([selection(), WRITTEN])
    runner = create_harness(llm=llm, tools=FakeRegistry([search, reader]), checker=ScriptedChecker({}),
                            approver=FixedApprover(True), audit=MemoryAudit(), max_turns=6, lookup_rules=DEFAULT_RULES,
                            planner=False, regulation_mode=True)
    result = await runner.run("가계당좌는?", KIM, "s", FOLLOW_HISTORY)
    assert search.calls[0].arguments == {"query": "당좌예금 개설할 때 어떤 서류 받아? 가계당좌는?"}
    assert result.llm_calls == 2   # 이어 붙이기는 LLM 을 쓰지 않는다 (근거 고르기 + 답 쓰기)


def test_followup_query_rules():
    from harness.regulation import followup_query

    prev = [Message("system", "역할"), *FOLLOW_HISTORY]
    assert followup_query("가계당좌는?", []) == "가계당좌는?"                                         # 앞 대화 없음
    assert followup_query("가계당좌는?", prev, "가계당좌예금 개설 서류") == "가계당좌예금 개설 서류"
    assert followup_query("가계당좌는?", prev, "가계당좌는?") == "당좌예금 개설할 때 어떤 서류 받아? 가계당좌는?"  # 베낌
    assert followup_query("가계당좌는?", prev, "당좌예금 개설 서류") == "당좌예금 개설 서류 가계당좌"   # 빠진 낱말 붙임
    assert followup_query("그럼 예외는?", prev, "", "당좌예금 개설 서류 예외 찾기") == "당좌예금 개설 서류 예외 찾기"
    long_new = "외화예금 해지할 때 환율은 어느 시점 기준으로 적용해?"
    assert followup_query(long_new, prev) == long_new          # 길고 지시어 없는 새 질문은 이어 붙이지 않는다
    assert followup_query(long_new, prev, long_new) == long_new  # 플래너가 그대로 두면 그대로


# ── 첨부 표 계산 (2026-12-10) ──────────────────────────────

TABLE = "| 계정과목 | 7월 | 8월 | 9월 |\n| 이자수익 | 1250000000 | 1310000000 | 1285000000 |"


def test_attachment_calculation_question_gets_a_calculate_step():
    specs = [spec("parse_doc"), spec("calculate")]
    files = [{"file_id": "f1.xlsx", "filename": "결산.xlsx", "new": True}]
    plan = check_plan(Plan([PlanStep("parse_doc")]), "3분기 이자수익 합계 얼마야?", specs, DEFAULT_RULES, limit=6, files=files)
    assert plan.tools == ["parse_doc", "calculate"]
    plain = check_plan(Plan([PlanStep("parse_doc")]), "첨부 요약해 줘", specs, DEFAULT_RULES, limit=6, files=files)
    assert plain.tools == ["parse_doc"]  # 계산을 묻지 않으면 넣지 않는다
    no_tool = check_plan(Plan([PlanStep("parse_doc")]), "이자수익 합계?", [spec("parse_doc")], DEFAULT_RULES, limit=6,
                         files=files)
    assert no_tool.tools == ["parse_doc"]  # 에이전트에 계산 도구가 없으면 넣지 않는다


def test_calculation_numbers_must_come_from_evidence():
    from harness.steps import check_calculate

    args = {"expressions": [{"label": "합계", "expression": "1250000000 + 1310000000 + 1285000000"},
                            {"label": "지어냄", "expression": "1250000000 + 999"},
                            {"label": "증가율", "expression": "(1310000000 - 1250000000) / 1250000000 * 100"}]}
    kept, dropped = check_calculate(args, [TABLE, "합계 알려줘"])
    assert [e["label"] for e in kept["expressions"]] == ["합계", "증가율"] and dropped == ["1250000000 + 999"]
    assert check_calculate({"expressions": [{"label": "x", "expression": "5 * 7"}]}, [TABLE]) == (None, ["5 * 7"])
    rate = check_calculate({"expressions": [{"label": "세금", "expression": "1250000000 * 22%"}]}, [TABLE, "세율 22%로"])
    assert rate[0] is not None  # 직원이 질문에 준 숫자는 쓸 수 있다


class TableParser:
    def __init__(self):
        self.spec = ToolSpec("parse_doc", "첨부 읽기", effect="read")
        self.calls = []

    async def run(self, call):
        from contracts.harness import ToolResult

        self.calls.append(call.arguments)
        payload = {"file_id": call.arguments["file_id"], "text": TABLE,
                   "read_status": {"document_complete": True, "has_more": False, "next_offset": None}}
        return ToolResult(call.call_id, True, json.dumps(payload, ensure_ascii=False))


async def test_attachment_total_is_computed_by_the_tool_and_passes_the_evidence_check():
    from tools.calculate import CalculateTool

    parser = TableParser()
    calc = {"tool_calls": [{"id": "c1", "name": "calculate", "arguments": {"expressions": [
        {"label": "3분기 이자수익 합계", "expression": "1250000000 + 1310000000 + 1285000000"}]}}]}
    answer = {"content": "3분기 이자수익 합계는 3,845,000,000원입니다 (1,250,000,000 + 1,310,000,000 = 2,560,000,000 에 1,285,000,000 더함)."}
    llm = ScriptedLLM([plan_reply("parse_doc"), calc, answer])
    runner = create_harness(llm=llm, tools=FakeRegistry([parser, CalculateTool()]), checker=ScriptedChecker({}),
                            approver=FixedApprover(True), audit=MemoryAudit(), max_turns=6, lookup_rules=DEFAULT_RULES,
                            planner=True)
    result = await runner.run("3분기 이자수익 합계 얼마야?", KIM, "s",
                              attachments=[{"file_id": "f1.xlsx", "filename": "결산.xlsx", "new": True}])
    assert result.final_message.content == answer["content"]  # 계산 결과·중간값이 근거로 인정됨
    assert parser.calls[0]["query"] == ""  # 표 파일은 질문 낱말로 거르지 않고 앞에서부터 읽는다


async def test_made_up_calculation_is_not_run_and_answer_falls_back_to_excerpt():
    from tools.calculate import CalculateTool

    calc = {"tool_calls": [{"id": "c1", "name": "calculate", "arguments": {"expressions": [
        {"label": "합계", "expression": "1250000000 + 777"}]}}]}
    guess = {"content": "합계는 1,250,000,777원입니다."}
    llm = ScriptedLLM([plan_reply("parse_doc"), calc, guess, guess])
    runner = create_harness(llm=llm, tools=FakeRegistry([TableParser(), CalculateTool()]), checker=ScriptedChecker({}),
                            approver=FixedApprover(True), audit=MemoryAudit(), max_turns=6, lookup_rules=DEFAULT_RULES,
                            planner=True)
    result = await runner.run("이자수익 합계?", KIM, "s",
                              attachments=[{"file_id": "f1.xlsx", "filename": "결산.xlsx", "new": True}])
    assert "1,250,000,777" not in result.final_message.content and "발췌" in result.final_message.content
    assert not any(m.role == "tool" and "results" in m.content for m in result.messages)  # 계산은 실행되지 않음


def test_terse_business_question_with_empty_plan_gets_a_document_search():
    specs = [spec("search_doc"), spec("get_doc_chunk")]
    for question in ("당좌 개설 서류?", "연차 며칠?", "외화송금 한도"):
        assert check([], question, specs).tools == ["search_doc"], question
    for question in ("회의 연기 메일 초안 좀", "LTV가 뭐야?", "안녕하세요", "휴가 신청 메일 써줘"):
        assert check([], question, specs).tools == [], question
    assert check([], "당좌 개설 서류?", [spec("get_doc_chunk")]).tools == []  # 검색 도구가 없으면 넣지 않는다
