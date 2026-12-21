from contextlib import asynccontextmanager
from secrets import token_urlsafe

from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import func, select, update

from agents.deep.builder import AgentSpec, build_agent
from app.main import app
from app.services.auth import hash_password, principal_for
from app.services.runs import DbApprovalStore, Runner
from core.middleware.memory import UserMemoryBackend, memory_config, memory_problem
from core.middleware.stack import (
    GuardDeps,
    MiddlewareChoice,
    load_middleware_config,
    middleware_factory,
)
from core.models import load_catalog
from core.run_context import RunContext
from db.engine import get_session
from db.models import Agent, AuditLog, User, UserMemory
from db.seed_org import seed_org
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
        await seed_org(session)
        await session.execute(update(User).where(User.login_id == "G1002").values(
            password_hash=hash_password(password), failed_login_count=0, locked_until=None))
        user = await session.scalar(select(User).where(User.login_id == "G1002"))
        agent = Agent(owner_user_id=user.id, name="기억 시험", draft_spec={})
        session.add(agent)
        await session.commit()
        principal = await principal_for(session, user)
        # 감사 로그는 지우지 않는 표라 공용 DB 에 예전 실행의 기록이 남아 있을 수 있다: 이번 시험 뒤의 기록만 본다
        audit_start = await session.scalar(select(func.coalesce(func.max(AuditLog.id), 0)))

    @asynccontextmanager
    async def sessions():
        async with db_sessions() as session:
            yield session

    tools = make_tools([])
    stores = build_permission_stores(load_permission_config(), sessions)
    guards = GuardDeps(checker=stores.checker, audit=stores.audit, tools=tools, doc_grades=stores.doc_grades,
                       memory=UserMemoryBackend(MEMORY, sessions))
    factory = middleware_factory(CONFIG, guards, load_catalog())
    spec = AgentSpec(name="기억", system_prompt="", middleware=(MiddlewareChoice("user_memory"),))  # 예전 선택은 무시되고 기억은 그대로 붙는다
    runner = Runner(DbApprovalStore(sessions))

    def run(model, thread: str, memory: str):
        graph = build_agent(spec, tools=tools, resolve_model=lambda _: model, middleware=factory, checkpointer=InMemorySaver())
        ctx = RunContext(principal, session_id=thread, agent_id=str(agent.id), run_id=thread, memory=memory)
        return runner.start(graph, thread_id=thread, ctx=ctx, inputs={"messages": [("user", "기억해 줘")]})

    # 채팅: 공통·에이전트 메모를 쓰고, 개인정보가 든 쓰기는 막힌다
    model = scripted(write_call("/memories/me.md", "- 보고서는 표로", "c1"),
                     write_call("/memories/agent.md", "- 금액은 원 단위", "c2"),
                     write_call("/memories/me.md", "- 보고서는 표로\n- 연락처 010-1234-5678", "c3"),
                     AIMessage(content="기억했어요"))
    outcome = await run(model, "t1", "write")
    assert outcome.reply == "기억했어요"
    async with db_sessions() as session:
        rows = {r.agent_id: r for r in (await session.scalars(select(UserMemory).where(UserMemory.user_id == user.id))).all()}
        audits = (await session.scalars(select(AuditLog).where(
            AuditLog.event_type == "memory_write", AuditLog.user_id == user.id, AuditLog.id > audit_start).order_by(AuditLog.id))).all()
    assert (rows[None].content, rows[agent.id].content, rows[None].updated_via) == ("- 보고서는 표로", "- 금액은 원 단위", "agent")
    assert [a.executed for a in audits] == [True, True, False] and audits[-1].reason == MEMORY.blocked_text

    # 다음 대화: 두 메모가 처음부터 들어오고, 시험(read)에서는 고칠 수 없다
    model = scripted(write_call("/memories/me.md", "- 바꿈", "c4"), AIMessage(content="못 바꿨어요"))
    outcome = await run(model, "t2", "read")
    assert outcome.state["memory_contents"] == {"/memories/me.md": "- 보고서는 표로", "/memories/agent.md": "- 금액은 원 단위"}
    tool_results = [m.content for m in outcome.state["messages"] if m.type == "tool"]
    assert any(MEMORY.readonly_text in str(c) for c in tool_results)

    # write_file 로 있는 메모를 통째로 덮으면 막고, 뒤에 덧붙이는 것은 받는다
    model = scripted(write_call("/memories/me.md", "/memories/me.md", "c5"),
                     write_call("/memories/me.md", "- 보고서는 표로\n- 결론 먼저", "c6"), AIMessage(content="기억했어요"))
    outcome = await run(model, "t3", "write")
    tool_results = [str(m.content) for m in outcome.state["messages"] if m.type == "tool"]
    assert MEMORY.overwrite_text in tool_results[0] and MEMORY.overwrite_text not in tool_results[1]
    async with db_sessions() as session:
        common = await session.scalar(select(UserMemory.content).where(UserMemory.user_id == user.id, UserMemory.agent_id.is_(None)))
    assert common == "- 보고서는 표로\n- 결론 먼저"

    # 모델이 말로만 답하면, 끝난 뒤(after_agent) 뽑은 줄을 서버가 DB 에 직접 넣는다 (감사 로그 이름 memory_extract)
    from core.middleware.memory import EXTRACT_TOOL, UserMemoryMiddleware

    extracted = scripted(AIMessage(content="- 직급: 과장\n- 결론 먼저"))

    def with_extractor(*args, **kwargs):
        stack = factory(*args, **kwargs)
        for middleware in stack:
            if isinstance(middleware, UserMemoryMiddleware):
                middleware.extractor = lambda: extracted
        return stack

    graph = build_agent(spec, tools=tools, resolve_model=lambda _: scripted(AIMessage(content="알겠어요")),
                        middleware=with_extractor, checkpointer=InMemorySaver())
    ctx = RunContext(principal, session_id="t4", agent_id=str(agent.id), run_id="t4", memory="write")
    outcome = await runner.start(graph, thread_id="t4", ctx=ctx, inputs={"messages": [("user", "나 과장 됐어. 기억해 줘")]})
    assert outcome.reply == "알겠어요"
    async with db_sessions() as session:
        common = await session.scalar(select(UserMemory.content).where(UserMemory.user_id == user.id, UserMemory.agent_id.is_(None)))
        last = await session.scalar(select(AuditLog).where(AuditLog.event_type == "memory_write", AuditLog.user_id == user.id,
                                                           AuditLog.id > audit_start).order_by(AuditLog.id.desc()).limit(1))
    assert common == "- 보고서는 표로\n- 결론 먼저\n- 직급: 과장"
    assert (last.tool_name, last.executed) == (EXTRACT_TOOL, True)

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
                (None, "- 보고서는 표로\n- 결론 먼저\n- 직급: 과장"), ({"id": agent.id, "name": "기억 시험"}, "- 금액은 원 단위")]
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

    from core.middleware.memory import memory_written

    ok = [HumanMessage("기억해"), write_call("/memories/me.md", "x", "c1"), ToolMessage("Updated", tool_call_id="c1"),
          AIMessage(content="기억했어요")]
    failed = [HumanMessage("기억해"), write_call("/memories/me.md", "x", "c1"),
              ToolMessage("개인정보", tool_call_id="c1", status="error"), AIMessage(content="못 했어요")]
    other_file = [HumanMessage("x"), write_call("/notes.md", "x", "c1"), ToolMessage("ok", tool_call_id="c1")]
    assert memory_written(ok)
    assert not memory_written(failed) and not memory_written(other_file)
    assert not memory_written([*ok, HumanMessage("다음"), AIMessage(content="네")])


class NoMemos(UserMemoryBackend):
    """DB 없이: 저장된 메모가 없는 기억 저장소."""

    async def adownload_files(self, paths):
        from deepagents.backends.protocol import FileDownloadResponse

        return [FileDownloadResponse(path=p, content=None, error="file_not_found") for p in paths]


async def test_reply_does_not_show_memory_paths():
    from langchain.agents import create_agent

    from core.middleware.memory import UserMemoryMiddleware
    from permission.contracts import Principal

    model = scripted(AIMessage(content="손채영입니다. (/memories/me.md 에 이름이 저장되어 있어요.) 내 메모(/memories/me.md)에는 부서가 없어요. /memories/agent.md 확인"))
    agent = create_agent(model=model, tools=[], middleware=[UserMemoryMiddleware(NoMemos(MEMORY, sessions=None))],
                         context_schema=RunContext)
    ctx = RunContext(Principal(user_id="G1002"), session_id="t", agent_id="1", run_id="t", memory="write")
    state = await agent.ainvoke({"messages": [("user", "내 이름이 뭐야?")]}, context=ctx)
    assert state["messages"][-1].text == "손채영입니다. 내 메모에는 부서가 없어요. 메모 확인"


def test_merge_lines_replaces_same_item_and_appends_the_rest():
    from core.middleware.memory import merge_lines

    memo = "- 이름: 김수신\n- 직급: 대리"
    assert merge_lines(memo, ["- 직급: 과장", "- 답 형식: 표"]) == "- 이름: 김수신\n- 직급: 과장\n- 답 형식: 표"
    assert merge_lines(memo, ["- 이름: 김수신"]) == memo  # 이미 있는 줄은 넘긴다
    assert merge_lines("", ["- 표로 받기"]) == "- 표로 받기"


async def test_after_agent_extracts_and_saves_when_asked_and_model_did_not_save():
    from langchain.agents import create_agent
    from langchain_core.tools import tool

    from core.middleware.memory import SOURCES, UserMemoryMiddleware
    from permission.contracts import Principal

    class Saved(NoMemos):
        """저장 대신 받은 줄을 모은다."""

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.merged: list[list[str]] = []

        async def amerge(self, lines):
            self.merged.append(list(lines))

    @tool
    def write_file(file_path: str, content: str) -> str:
        """deepagents 파일 도구 대신: 받은 것만 돌려준다."""
        return f"Updated file {file_path}"

    async def run(answers, extracted="- 답 형식: 표", *, said="표로 받는 걸 좋아해. 기억해 줘", memory="write", fail=False):
        backend = Saved(MEMORY, sessions=None)
        extractor = scripted(AIMessage(content=extracted))
        calls = []

        def make():
            calls.append(1)
            if fail:
                raise RuntimeError("모델 서버 꺼짐")
            return extractor

        agent = create_agent(model=scripted(*answers), tools=[write_file],
                             middleware=[UserMemoryMiddleware(backend, extractor=make)], context_schema=RunContext)
        ctx = RunContext(Principal(user_id="G1002"), session_id="t", agent_id="1", run_id="t", memory=memory)
        state = await agent.ainvoke({"messages": [("user", said)]}, context=ctx)
        return state["messages"][-1].text, backend.merged, len(calls)

    # 기억해 달라고 했는데 모델이 말로만 답함 → 끝난 뒤 뽑아서 서버가 저장. 직원에게 간 답은 그대로
    assert await run([AIMessage(content="알겠습니다.")]) == ("알겠습니다.", [["- 답 형식: 표"]], 1)
    # 뽑을 것이 없다고 하면 저장하지 않는다
    assert (await run([AIMessage(content="알겠습니다.")], extracted=MEMORY.none_answer))[1] == []
    # 모델이 이번 차례에 직접 저장했으면 뽑지 않는다
    saved = [AIMessage(content="", tool_calls=[{"name": "write_file", "args": {"file_path": SOURCES[0], "content": "- 표"},
                                                 "id": "w1", "type": "tool_call"}]), AIMessage(content="기억해 둘게요.")]
    assert (await run(saved))[1:] == ([], 0)
    # 기억해 달라는 말이 없거나, 기억을 고칠 수 없는 실행(시험 대화)이면 뽑지 않는다
    assert (await run([AIMessage(content="엑셀 파일을 저장했어요.")], said="실적 엑셀 표 만들어줘"))[1:] == ([], 0)
    assert (await run([AIMessage(content="알겠습니다.")], memory="read"))[1:] == ([], 0)
    # 추출 모델이 실패해도 실행은 끝난다 (저장만 건너뜀)
    assert await run([AIMessage(content="알겠습니다.")], fail=True) == ("알겠습니다.", [], 1)
