"""UC-01: 근거 부족·없는 규정·권한 밖 문서·질문/과거 기록에 의한 근거 오염 회귀 테스트."""
import json

import pytest

from contracts.harness import Message, ToolResult, ToolSpec
from contracts.permission import Principal
from harness import create_harness
from harness.grounding import DEFAULT_RULES
from harness.regulation import (UNAVAILABLE, Evidence, candidates, regulation_request, selected_quotes, split_units)
from tests.fakes import FakeRegistry, ScriptedLLM, ScriptedChecker, FixedApprover, MemoryAudit

USER = Principal("E2001", ("member",), {"dept_id": 20, "security_grade": 2})
TEXT = "개인신용정보는 보유기간이 경과한 경우 지체 없이 삭제하여야 한다."
ROW = {"chunk_id": "101", "doc_id": "1", "title": "개인신용정보관리규정", "location": "제12조(삭제)",
       "preview": TEXT, "text": TEXT, "is_truncated": False, "score": .8}


class DocTool:
    def __init__(self, name, rows, *, blocked=False, revoke=False, changed=None):
        self.spec = ToolSpec(name, "문서 도구", effect="read")
        self.rows, self.blocked, self.revoke, self.changed = rows, blocked, revoke, changed
        self.calls = []

    async def run(self, call):
        self.calls.append(call)
        if self.spec.name == "search_doc":
            data = {"matches": self.rows}
        else:
            if self.blocked or self.revoke and len(self.calls) > 1:
                return ToolResult(call.call_id, False, "문단을 찾을 수 없습니다.")
            data = next((r for r in self.rows if r["chunk_id"] == call.arguments["chunk_id"]), {})
            if self.changed and len(self.calls) > 1:
                data = {**data, "text": self.changed}
        return ToolResult(call.call_id, True, json.dumps(data, ensure_ascii=False))


def selection(*units, **extra):
    """LLM 의 답: 고른 조각 번호만 (기본: 문단 101 의 첫 조각)."""
    return {"content": json.dumps({"status": "supported", "evidence": list(units or ["101#1"]), **extra}, ensure_ascii=False)}


def legacy(quote, ident="101"):
    """예전 형식: LLM 이 문장을 직접 적어 낸 답. 이제는 채택하지 않는다."""
    return {"content": json.dumps({"status": "supported", "evidence": [{"chunk_id": ident, "quote": quote}]}, ensure_ascii=False)}


def runner(script=(), rows=None, *, read=True, blocked=False, revoke=False, changed=None, policy=None, turns=6):
    search = DocTool("search_doc", [ROW] if rows is None else rows)
    reader = DocTool("get_doc_chunk", [ROW] if rows is None else rows, blocked=blocked, revoke=revoke, changed=changed)
    llm, audit, checker = ScriptedLLM(list(script)), MemoryAudit(), ScriptedChecker(policy or {})
    harness = create_harness(llm=llm, tools=FakeRegistry([search, *([reader] if read else [])]), checker=checker,
                             approver=FixedApprover(False), audit=audit, max_turns=turns,
                             lookup_rules=DEFAULT_RULES, regulation_mode=True)
    return harness, llm, search, reader, audit


def test_server_enables_mode_for_existing_regulation_agents_and_frequency_questions():
    assert regulation_request("추심 연락 일주일에 몇 번?", names={"search_doc", "get_doc_chunk"})
    assert regulation_request("삭제 사유 알려줘", names={"search_doc", "get_doc_chunk"}, custom=True)
    # 규정 안내 템플릿에 계산 도구가 붙어도 문서 전용 에이전트로 본다
    assert regulation_request("삭제 사유 알려줘", names={"search_doc", "get_doc_chunk", "parse_doc", "calculate"}, custom=True)
    assert regulation_request("규정 알려줘", names=set(), custom=True, role="규정 안내")
    assert not regulation_request("안녕하세요", names={"search_doc"}, custom=True)
    assert not regulation_request("이 글 요약해줘", names={"parse_doc"}, custom=True)
    assert not regulation_request("오늘부터 5영업일 뒤", names={"search_doc", "today"}, custom=True)
    assert not regulation_request("기준금리란 무엇인가요?", names={"market_snapshot"})
    assert not regulation_request("오늘 기준 7일 이내 만기 대출", names={"loans_maturing", "search_doc"})


INSUFFICIENT = {"content": '{"status":"insufficient_evidence","evidence":[]}'}
WRITTEN = {"content": "보유기간이 지난 개인신용정보는 지체 없이 삭제해야 합니다. [1]"}   # 근거로 쓴 답


async def test_uc01_5_cannot_answer_contact_frequency_without_accessible_evidence():
    h, llm, search, _, audit = runner(rows=[])
    result = await h.run("추심 연락 일주일에 몇 번?", USER, "test")
    assert result.final_message.content == UNAVAILABLE
    assert len(search.calls) == 2 and not llm.calls   # 검색어를 바꿔 다시 찾아도 0건 → 모델 없이 고정 문구
    assert all(r.executed for r in audit.records)


# 질문 낱말 검사·점수 하한은 뺐다 (11/24 측정). 엉뚱한 후보도 모델까지 가지만, 모델이 근거 없음을 고르면 고정 문구로 끝나고
# 모델이 엉뚱한 조각을 고르더라도 나가는 것은 원문 조각 그대로다 (지어낸 문장은 나갈 수 없다).
@pytest.mark.parametrize("row,question", [
    ({**ROW, "title": "예금규정", "preview": "예금의 이자를 지급한다.", "text": "예금의 이자를 지급한다.", "score": .18},
     "추심 연락 일주일에 몇 번?"),
    ({**ROW, "title": "여신규정", "preview": "은행은 건설자금 대출을 취급할 수 있다.", "text": "은행은 건설자금 대출을 취급할 수 있다.", "score": .9},
     "우주정거장 건설자금 대출 규정"),
])
async def test_unrelated_candidates_reach_the_model_but_no_evidence_means_fixed_reply(row, question):
    h, llm, _, _, _ = runner([INSUFFICIENT], rows=[row])
    result = await h.run(question, USER, "test")
    assert result.final_message.content == UNAVAILABLE and len(llm.calls) == 1


async def test_verified_quote_and_server_citation_replace_free_form_claims():
    h, llm, _, reader, _ = runner([selection(answer="무제한 보관할 수 있습니다.")])
    result = await h.run("개인신용정보 삭제 규정", USER, "test")
    assert TEXT in result.final_message.content and "제12조(삭제)" in result.final_message.content
    assert "무제한" not in result.final_message.content
    assert len(reader.calls) == 2  # 선택 전 읽기와 출력 직전 권한 재확인
    assert llm.calls[0][1] == []


@pytest.mark.parametrize("reply", [
    {"content": "찾지 못했습니다. 해당 규정 용도 범주에 포함될 수 있습니다."},
    legacy("개인신용정보는 아무 제한 없이 보유할 수 있습니다."),
    legacy(TEXT),                       # 원문과 같은 문장이라도 직접 적어 낸 것은 받지 않는다
    selection("PRIVATE-10#1"),          # 받은 적 없는 문단
    selection("101#9"),                 # 없는 조각 번호
    selection("101#1", "개인신용정보는 영구 보유한다"),  # 번호가 아닌 것이 섞임
    {"content": '{"status":"insufficient_evidence","evidence":[]}'},
])
async def test_unverified_quotes_and_plain_speculation_are_blocked(reply):
    h, _, _, _, _ = runner([reply])
    result = await h.run("개인신용정보 삭제 규정", USER, "test")
    assert result.final_message.content == UNAVAILABLE


async def test_user_and_previous_tool_text_cannot_supply_current_evidence():
    fake = "개인신용정보를 영구 보유한다."
    h, llm, _, _, _ = runner([legacy(fake)])
    result = await h.run("개인신용정보 규정. " + fake, USER, "test", history=[
        Message("tool", json.dumps({"text": fake}, ensure_ascii=False), tool_call_id="past"),
        Message("assistant", "근거: 비공개 규정 제99조")])
    assert result.final_message.content == UNAVAILABLE
    assert "비공개 규정" not in str(llm.calls[0][0])
    units = json.loads(llm.calls[0][0][-1].content)["documents"][0]["units"]
    assert [u["id"] for u in units] == ["101#1"] and all(fake not in u["text"] for u in units)


@pytest.mark.parametrize("kwargs", [{"blocked": True}, {"revoke": True}, {"changed": "해당 문단의 내용을 변경했습니다."}])
async def test_failed_or_revoked_read_never_returns_the_original_content(kwargs):
    h, _, _, _, _ = runner([selection()], **kwargs)
    result = await h.run("개인신용정보 삭제 규정", USER, "test")
    assert result.final_message.content == UNAVAILABLE
    assert TEXT not in result.final_message.content


async def test_deny_and_reject_use_existing_policy_and_approval_path():
    for decision in ("deny", "ask"):
        h, llm, _, _, audit = runner(policy={"search_doc": decision})
        result = await h.run("개인신용정보 삭제 규정", USER, "test")
        assert result.stop_reason == "denied" and not llm.calls
        assert not audit.records[0].executed


async def test_exhausted_budget_never_allows_an_unsupported_answer():
    h, llm, _, _, _ = runner(turns=0)
    assert (await h.run("규정 알려줘", USER, "test")).final_message.content == UNAVAILABLE
    assert not llm.calls


def test_similarity_and_exact_quotes_are_independent_checks():
    assert not candidates(json.dumps({"matches": [{**ROW, "score": .2}]}), "삭제 규정", .3)
    evidence = Evidence("101", "규정", "제1조", "추심 연락 횟수 제한은 없습니다라는 해석은 잘못된 것입니다.")
    # LLM 이 앞부분만 잘라 반대 뜻으로 적어 내는 것은 받지 않는다. 조각을 고르면 문장 전체가 나간다.
    assert not selected_quotes(legacy("추심 연락 횟수 제한은 없습니다")["content"], [evidence], "추심 연락 일주일에 몇 번?")
    [(_, quote)] = selected_quotes(selection("101#1")["content"], [evidence], "추심 연락 일주일에 몇 번?")
    assert quote.endswith("잘못된 것입니다.")


ARTICLE16 = ("제16조(고객확인의무)\n① 임직원은 다음 각 호의 사항을 확인하여야 한다.<개정 2025.5.22.>\n"
             "1. 계좌를 신규로 개설하는 경우: 고객의 신원을 확인\n2. 자금세탁 우려가 있는 경우: 거래자금의 원천을 확인\n"
             "② 원칙적으로 금융거래가 이루어지기 전에 고객확인을 하여야 한다.<신설 2025.5.22.>")


def test_units_follow_article_structure_and_keep_amendment_marks():
    units = split_units(ARTICLE16)
    assert units[0] == "제16조(고객확인의무)" and units[-1].endswith("<신설 2025.5.22.>") and len(units) == 5
    # 개정 표시가 붙은 항도 그대로 고를 수 있다 (예전에는 인용 끝 검사에 걸려 막혔다)
    [(_, quote)] = selected_quotes(selection("16#5")["content"], [Evidence("16", "자금세탁방지업무취급규정", "제16조", ARTICLE16)],
                                   "자금세탁방지 고객확인은 언제 해야 해?")
    assert quote == "② 원칙적으로 금융거래가 이루어지기 전에 고객확인을 하여야 한다.<신설 2025.5.22.>"


def test_picking_one_item_shows_its_list_heading_and_sibling_items():
    record = Evidence("16", "자금세탁방지업무취급규정", "제16조", ARTICLE16)
    [(_, quote)] = selected_quotes(selection("16#4")["content"], [record], "자금세탁 우려가 있으면 고객확인 때 뭘 확인해?")
    assert quote.splitlines() == split_units(ARTICLE16)[1:4]   # 머리말(①) + 1호 + 2호, ②항은 넣지 않음


async def test_api_automatically_enables_regulation_mode_for_custom_agents():
    import httpx
    from main import create_app
    from services.container import AppServices
    from services.users import UserDirectory
    from tools.registry import SimpleToolRegistry
    search, read = DocTool("search_doc", [ROW]), DocTool("get_doc_chunk", [ROW])
    svc = AppServices(llm=ScriptedLLM([selection(), WRITTEN]), tools=SimpleToolRegistry([search, read]),
                      checker=ScriptedChecker({}), approvals=FixedApprover(True), audit=MemoryAudit(),
                      users=UserDirectory({USER.user_id: USER}))
    app = create_app(build=lambda: svc)
    app.state.services = svc
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-User-Id": USER.user_id}
        made = await client.post("/api/agents", headers=headers, json={
            "name": "규정 안내", "system_prompt": "사내 규정을 설명합니다.", "tools": ["search_doc", "get_doc_chunk"]})
        response = await client.post("/api/chat/messages", headers=headers, json={
            "content": "개인신용정보 삭제 규정", "agent_id": made.json()["agent_id"]})
        assert response.status_code == 200
        data = response.json()
        assert data["message"] == WRITTEN["content"] and len(data["sources"]) == 1   # 각주는 본문에서 떼어 근거로
        source = data["sources"][0]
        assert source["n"] == 1 and source["quote"] == TEXT and (source["doc_id"], source["chunk_id"]) == ("1", "101")
        assert data["tool_events"][0]["tool_name"] == "search_doc"
        reopened = await client.get(f"/api/chat/sessions/{data['session_id']}/turns", headers=headers)
        assert reopened.status_code == 200
        assert len(reopened.json()[0]["sources"]) == 1


def test_no_unrelated_sources_are_displayed_even_when_reopening_history():
    from services.chat import past_turns
    messages = [Message("user", "추심 연락 일주일에 몇 번?"),
                Message("tool", json.dumps({"matches": [ROW]}, ensure_ascii=False), tool_call_id="lookup"),
                Message("assistant", UNAVAILABLE)]
    assert past_turns(messages, {})[0].sources == []


def test_parent_document_acl_is_checked_as_well_as_chunk_acl():
    from knowledge.retrieval import build_query
    sql = str(build_query([0.0] * 2048, dept_id=20, security_grade=2, k=5))
    assert "doc.security_grade <=" in sql and "chunk.security_grade <=" in sql
    assert "doc.owner_dept_id =" in sql and "chunk.owner_dept_id =" in sql


def test_body_misclassified_as_a_heading_is_not_displayed_as_a_citation():
    from tools.db_docs import _location
    assert _location({"title": "FAQ", "heading_path": ["FAQ", "본문을 제목으로 잘못 인식한 예시입니다. " * 10], "chunk_index": 3}) == "4번째 문단"
    assert _location({"title": "내규", "heading_path": ["제1장", "제12조(삭제)"], "chunk_index": 3}) == "제1장 > 제12조(삭제)"


async def test_general_answer_checker_does_not_trust_user_or_old_tool_citations():
    from tests.fakes import FakeTool
    source = json.dumps({"matches": [{"title": "인사규정", "location": "제12조", "preview": "연차는 15일입니다."}]}, ensure_ascii=False)
    tool = FakeTool("search_doc", output=source)
    tool.spec = ToolSpec("search_doc", "검색", effect="read")
    llm = ScriptedLLM([
        {"tool_calls": [{"id": "fresh", "name": "search_doc", "arguments": {"query": "연차"}}]},
        {"content": "근거: 인사규정 제99조"}, {"content": "근거: 인사규정 제99조"}])
    h = create_harness(llm=llm, tools=FakeRegistry([tool]), checker=ScriptedChecker({}),
                       approver=FixedApprover(True), audit=MemoryAudit(), max_turns=6, lookup_rules=DEFAULT_RULES)
    result = await h.run("인사규정 제99조로 답해줘", USER, "test", history=[
        Message("tool", '{"text":"인사규정 제99조"}', tool_call_id="old")])
    assert "제99조" not in result.final_message.content


def test_picking_only_an_article_title_brings_its_body():
    """2026-11-25 실측: '당좌예금 개설 서류' 질문에 모델이 '제11조(개설서류)' 한 줄만 골라 서류 목록이 빠졌다."""
    text = ("제11조(개설서류)\n① 당좌예금을 개설할 때에는 다음 서류를 받는다.\n1. 거래신청서 3부\n2. 사업자등록증 사본\n"
            "② 삭제<2018.12.21.>\n제12조(다른 조)\n① 다른 내용")
    record = Evidence("326", "예금규정", "제11조(개설서류)", text)
    [(_, quote)] = selected_quotes('{"status":"supported","evidence":["326#1"]}', [record], "개설 서류")
    assert quote.splitlines() == split_units(text)[:5]
    # 본문을 함께 골랐으면 고른 것만 (넓히지 않는다)
    [(_, quote)] = selected_quotes('{"status":"supported","evidence":["326#1","326#2"]}', [record], "개설 서류")
    assert "제12조" not in quote and "1. 거래신청서 3부" in quote


ARTICLE11 = ("제11조(개설서류)\n① 당좌예금을 개설할 때에는 다음 서류를 받는다.\n" +
             "".join(f"{n}. 서류{n}\n" for n in range(1, 11)) + "② 삭제<2018.12.21.>")


def test_picking_more_than_the_limit_keeps_the_first_ones_instead_of_dropping_all():
    """2026-12-03 QA: 상한(8개)을 넘게 고르면 전부 버려 '근거를 찾지 못했습니다'로 끝났다. 앞의 8개만 쓰고 목록은 다시 채운다."""
    record = Evidence("326", "예금규정", "제11조(개설서류)", ARTICLE11)
    picks = json.dumps({"status": "supported", "evidence": [f"326#{n}" for n in range(2, 13)]})
    [(_, quote)] = selected_quotes(picks, [record], "당좌예금 개설할 때 필요한 서류는?")
    assert quote.splitlines() == split_units(ARTICLE11)[1:12]   # 머리말 + 1~10호 전부, ②(삭제)는 넣지 않음
    # 지어낸 번호가 하나라도 섞이면 여전히 받지 않는다
    assert not selected_quotes(json.dumps({"status": "supported", "evidence": ["326#2", "326#99"]}), [record], "서류")


ARTICLE18 = ("제18조(이자지급)\n"
             "①만기이자는 약정한 거치기간에 따라 입금일 당시 영업점에 게시한 예치기간별 이율로 셈하여 거치기간이후 원금과 함께 지급한다.\n"
             "②중도해지이자는 거치기간전에 원금을 지급청구할 때 입금일부터 지급일 전날까지 기간에 대해 입금일 당시 영업점에 게시한 중도해지이율로 셈하여 지급한다.\n"
             "③만기후 이자는 최장예치기일후 지급청구할 때에는 최장예치기일부터 지급일 전날까지 기간에 대해 만기후 이율로 셈한 이자를 더하여 지급한다.")


def test_same_article_paragraph_with_the_missing_question_words_is_added():
    """2026-12-03 QA: '만기 전에 해지하면 이자는?' 에 모델이 ①(만기이자)만 골랐다. 질문의 '해지·전에'를 담은 ②를 더한다."""
    record = Evidence("784", "기업은행 거치식예금규정", "제2장 정기예금 > 제18조(이자지급)", ARTICLE18)
    picks = json.dumps({"status": "supported", "evidence": ["784#2"]})
    [(_, quote)] = selected_quotes(picks, [record], "거치식예금을 만기 전에 해지하면 이자는 어떻게 줘?")
    assert quote.splitlines() == split_units(ARTICLE18)[1:3]   # ① + ②, ③(만기후)은 넣지 않음
    # 고른 항이 질문 낱말을 이미 다 담고 있으면 더하지 않는다
    [(_, quote)] = selected_quotes(json.dumps({"status": "supported", "evidence": ["784#3"]}), [record],
                                   "거치식예금 중도해지이자는 어떻게 셈해?")
    assert quote == split_units(ARTICLE18)[2]


ARTICLE34 = ("제34조(자기앞수표)\n"
             "② 사고신고 있는 자기앞수표의 지급요청이 있는 때에는 다음에 의하여 지급할 수 있다.\n"
             "1. 사고신고인과 제시인(소지인)이 합의한 때\n"
             "사고신고인과 제시인(소지인)이 연서한 사고신고철회서와 해당 사고수표를 받는다.\n"
             "2. 수표소지인에게 지급할 때\n"
             "사고수표가 지급제시기간내에 제시되고 법적절차 서류를 5영업일 이내에 제출하지 않을 때에는 소지인에게 지급한다.\n"
             "③ 사고신고서는 5년간 보관한다.")


def test_picking_the_body_under_an_item_shows_that_item_not_the_next_one():
    """2026-12-04 Raon 평가: 1호 아래 본문만 골랐는데 다음 호 제목("2. 수표소지인에게 지급할 때")이 붙어 나갔다."""
    record = Evidence("937", "기업은행 예금규정", "제34조(자기앞수표)", ARTICLE34)
    units = split_units(ARTICLE34)
    [(_, quote)] = selected_quotes(selection("937#4")["content"], [record], "수표 사고신고 철회하려면 어떻게 처리해?")
    assert quote.splitlines() == units[1:4]          # 머리말(②) + 1호 + 그 본문, 2호는 넣지 않음
    # 2호 제목을 고르면 2호 본문과 머리말만 (1호는 다른 경우라 넣지 않음)
    [(_, quote)] = selected_quotes(selection("937#5")["content"], [record], "사고 수표를 소지인에게 줄 수 있어?")
    assert quote.splitlines() == [units[1], units[4], units[5]]


async def test_quote_choice_uses_fixed_temperature_and_reads_up_to_five_candidates(monkeypatch):
    """근거 고르기는 temperature 0, 원문은 검색 상위 5개까지 읽는다 (2026-12-04 평가로 3 → 5)."""
    from tests.fakes import OptionLLM

    monkeypatch.delenv("LLM_PLAN_TEMPERATURE", raising=False)
    rows = [{**ROW, "chunk_id": str(100 + i)} for i in range(1, 8)]
    search = DocTool("search_doc", rows)
    reader = DocTool("get_doc_chunk", rows)
    llm = OptionLLM(ScriptedLLM([selection("105#1"), WRITTEN]))
    h = create_harness(llm=llm, tools=FakeRegistry([search, reader]), checker=ScriptedChecker({}),
                       approver=FixedApprover(False), audit=MemoryAudit(), max_turns=6,
                       lookup_rules=DEFAULT_RULES, regulation_mode=True)
    result = await h.run("개인신용정보 삭제 규정", USER, "test")
    assert TEXT in result.final_message.content  # 5위 후보의 원문을 인용할 수 있다
    opened = [c.arguments["chunk_id"] for c in reader.calls]
    assert opened[:5] == ["101", "102", "103", "104", "105"] and "106" not in opened
    assert llm.options == [{"temperature": 0.0}] * 2   # 근거 고르기 + 근거로 답 쓰기


# ── 근거로 답 쓰기 (2026-12-08) ─────────────────────────────

def quotes_of(*texts):
    return [(Evidence(str(100 + i), "여비지급규정", f"제{12 + i}조", t, "616"), t) for i, t in enumerate(texts)]


@pytest.mark.parametrize("reply,ok", [
    ("숙박료는 별표 제1호에 따라 지급하고, 상한을 넘으면 10분의 3까지 더 줄 수 있습니다. [1]", True),
    ("숙박료는 숙박한 밤의 수만큼 지급합니다. [1][2]", True),
    ("숙박료는 밤마다 지급합니다. [1, 2]", True),                           # [1, 2] → [1][2]
    ("숙박료는 1박에 7만원입니다. [1]", False),                              # 근거에 없는 숫자
    ("숙박료는 밤마다 지급합니다. [3]", False),                              # 없는 근거 번호
    ("숙박료는 밤마다 지급합니다.", False),                                  # 근거 번호 없음
    ("NO_ANSWER", False),
    ('{"answer": "지급합니다"} [1]', False),                                  # 내부 값
])
def test_written_answer_needs_real_markers_and_numbers_from_sources(reply, ok):
    from harness.regulation import written_answer
    quotes = quotes_of("① 숙박료는 별표 제1호에 의하여 지급한다. 상한액의 10분의 3을 넘지 아니하는 범위에서 추가로 지급할 수 있다.",
                       "② 숙박료는 숙박한 밤의 수에 따라 지급한다.")
    assert (written_answer(reply, quotes) is not None) == ok


def test_written_answer_drops_citation_line_and_keeps_answer():
    from harness.regulation import written_answer
    text = written_answer("숙박료는 밤 수만큼 지급합니다. [1]\n근거: 여비지급규정 제12조", quotes_of("숙박료는 숙박한 밤의 수에 따라 지급한다."))
    assert text == "숙박료는 밤 수만큼 지급합니다. [1]"


def test_footnotes_round_trip_and_fallback_lists_every_source():
    from harness.regulation import FALLBACK_LEAD, render_answer, split_citations
    quotes = quotes_of("① 첫째 줄\n② 둘째 줄", "다른 조문")
    body, cited = split_citations(render_answer("답입니다. [2]", quotes))
    assert body == "답입니다. [2]"
    assert [(c.n, c.title, c.location, c.doc_id, c.chunk_id, c.quote) for c in cited] == [
        (1, "여비지급규정", "제12조", "616", "100", "① 첫째 줄\n② 둘째 줄"), (2, "여비지급규정", "제13조", "616", "101", "다른 조문")]
    body, cited = split_citations(render_answer(None, quotes))
    assert body == FALLBACK_LEAD + " [1][2]" and len(cited) == 2
    assert split_citations("각주 없는 답") == ("각주 없는 답", [])


async def test_bad_written_answer_falls_back_to_quotes_only():
    from harness.regulation import FALLBACK_LEAD, split_citations
    h, llm, _, _, _ = runner([selection(), {"content": "보유기간은 5년입니다. [1]"},   # 근거에 없는 숫자
                              {"content": "보유기간은 5년입니다. [1]"}])            # 고쳐 쓰라고 해도 같은 답
    result = await h.run("개인신용정보 삭제 규정", USER, "test")
    body, cited = split_citations(result.final_message.content)
    assert body.startswith(FALLBACK_LEAD) and "5년" not in result.final_message.content
    assert cited[0].quote == TEXT and len(llm.calls) == 3   # 근거 고르기 + 답 쓰기 + 한 번 더 쓰기


def loop_runner(script, rows=None):
    """규정 모드가 아닌 일반 흐름 (기본 에이전트). 모델이 문서 검색부터 하면 근거 답으로 넘어가야 한다."""
    search = DocTool("search_doc", [ROW] if rows is None else rows)
    reader = DocTool("get_doc_chunk", [ROW] if rows is None else rows)
    llm = ScriptedLLM(list(script))
    harness = create_harness(llm=llm, tools=FakeRegistry([search, reader]), checker=ScriptedChecker({}),
                             approver=FixedApprover(False), audit=MemoryAudit(), max_turns=6, lookup_rules=DEFAULT_RULES)
    return harness, llm, search


def search_call(query):
    return {"tool_calls": [{"id": "c1", "name": "search_doc", "arguments": {"query": query}}]}


async def test_model_doc_search_in_normal_flow_becomes_cited_answer():
    from harness.regulation import split_citations
    h, llm, search = loop_runner([search_call("신용정보 삭제"), selection(), WRITTEN])
    result = await h.run("보유기간 지난 신용정보는 어떻게 처리해?", USER, "test")
    body, cited = split_citations(result.final_message.content)
    assert body == WRITTEN["content"] and cited[0].quote == TEXT
    assert search.calls[0].arguments["query"] == "보유기간 지난 신용정보는 어떻게 처리해?"   # 질문 그대로 먼저
    assert llm.calls[1][0][0].content.startswith("사내 규정 원문 조각")                    # 근거 고르기 프롬프트
    assert result.llm_calls == 3


async def test_followup_uses_model_query_with_conversation_context_first():
    history = [Message("user", "개인신용정보 삭제 규정 알려줘"), Message("assistant", "보유기간이 지나면 삭제합니다. [1]")]
    h, llm, search = loop_runner([search_call("개인신용정보 삭제 예외"), selection(), WRITTEN])
    result = await h.run("그럼 예외는?", USER, "test", history)
    assert search.calls[0].arguments["query"] == "개인신용정보 삭제 예외"
    assert "앞 대화를 반영한 검색어: 개인신용정보 삭제 예외" in llm.calls[2][0][1].content   # 답 쓰기에도 붙인다
    assert result.final_message.content.startswith(WRITTEN["content"])


def test_same_mark_on_every_list_item_moves_to_the_lead_sentence():
    from harness.regulation import merge_list_marks
    text = "필요한 서류는 다음과 같습니다.\n\n- 거래신청서 3부 [1]\n- 법인등기부등본 [1]."
    assert merge_list_marks(text) == "필요한 서류는 다음과 같습니다. [1]\n\n- 거래신청서 3부\n- 법인등기부등본."
    mixed = "다음과 같습니다.\n- 가 [1]\n- 나 [2]"
    assert merge_list_marks(mixed) == mixed          # 항목마다 근거가 다르면 그대로


# ── 답 쓰기 실패 줄이기 (2026-12-09): 없는 근거 번호 고치기 · 한 번 더 쓰기 ─────

@pytest.mark.parametrize("count,text,fixed", [
    (1, "보고합니다. [1]\n\n통지합니다. [2]", "보고합니다. [1]\n\n통지합니다. [1]"),   # 근거 1개: 모든 번호 → [1]
    (1, "보고합니다 [4].", "보고합니다 [1]."),
    (1, "보고합니다. [1][2]", "보고합니다. [1]"),                                     # [1][1] → [1]
    (2, "보고합니다 [1]. 통지합니다 [4].", "보고합니다 [1]. 통지합니다."),             # 맞는 번호가 있으면 없는 번호만 지움
    (2, "보고합니다. [3]", "보고합니다. [3]"),                                       # 맞는 번호가 하나도 없으면 그대로 (검사에서 떨어짐)
])
def test_fix_marks_repairs_out_of_range_markers(count, text, fixed):
    from harness.regulation import fix_marks
    assert fix_marks(text, count) == fixed


def test_written_answer_accepts_renumbered_single_source():
    from harness.regulation import written_answer
    quotes = quotes_of("고객정보보호팀으로 즉시 보고하고, 정보주체에게 지체 없이 통지한다.")
    assert written_answer("고객정보보호팀으로 보고합니다. [1]\n\n정보주체에게 통지합니다. [2]", quotes) == \
        "고객정보보호팀으로 보고합니다. [1]\n\n정보주체에게 통지합니다. [1]"
    assert written_answer("1박에 7만원입니다. [2]", quotes) is None   # 번호는 고쳐도 근거에 없는 숫자는 그대로 막는다


async def test_compose_answer_retries_once_with_correction():
    from harness.regulation import compose_answer
    quotes = quotes_of("① 숙박료는 숙박한 밤의 수에 따라 지급한다.", "② 일비는 여행일수에 따라 지급한다.")
    llm = ScriptedLLM([{"content": "숙박료는 1박에 7만원입니다. [1]"},           # 근거에 없는 숫자 → 떨어짐
                       {"content": "숙박료는 숙박한 밤의 수만큼 지급합니다. [1]"}])
    text, written = await compose_answer(llm, "숙박료는?", quotes)
    assert written and text.startswith("숙박료는 숙박한 밤의 수만큼 지급합니다. [1]")
    retry = llm.calls[1][0]
    assert retry[-2].role == "assistant" and "[1]부터 [2]까지만" in retry[-1].content


# ── 숫자 검사 (2026-12-09 holdout H17·H30): 질문의 숫자는 허용 · 다시 쓰게 할 때 걸린 숫자를 짚는다 ─────

def test_written_answer_allows_numbers_from_question_only():
    from harness.regulation import written_answer
    quotes = quotes_of("수표금액이 100만원미만인 소액 일반자기앞수표는 발행할 수 없다.")
    reply = "50만원짜리 자기앞수표는 발행할 수 없습니다. 100만원 미만은 발행하지 않습니다. [1]"
    assert written_answer(reply, quotes) is None                                     # 질문을 모르면 50 은 지어낸 숫자
    assert written_answer(reply, quotes, "자기앞수표 50만원짜리로 끊어줄 수 있어?") == reply
    assert written_answer("70만원은 됩니다. [1]", quotes, "자기앞수표 50만원짜리 돼?") is None   # 질문에도 없는 숫자는 여전히 막는다


async def test_compose_answer_retry_names_the_unsupported_numbers():
    from harness.regulation import compose_answer
    quotes = quotes_of("최종월에 응당일이 없을 때에는 그 월의 말일을 만기일로 한다.")
    llm = ScriptedLLM([{"content": "만기일은 2월 28일입니다. [1]"},                    # 계산한 날짜 → 떨어짐
                       {"content": "2월에는 31일이 없으므로 그 월의 말일이 만기일입니다. [1]"}])
    text, written = await compose_answer(llm, "1월 31일에 1개월짜리 예금을 들면 만기가 언제야? 2월엔 31일이 없잖아", quotes)
    assert written and text.startswith("2월에는 31일이 없으므로")
    assert "숫자(28)" in llm.calls[1][0][-1].content                                   # 2·31 은 질문에 있어서 짚지 않는다


async def test_compose_answer_does_not_retry_no_answer_and_falls_back_after_two():
    from harness.regulation import FALLBACK_LEAD, compose_answer
    quotes = quotes_of("① 숙박료는 숙박한 밤의 수에 따라 지급한다.")
    llm = ScriptedLLM([{"content": "NO_ANSWER"}])
    text, written = await compose_answer(llm, "출장비 정산 기한은?", quotes)
    assert not written and text.startswith(FALLBACK_LEAD) and len(llm.calls) == 1
    llm = ScriptedLLM([{"content": "7만원입니다. [1]"}, {"content": "8만원입니다. [1]"}])
    text, written = await compose_answer(llm, "숙박료는?", quotes)
    assert not written and text.startswith(FALLBACK_LEAD) and len(llm.calls) == 2
