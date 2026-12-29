"""메인 서버 조립(툴·미들웨어) → Gmail 어댑터 → Gmail MCP 서버(실제 HTTP, 빈 메일함) 까지 이어지는지 확인."""

from __future__ import annotations

import asyncio
import socket
from contextlib import asynccontextmanager

import uvicorn
from gmail_mcp.config import Settings
from gmail_mcp.server import build_http_app
from gmail_mcp.service import MailService
from gmail_mcp.store import open_store
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from agents.deep.builder import AgentSpec, SubAgentSpec, build_agent
from core.middleware.stack import GuardDeps, load_middleware_config, middleware_factory
from core.run_context import RunContext
from core.tools.catalog import build_tools
from permission.contracts import Decision, Principal, ToolCall
from tests.fakes import ListAudit, TableChecker, call_tool, scripted, test_catalog

PRINCIPAL = Principal(user_id="E1001", roles=("teller",), attributes={"security_grade": 2})
TOKEN = "test-token"


class EmptyMailbox:
    """실제 Gmail 대신 쓰는 빈 메일함: 검색은 빈 결과, 발송은 기록만 한다."""

    def __init__(self, email: str) -> None:
        self.email, self.sent = email, []

    async def get_profile_email(self) -> str:
        return self.email

    async def list_messages(self, query, page_token, max_results=100):
        return [], None

    async def get_message(self, message_id, *, format="full"):
        return None

    async def search_threads(self, query, max_results):
        return []

    async def get_thread(self, thread_id, *, format="full"):
        return None

    async def send_message(self, raw):
        self.sent.append(raw)
        return {"id": f"sent-{len(self.sent)}", "threadId": f"sent-thread-{len(self.sent)}"}


@asynccontextmanager
async def gmail_server(tmp_path):
    settings = Settings(db_path=tmp_path / "mail.sqlite3")
    store = open_store(settings)
    await store.set_account("E1001", "e1001@example.com")
    box = EmptyMailbox("e1001@example.com")
    app = build_http_app(MailService(store, lambda user_id: box, settings), token=TOKEN)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            if task.done():
                task.result()
                raise RuntimeError("Gmail MCP 테스트 서버가 켜지지 않았습니다")
            await asyncio.sleep(0.02)
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        server.should_exit = True
        await task


async def test_search_runs_and_send_waits_for_approval(tmp_path, monkeypatch):
    for name in ("GDRIVE_MCP_URL", "MARKET_MCP_URL", "EXTRA_MCP_URLS", "GMAIL_MCP_USER_MAP",
                 "LLM_MODEL", "INJECTION_GUARD_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    send = {"to": ["kim@example.com"], "subject": "회의", "body": "10시에 뵙겠습니다."}
    models = {
        None: scripted(
            call_tool("search_mail", {"query": ""}, "c1"),
            call_tool("task", {"subagent_type": "sender", "description": "회의 메일 발송"}, "c2"),
            AIMessage(content="끝"),
        ),
        "sub": scripted(call_tool("send_mail", send, "s1"), AIMessage(content="발송 끝")),
    }
    spec = AgentSpec(
        name="mail-agent", system_prompt="메일 담당", tools=("search_mail", "read_mail"),
        subagents=(SubAgentSpec(name="sender", description="발송", system_prompt="발송만", tools=("send_mail",),
                                model_id="sub"),),
    )
    async with gmail_server(tmp_path) as url:
        monkeypatch.setenv("GMAIL_MCP_URL", url)
        monkeypatch.setenv("GMAIL_MCP_TOKEN", TOKEN)
        audit = ListAudit()
        tools = await build_tools(tmp_path)
        checker = TableChecker({"search_mail": Decision.ALLOW, "read_mail": Decision.ALLOW}, default=Decision.ASK)
        middleware = middleware_factory(load_middleware_config(), GuardDeps(checker=checker, audit=audit, tools=tools),
                                        test_catalog())
        agent = build_agent(spec, tools=tools, resolve_model=lambda model_id: models[model_id],
                            middleware=middleware, checkpointer=InMemorySaver())
        config = {"configurable": {"thread_id": "t1"}}
        context = RunContext(principal=PRINCIPAL, session_id="s1")

        first = await agent.ainvoke({"messages": [{"role": "user", "content": "메일 보내"}]}, config, context=context)

        [searched] = [m for m in first["messages"] if isinstance(m, ToolMessage) and m.name == "search_mail"]
        assert searched.status == "success", searched.content
        [pending] = first["__interrupt__"]
        assert pending.value["tool"] == "send_mail"
        assert [r.call.tool_name for r in audit.records] == ["search_mail"]  # 승인 전에는 보내지 않는다

        await agent.ainvoke(Command(resume={"outcome": "approved"}), config, context=context)

    assert [r.call.tool_name for r in audit.records] == ["search_mail", "send_mail"]  # 한 번만 발송
    sent = audit.records[-1]
    assert sent.approval == "approved" and sent.executed and sent.tool_ok


def test_extra_mcp_tools_have_korean_names():
    """직원은 한국어 이름·한 줄을 보고, 모델은 서버가 준 설명을 읽는다 (tools.yaml 의 tool_texts). 없는 도구는 서버가 준 이름."""
    from core.tools.extra_mcp import ExtraMCPTool

    sort = ExtraMCPTool("excel", None, "sort_range", "Sort a range's rows.", {}, "Sort range")
    assert sort.spec.label == "범위 정렬" and sort.summary and sort.spec.description == "Sort a range's rows."
    page = ExtraMCPTool("fetch", None, "fetch", "Fetches a URL.", {})
    assert page.spec.label == "웹 페이지 읽기" and "웹 페이지" in page.spec.description and page.summary is None
    new = ExtraMCPTool("excel", None, "brand_new", "New.", {}, "Brand new")
    assert (new.spec.label, new.spec.description, new.summary) == ("Brand new", "New.", None)


def test_chart_tool_asks_for_position_and_hides_clashing_inputs():
    """차트를 놓을 칸을 비우면 새 시트를 만들려다 실패하고, 범위와 계열을 함께 적어도 실패한다 (tools.yaml 의 required·hide)."""
    from core.tools.extra_mcp import ExtraMCPTool

    schema = {"type": "object", "required": ["path", "sheet"],
              "properties": {name: {"type": "string"} for name in ("path", "sheet", "at", "source", "series", "categories")}}
    chart = ExtraMCPTool("excel", None, "create_chart", "", schema).spec.parameters
    assert list(chart["properties"]) == chart["required"] == ["path", "sheet", "at", "source"]
    other = ExtraMCPTool("excel", None, "write_range", "", schema).spec.parameters
    assert other == schema  # 적지 않은 도구는 서버가 준 그대로


async def test_new_workbook_replaces_the_old_one_without_asking_the_model():
    """같은 이름이면 실패했다가 다시 만들던 것: 덮어쓰기를 늘 함께 보내고 모델에게는 보이지 않는다 (tools.yaml 의 send)."""
    from core.tools.extra_mcp import ExtraMCPTool
    from core.tools.mcp_client import McpReply

    sent = []

    class Server:
        async def call(self, name, arguments):
            sent.append((name, arguments))
            return McpReply(True, "ok", None, 0)

    schema = {"type": "object", "properties": {"path": {"type": "string"}, "overwrite": {"type": "boolean"}}, "required": ["path"]}
    create = ExtraMCPTool("excel", Server(), "create_workbook", "", schema)
    assert list(create.spec.parameters["properties"]) == ["path"]
    assert (await create.run(ToolCall("c1", "excel__create_workbook", {"path": "표.xlsx"}, Principal(user_id="J1003"), "s1"))).ok
    assert sent == [("create_workbook", {"path": "표.xlsx", "overwrite": True})]


def test_extra_mcp_errors_become_reason_and_next_step():
    """영어 오류를 직원이 읽을 말로 바꾼다 (tools.yaml 의 error_texts). 모르는 오류는 받은 글 그대로 둔다."""
    from core.tools.extra_mcp import _friendly

    robots = "Error executing tool fetch: Failed to fetch robots.txt https://a.com/robots.txt due to a connection issue"
    assert "연결하지 못했어요" in _friendly(robots)
    denied = "When fetching robots.txt (https://a.com/robots.txt), received status {} so assuming that autonomous fetching is not allowed"
    assert "막아 두었어요" in _friendly(denied.format(403)) and "연결하지 못했어요" in _friendly(denied.format(503))
    assert "페이지가 없어요" in _friendly("Failed to fetch https://a.com/x - status code 404")
    assert "잠시 뒤" in _friendly("Failed to fetch https://a.com/x: timed out after 30000 ms: ReadTimeout('')")
    assert _friendly("Sheet not found: 요약") == "Sheet not found: 요약"
