"""딥에이전트 큰 흐름: 설정 → 조립 → 권한 → 승인 interrupt·재개 → 서브에이전트."""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from agents.deep.builder import AgentSpec, MissingTools, SubAgentSpec, build_agent
from core.middleware.stack import GuardDeps, load_middleware_config, middleware_factory
from core.run_context import RunContext
from core.tools.registry import BusinessTool
from permission.contracts import Decision, PermissionResult, Principal
from permission.store import DbAuditLogger, audit_clipper, load_permission_config
from tests.fakes import ListAudit, TableChecker, call_tool, make_tools, scripted, test_catalog, tool_names

PRINCIPAL = Principal(user_id="u1", roles=("teller",), attributes={"dept_id": "d1", "security_grade": 2})


def build(spec, models, table, executed, tools=None):
    tools = tools or make_tools(executed)
    checker, audit = TableChecker(table), ListAudit()
    deps = GuardDeps(checker=checker, audit=audit, tools=tools)
    agent = build_agent(
        spec,
        tools=tools,
        resolve_model=lambda model_id: models[model_id],
        middleware=middleware_factory(load_middleware_config(), deps, test_catalog()),
        checkpointer=InMemorySaver(),
    )
    return agent, checker, audit


def run(agent, payload, thread="t1"):
    return agent.ainvoke(
        payload,
        config={"configurable": {"thread_id": thread}},
        context=RunContext(principal=PRINCIPAL, session_id="s1", agent_id="a1"),
    )


def tool_messages(state) -> list[ToolMessage]:
    return [m for m in state["messages"] if isinstance(m, ToolMessage)]


SPEC = AgentSpec(name="main", system_prompt="테스트 에이전트", tools=("search_doc", "send_mail"))


async def test_allow_runs_tool_and_audits():
    executed: list[str] = []
    models = {None: scripted(call_tool("search_doc", {"query": "여신"}, "c1"), AIMessage(content="끝"))}
    agent, checker, audit = build(SPEC, models, {"search_doc": Decision.ALLOW}, executed)

    state = await run(agent, {"messages": [{"role": "user", "content": "규정 찾아줘"}]})

    assert executed == ["search_doc"]
    assert checker.calls[0].principal == PRINCIPAL
    assert checker.calls[0].context["tool"]["effect"] == "read"
    assert audit.records[0].executed and audit.records[0].tool_ok and "failure" not in audit.records[0].call.context
    assert state["messages"][-1].content == "끝"


async def test_failed_tool_leaves_its_reason_in_the_audit():
    async def broken(**_):
        return ToolMessage("메일 서버가 답하지 않습니다. 받는 사람 010-1234-5678", tool_call_id="c1", name="search_doc", status="error")

    tools = make_tools([])
    tools["search_doc"] = tools["search_doc"].model_copy(update={"coroutine": broken})
    models = {None: scripted(call_tool("search_doc", {"query": "여신"}, "c1"), AIMessage(content="끝"))}
    agent, _, audit = build(SPEC, models, {"search_doc": Decision.ALLOW}, [], tools=tools)
    await run(agent, {"messages": [{"role": "user", "content": "규정 찾아줘"}]})

    [record] = audit.records
    assert record.executed and record.tool_ok is False
    row = DbAuditLogger(audit_clipper(load_permission_config())).row(record, 1)
    assert "메일 서버가 답하지 않습니다" in row["context"]["failure"] and "1234" not in row["context"]["failure"]


async def test_deny_skips_tool():
    executed: list[str] = []
    models = {None: scripted(call_tool("send_mail", {"to": "x"}, "c1"), AIMessage(content="못 보냄"))}
    agent, _, audit = build(SPEC, models, {}, executed)

    state = await run(agent, {"messages": [{"role": "user", "content": "메일 보내"}]})

    assert executed == []
    assert tool_messages(state)[0].status == "error"
    assert not audit.records[0].executed


@pytest.mark.parametrize(("outcome", "runs"), [("approved", True), ("rejected", False), ("timeout", False)])
async def test_ask_interrupts_then_resumes(outcome, runs):
    executed: list[str] = []
    models = {None: scripted(call_tool("send_mail", {"to": "x"}, "c1"), AIMessage(content="끝"))}
    agent, _, audit = build(SPEC, models, {"send_mail": Decision.ASK}, executed)

    first = await run(agent, {"messages": [{"role": "user", "content": "메일 보내"}]})
    [pending] = first["__interrupt__"]
    assert pending.value["type"] == "approval"
    assert pending.value["display_name"] == "메일 보내기"
    assert executed == []

    await run(agent, Command(resume={"outcome": outcome}))

    assert executed == (["send_mail"] if runs else [])
    assert audit.records[-1].approval == outcome
    assert audit.records[-1].executed is runs


@pytest.mark.parametrize("why", ["denied", "new_risk", None])
async def test_edited_text_is_judged_again_before_running(why):
    """승인하면서 고친 글은 판정·위험 검사를 다시 받는다. 막히거나 새 위험이 나오면 실행하지 않는다."""
    executed: list[str] = []
    tools = make_tools(executed)
    tools["send_mail"].metadata["editable"] = {"to": {"max_length": None}}

    class Checker(TableChecker):
        async def check(self, call):
            if why == "denied" and call.arguments["to"] == "고침":
                return PermissionResult(Decision.DENY, "막음")
            return await super().check(call)

    class Risk:
        async def context(self, effect, args):
            return {"risk": ["S1"] if why == "new_risk" and args["to"] == "고침" else []}

    models = {None: scripted(call_tool("send_mail", {"to": "x"}, "c1"), AIMessage(content="끝"))}
    audit = ListAudit()
    deps = GuardDeps(checker=Checker({"send_mail": Decision.ASK}), audit=audit, tools=tools, content_check=Risk())
    agent = build_agent(SPEC, tools=tools, resolve_model=lambda model_id: models[model_id],
                        middleware=middleware_factory(load_middleware_config(), deps, test_catalog()), checkpointer=InMemorySaver())
    first = await run(agent, {"messages": [{"role": "user", "content": "메일 보내"}]})
    assert first["__interrupt__"][0].value["editable"] == {"to": {"max_length": None}}

    state = await run(agent, Command(resume={"outcome": "approved", "edits": {"to": "고침", "몰래": "값"}}))

    assert executed == ([] if why else ["send_mail"])
    assert audit.records[-1].call.arguments == {"to": "고침"} and audit.records[-1].executed is (why is None)
    assert tool_messages(state)[0].status == ("error" if why else "success")


@pytest.mark.parametrize("readable", [True, False])
async def test_approval_shows_current_state_read_before_asking(readable):
    """도구가 approval_preview 를 가지면 승인 요청에 지금 상태가 붙는다. 못 읽어도 승인은 그대로 묻는다."""
    executed: list[str] = []
    tools = make_tools(executed)
    shown = {"title": "취소할 예약", "items": {"title": "월간 보고"}}

    async def read(call):
        assert call.arguments == {"to": "x"} and not executed
        if not readable:
            raise RuntimeError("비밀 주소")
        return shown

    mail = tools["send_mail"]
    tools["send_mail"] = BusinessTool(name=mail.name, description=mail.description, args_schema=mail.args_schema,
                                      func=mail.func, metadata=mail.metadata, approval_preview=read)
    models = {None: scripted(call_tool("send_mail", {"to": "x"}, "c1"), AIMessage(content="끝"))}
    agent, _, _ = build(SPEC, models, {"send_mail": Decision.ASK}, executed, tools)

    first = await run(agent, {"messages": [{"role": "user", "content": "메일 보내"}]})
    preview = first["__interrupt__"][0].value["preview"]
    if readable:
        assert preview == shown
    else:
        assert preview["items"] == {} and preview["note"] and "비밀" not in str(preview)

    await run(agent, Command(resume={"outcome": "approved"}))
    assert executed == ["send_mail"]


async def test_named_subagent_tools_are_guarded():
    executed: list[str] = []
    spec = AgentSpec(
        name="main",
        system_prompt="테스트 에이전트",
        tools=(),
        subagents=(SubAgentSpec(name="mailer", description="메일 담당", system_prompt="메일만", tools=("send_mail",), model_id="sub"),),
    )
    models = {
        None: scripted(call_tool("task", {"subagent_type": "mailer", "description": "x 에게 메일"}, "c1"), AIMessage(content="끝")),
        "sub": scripted(call_tool("send_mail", {"to": "x"}, "s1"), AIMessage(content="서브 끝")),
    }
    agent, _, audit = build(spec, models, {}, executed)

    await run(agent, {"messages": [{"role": "user", "content": "메일 보내"}]})

    assert executed == []
    assert tool_names(audit.records) == ["send_mail"]


async def test_general_purpose_subagent_is_guarded():
    executed: list[str] = []
    models = {
        None: scripted(
            call_tool("task", {"subagent_type": "general-purpose", "description": "메일 보내"}, "c1"),
            # general-purpose 는 메인 모델을 같이 쓰므로 같은 대본에서 이어진다
            call_tool("send_mail", {"to": "x"}, "s1"),
            AIMessage(content="서브 끝"),
            AIMessage(content="끝"),
        ),
    }
    agent, _, audit = build(SPEC, models, {}, executed)

    await run(agent, {"messages": [{"role": "user", "content": "메일 보내"}]})

    assert executed == []
    assert tool_names(audit.records) == ["send_mail"]


def test_unknown_tool_and_reserved_name_rejected():
    models = {None: scripted(AIMessage(content=""))}
    helper = SubAgentSpec(name="helper", description="", system_prompt="", tools=("gone", "nope"))
    with pytest.raises(MissingTools, match="nope, gone$"):  # 서브에이전트의 도구까지 한 번에 알려 준다
        build(AgentSpec(name="m", system_prompt="", tools=("nope",), subagents=(helper,)), models, {}, [])
    bad = AgentSpec(name="m", system_prompt="", subagents=(SubAgentSpec(name="general-purpose", description="", system_prompt=""),))
    with pytest.raises(ValueError):
        build(bad, models, {}, [])


# ── 게시 에이전트를 서브에이전트로 (CompiledSubAgent) · 실행 주체 기록 ─────────────

from agents.deep.builder import AgentRefSpec, model_ids  # noqa: E402
from app.services.runs import ticket_from_interrupt  # noqa: E402

CHILD = AgentSpec(name="mailer", system_prompt="메일 담당", tools=("send_mail",), model_id="sub")
REF = AgentRefSpec(agent_id=12, version_no=3, name="mail_agent", description="메일 보내기", spec=CHILD)
REF_ACTOR = {"kind": "agent_ref", "name": "mail_agent", "agent_id": 12, "version_no": 3}


@pytest.mark.parametrize(("outcome", "runs"), [("approved", True), ("rejected", False)])
async def test_published_agent_subagent_asks_and_records_actor(outcome, runs):
    executed: list[str] = []
    spec = AgentSpec(name="main", system_prompt="", subagents=(REF,))
    models = {
        None: scripted(call_tool("task", {"subagent_type": "mail_agent", "description": "x 에게 메일"}, "c1"),
                       AIMessage(content="끝")),
        "sub": scripted(call_tool("send_mail", {"to": "x"}, "s1"), AIMessage(content="서브 끝")),
    }
    agent, checker, audit = build(spec, models, {"send_mail": Decision.ASK}, executed)

    first = await run(agent, {"messages": [{"role": "user", "content": "메일 보내"}]})
    [pending] = first["__interrupt__"]
    assert pending.value["actor"] == REF_ACTOR  # 승인 카드에 누가 요청했는지
    ticket = ticket_from_interrupt(pending, "t1", RunContext(principal=PRINCIPAL, session_id="s1"))
    assert ticket.title.endswith("(mail_agent)")
    final = await run(agent, Command(resume={"outcome": outcome}))

    assert executed == (["send_mail"] if runs else [])
    assert final["messages"][-1].content == "끝"
    assert checker.calls[0].context["actor"] == REF_ACTOR
    assert audit.records[-1].call.context["actor"] == REF_ACTOR and audit.records[-1].approval == outcome


async def test_named_subagent_send_is_recorded_with_actor():
    executed: list[str] = []
    spec = AgentSpec(name="main", system_prompt="", subagents=(
        SubAgentSpec(name="mailer", description="메일 담당", system_prompt="", tools=("send_mail",), model_id="sub"),))
    models = {None: scripted(call_tool("task", {"subagent_type": "mailer", "description": "메일"}, "c1"),
                             AIMessage(content="끝")),
              "sub": scripted(call_tool("send_mail", {"to": "x"}, "s1"), AIMessage(content="서브 끝"))}
    agent, _, audit = build(spec, models, {"send_mail": Decision.ALLOW}, executed)
    await run(agent, {"messages": [{"role": "user", "content": "메일 보내"}]})
    assert executed == ["send_mail"]
    assert audit.records[-1].call.context["actor"] == {"kind": "subagent", "name": "mailer"}


async def test_main_agent_calls_are_recorded_as_main():
    executed: list[str] = []
    models = {None: scripted(call_tool("search_doc", {"query": "q"}, "c1"), AIMessage(content="끝"))}
    agent, checker, _ = build(SPEC, models, {"search_doc": Decision.ALLOW}, executed)
    await run(agent, {"messages": [{"role": "user", "content": "찾아"}]})
    assert checker.calls[0].context["actor"] == {"kind": "main", "name": "main"}


@pytest.mark.parametrize("ref", [
    AgentRefSpec(agent_id=1, version_no=1, name="unloaded", description="버전 spec 을 안 채움"),
    AgentRefSpec(agent_id=1, version_no=1, name="nested", description="참조를 또 가진 에이전트",
                 spec=AgentSpec(name="n", system_prompt="", subagents=(REF,))),
])
def test_published_agent_refs_must_be_loaded_and_one_level(ref):
    with pytest.raises(ValueError):
        build(AgentSpec(name="main", system_prompt="", subagents=(ref,)), {None: scripted()}, {}, [])


def test_model_ids_include_published_agent_models():
    spec = AgentSpec(name="main", system_prompt="", model_id="main", subagents=(
        SubAgentSpec(name="a", description="", system_prompt="", tools=("search_doc",)), REF))
    assert model_ids(spec) == ["main", "main", "sub"]


async def test_unusable_call_goes_back_to_the_model_without_asking_for_approval():
    """도구가 이대로는 실행할 수 없다고 하면(check) 승인을 묻지 않고 이유를 모델에 돌려준다. 고쳐 부르면 그때 승인을 묻는다."""
    executed: list[str] = []
    models = {None: scripted(call_tool("send_mail", {"to": ""}, "c1"), call_tool("send_mail", {"to": "x"}, "c2"),
                             AIMessage(content="끝"))}
    tools = make_tools(executed)

    late = False

    async def check(call):
        return None if call.arguments["to"] and not late else "받는 사람이 없습니다."

    object.__setattr__(tools["send_mail"], "check", check)
    agent, _, audit = build(SPEC, models, {"send_mail": Decision.ASK}, executed, tools)
    state = await run(agent, {"messages": [{"role": "user", "content": "메일 보내줘"}]})

    refused = tool_messages(state)[0]
    assert refused.status == "error" and "실행하지 않았습니다" in refused.text and "받는 사람이 없습니다." in refused.text
    assert [i.value["arguments"] for i in state["__interrupt__"]] == [{"to": "x"}]
    assert executed == [] and not audit.records[0].executed

    late = True  # 승인을 물은 뒤에는 점검하지 않는다: 늦게 온 결정도 그 결정대로 (거절이면 거절이라고) 전한다
    state = await run(agent, Command(resume={"outcome": "rejected"}))
    assert "사용자가 실행을 거절했습니다." in tool_messages(state)[-1].text and executed == []
