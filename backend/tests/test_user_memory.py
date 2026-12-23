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
from core.middleware.memory import EXTRACT_TOOL, UserMemoryBackend, UserMemoryMiddleware, memory_config, memory_problem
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
async def test_app_saves_agent_only_reads_and_user_manages_memory(db_sessions):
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

    def run(model, thread: str, memory: str = "write", *, extracted: str = MEMORY.none_answer, said: str = "기억해 줘"):
        def with_extractor(*args, **kwargs):
            stack = factory(*args, **kwargs)
            for middleware in stack:
                if isinstance(middleware, UserMemoryMiddleware):
                    middleware.extractor = lambda: scripted(AIMessage(content=extracted))
            return stack

        graph = build_agent(spec, tools=tools, resolve_model=lambda _: model, middleware=with_extractor, checkpointer=InMemorySaver())
        ctx = RunContext(principal, session_id=thread, agent_id=str(agent.id), run_id=thread, memory=memory)
        return runner.start(graph, thread_id=thread, ctx=ctx, inputs={"messages": [("user", said)]})

    async def memos():
        async with db_sessions() as session:
            return {r.agent_id: r.content for r in await session.scalars(select(UserMemory).where(UserMemory.user_id == user.id))}

    # 에이전트가 파일 도구로 적으려 해도 저장되지 않는다
    model = scripted(write_call("/memories/me.md", "- 우대 금리 0.5%p (근거: S-35.pptx)", "c1"), AIMessage(content="알겠어요"))
    outcome = await run(model, "t1")
    assert (await memos(), outcome.state["memory_result"]) == ({}, None)

    # 직원이 기억해 달라고 하면 답하기 전에 서버가 공통·에이전트 메모로 나눠 저장하고, 이번 답부터 그 메모가 들어온다
    outcome = await run(scripted(AIMessage(content="알겠어요")), "t2",
                        extracted=f"- 답 형식: 표\n- {MEMORY.agent_mark} 금액: 원 단위")
    assert outcome.reply == "알겠어요" and outcome.state["memory_result"] == {"saved": True, "reason": None}
    assert await memos() == {None: "- 답 형식: 표", agent.id: "- 금액: 원 단위"}
    assert outcome.state["memory_contents"] == {"/memories/me.md": "- 답 형식: 표", "/memories/agent.md": "- 금액: 원 단위"}

    # 다음 대화: 두 메모가 처음부터 들어온다. 시험(read)에서는 저장하지 않는다
    outcome = await run(scripted(AIMessage(content="네")), "t3", "read", extracted="- 답 형식: 줄글")
    assert outcome.state["memory_contents"] == {"/memories/me.md": "- 답 형식: 표", "/memories/agent.md": "- 금액: 원 단위"}
    assert outcome.state["memory_result"] is None

    # 같은 항목은 새 줄로 바뀌고, 개인정보가 들어가면 저장하지 않고 이유를 남긴다
    await run(scripted(AIMessage(content="네")), "t4", extracted="- 답 형식: 줄글\n- 직급: 과장")
    outcome = await run(scripted(AIMessage(content="네")), "t5", extracted="- 연락처: 010-1234-5678")
    assert outcome.state["memory_result"] == {"saved": False, "reason": MEMORY.blocked_text}
    assert (await memos())[None] == "- 답 형식: 줄글\n- 직급: 과장"
    async with db_sessions() as session:
        audits = (await session.scalars(select(AuditLog).where(
            AuditLog.event_type == "memory_write", AuditLog.user_id == user.id, AuditLog.id > audit_start).order_by(AuditLog.id))).all()
    assert [a.executed for a in audits] == [True, True, True, False] and {a.tool_name for a in audits} == {EXTRACT_TOOL}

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
                (None, "- 답 형식: 줄글\n- 직급: 과장"), ({"id": agent.id, "name": "기억 시험"}, "- 금액: 원 단위")]
            put = await client.put("/api/me/memories/common", json={"content": "- 표로, 짧게"})
            assert (put.status_code, put.json()["content"], put.json()["updated_via"]) == (200, "- 표로, 짧게", "user")
            assert (await client.put("/api/me/memories/common", json={"content": "a@b.com"})).status_code == 422
            assert (await client.put("/api/me/memories/agents/999999", json={"content": "x"})).status_code == 404
            assert (await client.delete(f"/api/me/memories/agents/{agent.id}")).status_code == 204
            assert [m["content"] for m in (await client.get("/api/me/memories")).json()] == ["- 표로, 짧게"]
    finally:
        app.dependency_overrides.pop(get_session)


class NoMemos(UserMemoryBackend):
    """DB 없이: 저장된 메모가 없는 기억 저장소."""

    async def adownload_files(self, paths):
        from deepagents.backends.protocol import FileDownloadResponse

        return [FileDownloadResponse(path=p, content=None, error="file_not_found") for p in paths]


async def test_reply_does_not_show_memory_paths():
    from langchain.agents import create_agent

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


def test_split_lines_sends_marked_lines_to_agent_memo():
    from core.middleware.memory import split_lines

    text = "적을 줄:\n- 직급: 과장\n- [이 에이전트] 답 형식: 표\n[이 에이전트] - 금액: 원 단위"
    assert split_lines(text, "[이 에이전트]") == {"me.md": ["- 직급: 과장"], "agent.md": ["- 답 형식: 표", "- 금액: 원 단위"]}


async def test_saves_only_what_the_employee_asked_to_remember():
    from langchain.agents import create_agent
    from langchain_core.messages import HumanMessage

    from permission.contracts import Principal

    class Saved(NoMemos):
        """저장 대신 받은 줄을 모은다."""

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.merged: dict[str, list[str]] = {}

        async def amerge(self, name, lines):
            self.merged[name] = list(lines)

    async def run(said="표로 받는 걸 좋아해. 기억해 줘", extracted="- 답 형식: 표", *, before=(), question=None, memory="write", fail=False):
        backend, heard = Saved(MEMORY, sessions=None), []

        class Extractor:
            async def ainvoke(self, messages):
                heard.append(messages[-1].text)
                if fail:
                    raise RuntimeError("모델 서버 꺼짐")
                return AIMessage(content=extracted)

        agent = create_agent(model=scripted(AIMessage(content="문서 요약: 금리 0.5%p")), tools=[],
                             middleware=[UserMemoryMiddleware(backend, extractor=Extractor)], context_schema=RunContext)
        ctx = RunContext(Principal(user_id="G1002"), session_id="t", agent_id="1", run_id="t", memory=memory, question=question)
        state = await agent.ainvoke({"messages": [*before, HumanMessage(said)]}, context=ctx)
        assert state["messages"][-1].text == "문서 요약: 금리 0.5%p"  # 저장이 어떻게 되든 답은 그대로
        return backend.merged, state["memory_result"], heard

    saved = {"saved": True, "reason": None}
    merged, result, heard = await run()
    assert (merged, result) == ({"me.md": ["- 답 형식: 표"]}, saved)
    assert heard == ["[이번 말] 표로 받는 걸 좋아해. 기억해 줘"]  # 에이전트의 답은 뽑는 모델에 가지 않는다
    # 앞서 한 말은 직원 것만 같이 준다 (답·대화 요약 제외). 첨부 안내가 붙은 말은 question 으로 바꿔 준다
    summary = HumanMessage("요약: S-35.pptx", additional_kwargs={"lc_source": "summarization"})
    _, _, heard = await run("이렇게 기억해 줘 [첨부 a.pdf]", before=[summary, HumanMessage("표로 보여 줘"), AIMessage(content="| 금리 |")],
                            question="이렇게 기억해 줘")
    assert heard == ["[앞서 한 말] 표로 보여 줘\n[이번 말] 이렇게 기억해 줘"]
    # 기억해 달라는 말이 없거나 시험 대화면 뽑지 않고, 기억할 것이 없으면 저장하지 않는다
    assert await run("실적 엑셀 표 만들어줘") == ({}, None, [])
    assert await run(memory="read") == ({}, None, [])
    assert (await run(extracted=MEMORY.none_answer))[:2] == ({}, None)
    # 뽑는 모델이 실패해도 실행은 끝나고, 저장하지 못했다고 알린다
    assert (await run(fail=True))[:2] == ({}, {"saved": False, "reason": MEMORY.failed_text})


async def test_model_answers_after_saving_and_knows_the_result():
    """저장이 먼저다: 답하는 모델은 방금 저장한 메모와 저장 결과를 보고 답한다. 같은 대화의 다음 차례에는 결과가 남지 않는다."""
    from langchain.agents import create_agent
    from langchain_core.messages import HumanMessage
    from langgraph.checkpoint.memory import InMemorySaver

    from permission.contracts import Principal

    class Memos(NoMemos):
        """DB 없이: 넣은 줄이 바로 메모가 되는 저장소."""

        content, problem = "", None

        async def adownload_files(self, paths):
            found = await super().adownload_files(paths)
            if self.content:
                found[0].content, found[0].error = self.content.encode("utf-8"), None
            return found

        async def amerge(self, name, lines):
            if self.problem is None:
                self.content = "\n".join(lines)
            return self.problem

    class Extractor:
        async def ainvoke(self, messages):
            return AIMessage(content="- 답 형식: 표")

    model = scripted(*[AIMessage(content=str(n)) for n in range(3)])
    seen: list[str] = []

    class Spy(UserMemoryMiddleware):
        async def awrap_model_call(self, request, handler):
            async def heard(prepared):
                seen.append(prepared.system_message.text)
                return await handler(prepared)
            return await super().awrap_model_call(request, heard)

    backend = Memos(MEMORY, sessions=None)
    agent = create_agent(model=model, tools=[], middleware=[Spy(backend, extractor=Extractor)], context_schema=RunContext,
                         checkpointer=InMemorySaver())
    ctx = RunContext(Principal(user_id="G1002"), session_id="t", agent_id="1", run_id="t", memory="write")
    for said in ("금리가 뭐야?", "표로 받는 걸 좋아해. 기억해 줘", "고마워"):
        await agent.ainvoke({"messages": [HumanMessage(said)]}, {"configurable": {"thread_id": "t"}}, context=ctx)
    before, saved, after = seen
    assert "- 답 형식: 표" not in before and MEMORY.saved_note not in before
    assert "- 답 형식: 표" in saved and MEMORY.saved_note in saved
    assert "- 답 형식: 표" in after and MEMORY.saved_note not in after

    backend.problem, model_failed = MEMORY.blocked_text, scripted(AIMessage(content="네"))
    agent = create_agent(model=model_failed, tools=[], middleware=[Spy(backend, extractor=Extractor)], context_schema=RunContext)
    await agent.ainvoke({"messages": [HumanMessage("이 번호 기억해 줘")]}, context=ctx)
    assert MEMORY.failed_note.format(reason=MEMORY.blocked_text) in seen[-1] and MEMORY.saved_note not in seen[-1]
