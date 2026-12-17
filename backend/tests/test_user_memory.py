from contextlib import asynccontextmanager
from secrets import token_urlsafe

from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select, update

from agents.deep.builder import AgentSpec, build_agent
from app.main import app
from app.services.auth import hash_password, principal_for
from app.services.runs import DbApprovalStore, Runner
from core.middleware.memory import UserMemoryBackend, memory_config, memory_problem
from core.middleware.stack import GuardDeps, MiddlewareChoice, load_middleware_config, middleware_factory
from core.models import load_catalog
from core.run_context import RunContext
from db.engine import get_session
from db.models import Agent, AuditLog, User, UserMemory
from db.seed_demo_org import seed_demo_org
from permission.store import build_permission_stores, load_permission_config
from tests.conftest import needs_db
from tests.fakes import make_tools, scripted

CONFIG = load_middleware_config()
MEMORY = memory_config(CONFIG.memory, CONFIG.always["pii"])


def test_memory_problem_blocks_personal_info_and_long_text():
    assert memory_problem(MEMORY, "- 보고서는 표로 정리") is None
    assert memory_problem(MEMORY, "고객 전화 010-1234-5678") == MEMORY.blocked_text
    assert memory_problem(MEMORY, "주민번호 900101-1234567") == MEMORY.blocked_text
    assert memory_problem(MEMORY, "가" * (MEMORY.max_chars + 1)).startswith("메모는")


def write_call(path: str, content: str, call_id: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": "write_file", "args": {"file_path": path, "content": content},
                                              "id": call_id, "type": "tool_call"}])


@needs_db
async def test_agent_writes_reads_and_user_manages_memory(db_sessions):
    password = token_urlsafe(24)
    async with db_sessions() as session:
        await session.run_sync(lambda s: UserMemory.__table__.create(s.connection(), checkfirst=True))  # 되돌리는 트랜잭션 안
        await seed_demo_org(session)
        await session.execute(update(User).where(User.login_id == "G1002").values(
            password_hash=hash_password(password), failed_login_count=0, locked_until=None))
        user = await session.scalar(select(User).where(User.login_id == "G1002"))
        agent = Agent(owner_user_id=user.id, name="기억 시험", draft_spec={})
        session.add(agent)
        await session.commit()
        principal = await principal_for(session, user)

    @asynccontextmanager
    async def sessions():
        async with db_sessions() as session:
            yield session

    tools = make_tools([])
    stores = build_permission_stores(load_permission_config(), sessions)
    guards = GuardDeps(checker=stores.checker, audit=stores.audit, tools=tools, doc_grades=stores.doc_grades,
                       memory=UserMemoryBackend(MEMORY, sessions))
    factory = middleware_factory(CONFIG, guards, load_catalog())
    spec = AgentSpec(name="기억", system_prompt="", middleware=(MiddlewareChoice("user_memory"),))
    runner = Runner(DbApprovalStore(sessions))

    def run(model, thread: str, memory: str):
        graph = build_agent(spec, tools=tools, resolve_model=lambda _: model, middleware=factory, checkpointer=InMemorySaver())
        ctx = RunContext(principal, session_id=thread, agent_id=str(agent.id), run_id=thread, memory=memory)
        return runner.start(graph, thread_id=thread, ctx=ctx, inputs={"messages": [("user", "기억해 줘")]})

    # 채팅: 공통·에이전트 메모를 쓰고, 개인정보가 든 쓰기는 막힌다
    model = scripted(write_call("/memories/me.md", "- 보고서는 표로", "c1"),
                     write_call("/memories/agent.md", "- 금액은 원 단위", "c2"),
                     write_call("/memories/me.md", "- 연락처 010-1234-5678", "c3"),
                     AIMessage(content="기억했어요"))
    outcome = await run(model, "t1", "write")
    assert outcome.reply == "기억했어요"
    async with db_sessions() as session:
        rows = {r.agent_id: r for r in (await session.scalars(select(UserMemory).where(UserMemory.user_id == user.id))).all()}
        audits = (await session.scalars(select(AuditLog).where(
            AuditLog.event_type == "memory_write", AuditLog.user_id == user.id).order_by(AuditLog.id))).all()
    assert (rows[None].content, rows[agent.id].content, rows[None].updated_via) == ("- 보고서는 표로", "- 금액은 원 단위", "agent")
    assert [a.executed for a in audits] == [True, True, False] and audits[-1].reason == MEMORY.blocked_text

    # 다음 대화: 두 메모가 처음부터 들어오고, 시험(read)에서는 고칠 수 없다
    model = scripted(write_call("/memories/me.md", "- 바꿈", "c4"), AIMessage(content="못 바꿨어요"))
    outcome = await run(model, "t2", "read")
    assert outcome.state["memory_contents"] == {"/memories/me.md": "- 보고서는 표로", "/memories/agent.md": "- 금액은 원 단위"}
    tool_results = [m.content for m in outcome.state["messages"] if m.type == "tool"]
    assert any(MEMORY.readonly_text in str(c) for c in tool_results)

    # 내 기억 화면: 보고, 고치고(개인정보는 422), 지운다
    async def test_session():
        async with db_sessions() as session:
            yield session

    app.dependency_overrides[get_session] = test_session
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
            assert (await client.post("/api/auth/login", json={"login_id": "G1002", "password": password})).status_code == 200
            listed = (await client.get("/api/me/memories")).json()
            assert [(m["agent"], m["content"]) for m in listed] == [
                (None, "- 보고서는 표로"), ({"id": agent.id, "name": "기억 시험"}, "- 금액은 원 단위")]
            put = await client.put("/api/me/memories/common", json={"content": "- 표로, 짧게"})
            assert (put.status_code, put.json()["content"], put.json()["updated_via"]) == (200, "- 표로, 짧게", "user")
            assert (await client.put("/api/me/memories/common", json={"content": "a@b.com"})).status_code == 422
            assert (await client.put("/api/me/memories/agents/999999", json={"content": "x"})).status_code == 404
            assert (await client.delete(f"/api/me/memories/agents/{agent.id}")).status_code == 204
            assert [m["content"] for m in (await client.get("/api/me/memories")).json()] == ["- 표로, 짧게"]
    finally:
        app.dependency_overrides.pop(get_session)


def test_memory_written_reads_only_this_turn_and_successes():
    from langchain_core.messages import HumanMessage, ToolMessage

    from app.services.live_runs import memory_written

    ok = [HumanMessage("기억해"), write_call("/memories/me.md", "x", "c1"), ToolMessage("Updated", tool_call_id="c1"),
          AIMessage(content="기억했어요")]
    failed = [HumanMessage("기억해"), write_call("/memories/me.md", "x", "c1"),
              ToolMessage("개인정보", tool_call_id="c1", status="error"), AIMessage(content="못 했어요")]
    other_file = [HumanMessage("x"), write_call("/notes.md", "x", "c1"), ToolMessage("ok", tool_call_id="c1")]
    assert memory_written({"messages": ok})
    assert not memory_written({"messages": failed}) and not memory_written({"messages": other_file})
    assert not memory_written({"messages": [*ok, HumanMessage("다음"), AIMessage(content="네")]})
