"""딥에이전트 큰 흐름: 설정 → 조립 → 권한 → 승인 interrupt·재개 → 서브에이전트."""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from agents.deep.builder import AgentSpec, SubAgentSpec, build_agent
from core.middleware.permission import PermissionMiddleware
from core.run_context import RunContext
from permission.contracts import Decision, Principal
from tests.fakes import ListAudit, TableChecker, call_tool, scripted, tool_names

PRINCIPAL = Principal(user_id="u1", roles=("teller",), attributes={"dept_id": "d1", "security_grade": 2})


def make_tools(executed: list[str]):
    @tool
    def search_doc(query: str) -> str:
        """사내 문서를 검색한다."""
        executed.append("search_doc")
        return f"결과: {query}"

    @tool
    def send_mail(to: str) -> str:
        """메일을 보낸다."""
        executed.append("send_mail")
        return f"{to} 에게 보냄"

    search_doc.metadata = {"effect": "read", "display_name": "문서 검색"}
    send_mail.metadata = {"effect": "send", "display_name": "메일 보내기"}
    return {t.name: t for t in (search_doc, send_mail)}


def build(spec, models, table, executed):
    tools = make_tools(executed)
    checker, audit = TableChecker(table), ListAudit()
    agent = build_agent(
        spec,
        tools=tools,
        resolve_model=lambda model_id: models[model_id],
        guards=lambda: [PermissionMiddleware(checker, audit, guarded_tools=tools)],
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
    assert audit.records[0].executed and audit.records[0].tool_ok
    assert state["messages"][-1].content == "끝"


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
    with pytest.raises(KeyError):
        build(AgentSpec(name="m", system_prompt="", tools=("nope",)), models, {}, [])
    bad = AgentSpec(name="m", system_prompt="", subagents=(SubAgentSpec(name="general-purpose", description="", system_prompt=""),))
    with pytest.raises(ValueError):
        build(bad, models, {}, [])
