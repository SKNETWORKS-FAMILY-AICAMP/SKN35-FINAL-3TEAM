"""틀(deepagents)이 붙이는 툴 숨기기 (core/middleware/hidden_tools.py, config/middleware.yaml always.hidden_tools)."""

from __future__ import annotations

import dataclasses
from typing import Any

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from agents.deep.builder import AgentSpec, build_agent
from core.middleware.stack import GuardDeps, always_middleware, load_middleware_config, middleware_factory
from core.run_context import RunContext
from permission.contracts import Decision, Principal
from tests.fakes import ListAudit, ScriptedChatModel, TableChecker, call_tool, make_tools, test_catalog

CONFIG = load_middleware_config()


class RecordingModel(ScriptedChatModel):
    """모델에게 건네진 툴 이름을 부를 때마다 남긴다."""

    seen: list = []

    def bind_tools(self, tools: Any, **kwargs: Any) -> RecordingModel:
        self.seen.append({t.get("name") if isinstance(t, dict) else t.name for t in tools})
        return self


async def run(*messages: AIMessage, config=CONFIG) -> tuple[dict, list[set[str]]]:
    model = RecordingModel(messages=iter(messages))
    model.seen = []
    tools = make_tools([])
    deps = GuardDeps(checker=TableChecker({}, default=Decision.ALLOW), audit=ListAudit(), tools=tools)
    agent = build_agent(AgentSpec(name="m", system_prompt="", model_id=None, tools=tuple(tools)), tools=tools,
                        resolve_model=lambda _: model, middleware=middleware_factory(config, deps, test_catalog()),
                        checkpointer=InMemorySaver())
    state = await agent.ainvoke({"messages": [{"role": "user", "content": "찾아줘"}]},
                                config={"configurable": {"thread_id": "t"}},
                                context=RunContext(principal=Principal(user_id="u1"), session_id="s"))
    return state, model.seen


def test_config_hides_only_file_search_tools():
    assert set(CONFIG.always["hidden_tools"]) == {"ls", "glob", "grep"}


async def test_model_does_not_see_hidden_tools_but_keeps_the_rest():
    _, seen = await run(AIMessage(content="끝"))
    assert seen and all(not ({"ls", "glob", "grep"} & names) for names in seen)
    # 기억 저장(write_file·edit_file)·큰 결과 이어 읽기(read_file)와 우리 툴은 그대로
    assert {"read_file", "write_file", "edit_file", "search_doc"} <= seen[0]


async def test_calling_a_hidden_tool_is_refused_without_running():
    state, _ = await run(call_tool("grep", {"pattern": "여비", "path": "/"}, "c1"), AIMessage(content="끝"))
    reply = next(m for m in state["messages"] if isinstance(m, ToolMessage))
    assert reply.status == "error" and "'grep' 도구는 없습니다" in reply.content


async def test_empty_setting_hides_nothing():
    open_config = dataclasses.replace(CONFIG, always={**CONFIG.always, "hidden_tools": []})
    names = [type(m).__name__ for m in always_middleware(open_config, GuardDeps(
        checker=TableChecker({}), audit=ListAudit(), tools=make_tools([])), test_catalog().get("main"))]
    assert "HiddenToolsMiddleware" not in names
    _, seen = await run(AIMessage(content="끝"), config=open_config)
    assert {"ls", "glob", "grep"} <= seen[0]
