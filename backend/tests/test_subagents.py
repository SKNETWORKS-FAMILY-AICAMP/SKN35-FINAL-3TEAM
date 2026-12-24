"""기본 서브에이전트 목록 불러오기와 검사."""

from __future__ import annotations

import pytest
from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from agents.deep.builder import AgentSpec, build_agent
from agents.deep.subagents import load_subagents
from core.middleware.stack import GuardDeps, load_middleware_config, middleware_factory
from core.run_context import RunContext
from permission.contracts import Decision, Principal
from tests.fakes import ListAudit, TableChecker, call_tool, scripted, test_catalog

EXPECTED = {"doc-researcher", "mail-drive-reader", "market-analyst", "calculator", "form-writer",
            "schedule-manager", "evidence-checker", "compliance-reviewer", "attachment-reader",
            "regulation-comparer", "report-template-picker", "table-analyst", "doc-summarizer", "draft-writer"}


def test_default_subagents_load():
    entries = load_subagents()
    assert set(entries) == EXPECTED
    assert all(e.label and e.spec.description.strip() for e in entries.values())
    assert [name for name, e in entries.items() if not e.spec.tools] == ["draft-writer"]  # 글만 쓴다


def write(tmp_path, subagents: str, tools: str):
    (tmp_path / "s.yaml").write_text(subagents, encoding="utf-8")
    (tmp_path / "t.yaml").write_text(tools, encoding="utf-8")
    return tmp_path / "s.yaml", tmp_path / "t.yaml"


TOOLS = """
tools:
  look: {effect: read, enabled: true}
  mail: {effect: send, enabled: true}
  unused: {effect: read, enabled: false}
"""


@pytest.mark.parametrize(("tools", "message"), [
    ("null", "툴을 적어야"),
    ("[nope]", "없거나 꺼진"),
    ("[unused]", "없거나 꺼진"),
    ("[look, mail]", "발송 툴"),
])
def test_rejects_bad_tools(tmp_path, tools, message):
    s, t = write(tmp_path, f"subagents:\n  x: {{label: X, description: d, system_prompt: p, tools: {tools}}}\n", TOOLS)
    with pytest.raises(ValueError, match=message):
        load_subagents(s, tools_path=t)


async def test_catalog_subagent_runs_with_its_tools_only():
    """목록의 서브에이전트를 조립에 넣으면 적은 툴만 쓸 수 있다."""
    entry = load_subagents()["calculator"]
    executed: list[str] = []

    def fake(name: str):
        @tool(name)
        def _f(expression: str = "") -> str:
            """가짜 툴."""
            executed.append(name)
            return "3"

        _f.metadata = {"effect": "read"}
        return _f

    tools = {n: fake(n) for n in (*entry.spec.tools, "search_doc")}
    model = scripted(
        call_tool("task", {"subagent_type": "calculator", "description": "1+2"}, "c1"),
        call_tool("calculate", {"expression": "1+2"}, "c2"),
        AIMessage(content="3"),
        AIMessage(content="끝"),
    )
    deps = GuardDeps(checker=TableChecker({}, default=Decision.ALLOW), audit=ListAudit(), tools=tools)
    agent = build_agent(
        AgentSpec(name="m", system_prompt="", tools=("search_doc",), subagents=(entry.spec,)),
        tools=tools,
        resolve_model=lambda _: model,
        middleware=middleware_factory(load_middleware_config(), deps, test_catalog()),
        checkpointer=InMemorySaver(),
    )
    await agent.ainvoke({"messages": [{"role": "user", "content": "1+2"}]},
                        config={"configurable": {"thread_id": "t"}},
                        context=RunContext(principal=Principal(user_id="u1"), session_id="s"))
    assert executed == ["calculate"]


def test_tool_effects_match_the_code():
    """tools.yaml 의 효과·이름은 코드(ToolSpec)와 같아야 한다. 다르면 발송 도구가 조회·쓰기로 읽혀 서브에이전트에 들어갈 수 있다."""
    from core.config import load_yaml
    from core.tools.gmail import build_gmail_tools
    from core.tools.scheduled_actions import build_scheduled_action_tools
    from core.tools.today import TODAY_SPEC

    entries = load_yaml("tools.yaml")["tools"]
    specs = [TODAY_SPEC, *(t.spec for t in (*build_gmail_tools(), *build_scheduled_action_tools()))]
    assert {s.name: (s.effect, s.display_name) for s in specs} == {
        s.name: (entries[s.name]["effect"], entries[s.name]["display_name"]) for s in specs}


async def test_writer_gets_no_tools_and_general_helper_speaks_korean():
    """글만 쓰는 서브에이전트는 메인 툴을 물려받지 않고, 자동으로 붙는 범용 서브에이전트는 우리 문구를 쓴다."""
    seen: list[dict] = []

    class Spy(AgentMiddleware):
        async def awrap_model_call(self, request, handler):
            seen.append({"system": request.system_message.text if request.system_message else "",
                         "tools": {getattr(t, "name", None) or t.get("name") for t in request.tools}})
            return await handler(request)

    @tool
    def search_doc(query: str = "") -> str:
        """가짜 툴."""
        return "x"

    search_doc.metadata = {"effect": "read"}
    model = scripted(
        call_tool("task", {"subagent_type": "draft-writer", "description": "써 줘"}, "c1"), AIMessage(content="초안"),
        call_tool("task", {"subagent_type": "general-purpose", "description": "조사"}, "c2"), AIMessage(content="결과"),
        AIMessage(content="끝"),
    )
    agent = build_agent(
        AgentSpec(name="m", system_prompt="메인", tools=("search_doc",), subagents=(load_subagents()["draft-writer"].spec,)),
        tools={"search_doc": search_doc}, resolve_model=lambda _: model, middleware=lambda *a, **k: [Spy()],
        checkpointer=InMemorySaver(),
    )
    await agent.ainvoke({"messages": [{"role": "user", "content": "써 줘"}]}, config={"configurable": {"thread_id": "t"}},
                        context=RunContext(principal=Principal(user_id="u1"), session_id="s"))
    writer = next(s for s in seen if "초안 작성 담당" in s["system"])
    general = next(s for s in seen if "메인 에이전트가 맡긴 일" in s["system"])
    assert "search_doc" not in writer["tools"]
    assert "search_doc" in general["tools"]
    assert not any("In order to complete the objective" in s["system"] for s in seen)
