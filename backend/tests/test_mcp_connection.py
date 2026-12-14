"""메인 서버 조립 → Gmail 어댑터 → 가상 메일함 Gmail MCP 서버(실제 HTTP) 까지 이어지는지 확인."""

from __future__ import annotations

import asyncio
import socket
from contextlib import asynccontextmanager

import uvicorn
from gmail_mcp.accounts import factory
from gmail_mcp.config import Settings
from gmail_mcp.server import build_http_app
from gmail_mcp.service import MailService
from gmail_mcp.store import open_store
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from agents.deep.builder import AgentSpec, SubAgentSpec
from agents.deep.runtime import create_runtime
from core.run_context import RunContext
from permission.contracts import Principal
from tests.fakes import ListAudit, call_tool, scripted, test_catalog

PRINCIPAL = Principal(user_id="E1001", roles=("teller",), attributes={"security_grade": 2})
TOKEN = "test-token"


@asynccontextmanager
async def gmail_server(tmp_path):
    settings = Settings(adapter="fake", db_path=tmp_path / "mail.sqlite3")
    store = open_store(settings)
    await store.set_account("E1001", "e1001@example.com")
    app = build_http_app(MailService(store, factory(settings), settings), token=TOKEN)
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
                 "INJECTION_GUARD_BASE_URL"):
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
        runtime = await create_runtime(tmp_path, checkpointer=InMemorySaver(), audit=audit,
                                       catalog=test_catalog(), resolve_model=lambda model_id: models[model_id])
        agent = runtime.build(spec)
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
