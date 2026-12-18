"""기본 서브에이전트 목록 불러오기와 검사."""

from __future__ import annotations

import pytest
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
            "regulation-comparer", "report-template-picker"}


def test_default_subagents_load():
    entries = load_subagents()
    assert set(entries) == EXPECTED
    assert all(e.spec.tools and e.label and e.spec.description.strip() for e in entries.values())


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
    ("[]", "하나 이상"),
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
