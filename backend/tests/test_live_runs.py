import asyncio
import json
from contextlib import asynccontextmanager
from contextvars import ContextVar
from secrets import token_urlsafe
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from agents.workflow.compiler import EditorGraph, Parts, compile_workflow, load_workflow_config
from app.main import app
from app.routers.runs import _can_watch
from app.services.agent_execution import AgentExecution
from app.services.attachments import unreadable_docs
from app.services.auth import hash_password
from app.services.live_runs import LiveRuns, ThreadEvents, notify_approvers
from app.services.runs import DbApprovalStore, Runner
from core.middleware.stack import GuardDeps, load_middleware_config, middleware_factory
from core.models import load_catalog
from core.tools.registry import tool_registry
from db.engine import get_session
from db.models import (
    Agent, AgentVersion, ApprovalRequest, AuditLog, ChatSession, Doc, DocVersion, Notification, User, Workflow, WorkflowRun,
)
from db.seed_org import seed_org
from db.seed_department_policy import seed_department_policy
from permission.store import build_permission_stores, load_permission_config
from tests.conftest import needs_db
from tests.fakes import make_tools, scripted


def editor_graph(*middle: dict, edges: list[tuple[str, str]]) -> dict:
    """프론트 편집기 그래프 모양 (start → … → end)."""
    nodes = [{"id": "start", "type": "start", "position": {"x": 0, "y": 0},
              "data": {"label": "시작", "trigger": {"type": "manual"}}},
             *middle,
             {"id": "end", "type": "end", "position": {"x": 0, "y": 0}, "data": {"label": "종료", "outputs": []}},
             {"id": "memo", "type": "note", "position": {"x": 0, "y": 0}, "data": {"label": "메모", "text": ""}}]
    return {"inputs": [{"key": "month", "type": "string", "description": ""}], "nodes": nodes,
            "edges": [{"id": f"e{i}", "source": s, "target": t} for i, (s, t) in enumerate(edges)]}


def agent_node(node_id: str, agent_id: int) -> dict:
    return {"id": node_id, "type": "agent", "position": {"x": 0, "y": 0},
            "data": {"label": node_id, "agent_id": agent_id, "version_no": 1, "task": "{{input.month}} 정리",
                     "outputs": []}}


async def test_thread_events_replay_then_follow_and_reset():
    events = ThreadEvents()
    events.publish("t", {"type": "run_started"})
    events.publish("t", {"type": "old"})
    events.publish("t", {"type": "run_started"}, reset=True)  # 새 실행은 기록을 비운다
    stream = events.stream("t")
    first_id, first = await anext(stream)
    assert first == {"type": "run_started"}
    pending = asyncio.ensure_future(anext(stream))
    await asyncio.sleep(0)
    events.publish("t", {"type": "run_finished"})
    last_id, last = await pending
    assert last == {"type": "run_finished"} and last_id > first_id
    await stream.aclose()

    # 끝난 실행은 처음 연결에 다시 주지 않고, 다시 연결(after)하면 놓친 것만 준다
    fresh = events.stream("t")
    pending = asyncio.ensure_future(anext(fresh))
    await asyncio.sleep(0)
    assert not pending.done()
    pending.cancel()
    resumed = events.stream("t", after=first_id)
    assert await anext(resumed) == (last_id, {"type": "run_finished"})
    await resumed.aclose()


async def test_stop_cancels_only_the_requested_thread():
    live = LiveRuns(None)
    live._spawn("first", asyncio.sleep(3600))
    live._spawn("second", asyncio.sleep(3600))
    try:
        await live.stop("first")
        assert not live.running("first")
        assert live.running("second")
        assert (await events_until_finished(live, "first"))[-1]["status"] == "cancelled"
    finally:
        await live.stop("second")


def request_scoped(db_sessions):
    """요청 안에서는 그 요청의 세션을, 뒤에서 도는 실행(빈 컨텍스트)은 따로 연 세션을 쓴다 (같은 되돌리는 트랜잭션)."""
    request_db: ContextVar[AsyncSession | None] = ContextVar("request_db", default=None)

    async def test_session():
        async with db_sessions() as session:
            token = request_db.set(session)
            try:
                yield session
            finally:
                request_db.reset(token)

    @asynccontextmanager
    async def graph_sessions():
        if (session := request_db.get()) is not None:
            yield session
        else:
            async with db_sessions() as session:
                yield session

    return test_session, graph_sessions


async def events_until_finished(live: LiveRuns, thread_id: str, runs: int = 1) -> list[dict]:
    """기록을 처음부터 받아 run_finished 가 runs 번 나올 때까지 모은다."""
    out = []
    async with asyncio.timeout(30):
        async for item in live.events.stream(thread_id, after=0):
            if item is not None:
                out.append(item[1])
                if sum(e["type"] == "run_finished" for e in out) == runs:
                    return out
    return out


@asynccontextmanager
async def serving(db_sessions, tools, model):
    """이 툴·모델로 도는 서버. (LiveRuns, 로그인한 클라이언트를 여는 함수)를 준다."""
    test_session, graph_sessions = request_scoped(db_sessions)
    stores = build_permission_stores(load_permission_config(), graph_sessions, unreadable=unreadable_docs)
    guards = GuardDeps(checker=stores.checker, audit=stores.audit, tools=tools, doc_grades=stores.doc_grades)
    execution = AgentExecution(tools, lambda _: model, middleware_factory(load_middleware_config(), guards, load_catalog()),
                               InMemorySaver(), Runner(DbApprovalStore(graph_sessions)))
    live = LiveRuns(execution, sessions=graph_sessions)
    app.dependency_overrides[get_session] = test_session
    app.state.live_runs, app.state.agent_execution = live, execution
    clients: list[AsyncClient] = []

    async def login(login_id: str) -> AsyncClient:
        password = token_urlsafe(24)
        async with db_sessions() as session:
            await session.execute(update(User).where(User.login_id == login_id).values(
                password_hash=hash_password(password), failed_login_count=0, locked_until=None))
            await session.commit()
        clients.append(AsyncClient(transport=ASGITransport(app=app), base_url="https://test"))
        assert (await clients[-1].post("/api/auth/login", json={"login_id": login_id, "password": password})).status_code == 200
        return clients[-1]

    try:
        yield live, login
    finally:
        app.dependency_overrides.pop(get_session)
        app.state.live_runs = app.state.agent_execution = None
        for client in clients:
            await client.aclose()


def calls(name: str, args: dict, call_id: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id, "type": "tool_call"}])


@needs_db
async def test_chat_stops_when_a_document_it_read_is_no_longer_readable(db_sessions):
    """대화에 남은 검색 결과를 모델이 다시 읽으므로, 부서를 옮기거나 문서가 지워지면 보내기·시험 대화·승인 뒤 이어 가기를 모두 막는다.
    지난 대화 읽기는 되고, 다시 볼 수 있게 되면 이어 갈 수 있다. 본인이 올린 첨부는 기한이 지나 지워져도 막지 않는다."""
    async with db_sessions() as session:
        await seed_org(session)
        await session.execute(text("""INSERT INTO policy_rule (policy_rule_id, priority, tool, decision, reason)
            VALUES ('t-ask-send', 0, 'send_mail', 'ask', '확인'), ('t-search', 1, 'search_doc', 'allow', '검색')"""))
        user = await session.scalar(select(User).where(User.login_id == "G1002"))
        elsewhere = await session.scalar(select(User.dept_id).where(User.login_id == "H1002"))
        home = user.dept_id
        doc = Doc(title="부서 문서", category="기타", scope="dept", security_grade=1, owner_user_id=user.id, owner_dept_id=home)
        spec = {"name": "검색", "system_prompt": "", "model_id": None, "tools": ["search_doc", "send_mail"], "subagents": [],
                "middleware": []}
        agent = Agent(owner_user_id=user.id, name="검색", draft_spec=spec)
        session.add_all([doc, agent])
        await session.flush()
        session.add_all([AgentVersion(agent_id=agent.id, version_no=1, spec=spec),
                         DocVersion(doc_id=doc.id, version=1, file_name="a.txt", mime_type="text/plain", storage_path="t/none",
                                    sha256="0" * 64, status="ready")])
        await session.commit()

    executed: list[str] = []
    tools = make_tools(executed)

    @tool
    def search_doc(query: str) -> str:
        """사내 문서를 검색한다."""
        return json.dumps({"matches": [{"doc_id": str(doc.id), "preview": "부서만 아는 수치"}]}, ensure_ascii=False)

    search_doc.metadata = tools["search_doc"].metadata
    tools["search_doc"] = search_doc
    find = calls("search_doc", {"query": "수치"}, "s1")
    model = scripted(find, AIMessage(content="첫 답"), find, AIMessage(content="시험 답"), AIMessage(content="이어서 답"),
                     AIMessage(content="첨부 답"), calls("send_mail", {"to": "x"}, "m1"), AIMessage(content="보냈어요"))

    async def change(table, row_id: int, **values) -> None:
        async with db_sessions() as session:
            await session.execute(update(table).where(table.id == row_id).values(**values))
            await session.commit()

    async with serving(db_sessions, tools, model) as (live, login):
        client = await login("G1002")
        chat = (await client.post("/api/chat/sessions", json={"agent_id": agent.id})).json()["id"]
        url, test_url = f"/api/chat/sessions/{chat}/messages", f"/api/agents/{agent.id}/test-runs"

        async def send(status: int) -> str:
            sent = await client.post(url, json={"text": "더 알려줘"})
            assert sent.status_code == status
            if status == 202:
                return (await events_until_finished(live, chat))[-1]["status"]
            return sent.json()["detail"]

        assert await send(202) == "completed"
        test = (await client.post(test_url, json={"message": "찾아줘"})).json()["thread_id"]
        assert (await events_until_finished(live, test))[-1]["status"] == "completed"

        await change(User, user.id, dept_id=elsewhere)
        assert "지금 볼 수 없는" in await send(403)
        assert (await client.post(test_url, json={"message": "또", "thread_id": test})).status_code == 403
        assert len((await client.get(url)).json()) == 2  # 지난 대화는 읽힌다
        await change(User, user.id, dept_id=home)
        assert await send(202) == "completed"
        await change(Doc, doc.id, status="deleted")
        assert "지금 볼 수 없는" in await send(403)
        await change(Doc, doc.id, scope="personal")
        assert await send(202) == "completed"

        await change(Doc, doc.id, scope="dept", status="active")
        assert await send(202) == "waiting"  # 메일 승인을 기다리는 동안 부서를 옮긴다
        await change(User, user.id, dept_id=elsewhere)
        (approval,) = (await client.get("/api/approvals?box=to_decide&status=pending")).json()
        assert (await client.post(f"/api/approvals/{approval['id']}/decision", json={"outcome": "approved"})).status_code == 200
        last = (await events_until_finished(live, chat, runs=2))[-1]
        assert last["status"] == "failed" and "지금 볼 수 없는" in last["error"] and executed == []


@needs_db
async def test_missing_tool_is_named_and_past_chat_stays_readable(db_sessions):
    """도구 서버를 꺼 도구가 없어지면: 지난 대화는 읽히고, 보내기·시험·게시·워크플로 실행은 어느 도구 때문인지 알려 주며 막는다."""
    async with db_sessions() as session:
        await seed_org(session)
        await session.execute(text("INSERT INTO policy_rule (policy_rule_id, priority, tool, decision, reason)"
                                   " VALUES ('t-ask-send', 0, 'send_mail', 'ask', '확인')"))
        user = await session.scalar(select(User).where(User.login_id == "G1002"))
        spec = {"name": "메일", "system_prompt": "", "model_id": None, "tools": ["send_mail"], "subagents": [], "middleware": []}
        mailer = Agent(owner_user_id=user.id, name="메일", draft_spec=spec)
        session.add(mailer)
        await session.flush()
        parent = Agent(owner_user_id=user.id, name="맡기기", draft_spec={
            **spec, "tools": [], "subagents": [{"agent_id": mailer.id, "version_no": 1}]})
        session.add_all([parent, AgentVersion(agent_id=mailer.id, version_no=1, spec=spec)])
        await session.commit()

    tools = make_tools([])
    model = scripted(AIMessage(content="첫 답"), calls("send_mail", {"to": "x"}, "m1"), AIMessage(content="보냈어요"))
    async with serving(db_sessions, tools, model) as (live, login):
        client = await login("G1002")
        chat = (await client.post("/api/chat/sessions", json={"agent_id": mailer.id})).json()["id"]
        url = f"/api/chat/sessions/{chat}/messages"
        for turn in (1, 2):  # 두 번째는 메일 승인을 기다리며 멈춘다
            assert (await client.post(url, json={"text": "메일 써줘"})).status_code == 202
            await events_until_finished(live, chat)
        workflow = (await client.post("/api/workflows", json={"name": "메일"})).json()["id"]
        graph = editor_graph(agent_node("보내기", mailer.id), edges=[("start", "보내기"), ("보내기", "end")])
        await client.put(f"/api/workflows/{workflow}", json={"name": "메일", "draft_graph": graph})
        assert (await client.post(f"/api/workflows/{workflow}/releases", json={})).status_code == 201

        before, gone = (await client.get(url)).json(), tools.pop("send_mail")
        assert [m["content"] for m in before] == ["메일 써줘", "첫 답", "메일 써줘"]  # 기다리는 답을 멈춘 것으로 보이지 않는다
        assert (await client.get(url)).json() == before
        blocked = [await client.post(path, json=body) for path, body in (
            (url, {"text": "또 써줘"}), (f"/api/agents/{mailer.id}/test-runs", {"message": "써줘"}),
            (f"/api/agents/{mailer.id}/publish", {}), (f"/api/agents/{parent.id}/publish", {}),
            (f"/api/workflows/{workflow}/runs", {"inputs": {"month": "3월"}}))]
        assert [r.status_code for r in blocked] == [422] * 5
        assert all(r.json()["detail"].endswith("지금 쓸 수 없는 도구가 있습니다: send_mail") for r in blocked)
        assert blocked[-1].json()["detail"].startswith("보내기: ")  # 워크플로는 어느 단계인지도

        tools["send_mail"] = gone
        assert (await client.post(f"/api/agents/{parent.id}/publish", json={})).status_code == 201


@needs_db
async def test_approval_after_the_requester_left_ends_the_run_and_tells_the_approver(db_sessions):
    """승인을 기다리는 동안 요청자의 계정이 꺼지면 이어서 실행하지 않는다. '대기 중'으로 남기지 않고 승인한 사람에게 이유를 알린다."""
    async with db_sessions() as session:
        await seed_org(session)
        await session.execute(text("INSERT INTO policy_rule (policy_rule_id, priority, tool, decision, reason)"
                                   " VALUES ('t-ask-send', 0, 'send_mail', 'ask', '확인')"))
        me, boss = [await session.scalar(select(User).where(User.login_id == login)) for login in ("G1002", "H1002")]
        spec = {"name": "메일", "system_prompt": "", "model_id": None, "tools": ["send_mail"], "subagents": [], "middleware": []}
        agent = Agent(owner_user_id=me.id, name="메일", draft_spec=spec)
        session.add(agent)
        await session.flush()
        session.add(AgentVersion(agent_id=agent.id, version_no=1, spec=spec))
        await session.commit()

    executed: list[str] = []
    model = scripted(*[calls("send_mail", {"to": "x"}, f"m{n}") for n in range(2)])
    async with serving(db_sessions, make_tools(executed), model) as (live, login):
        client, approver = await login("G1002"), await login("H1002")
        chat = (await client.post("/api/chat/sessions", json={"agent_id": agent.id})).json()["id"]
        await client.post(f"/api/chat/sessions/{chat}/messages", json={"text": "메일 써줘"})
        test = (await client.post(f"/api/agents/{agent.id}/test-runs", json={"message": "메일 써줘"})).json()["thread_id"]
        workflow = (await client.post("/api/workflows", json={"name": "보고"})).json()["id"]
        ask = {"id": "ask", "type": "approval", "position": {"x": 0, "y": 0},
               "data": {"label": "부서장 확인", "approver_user_id": boss.id, "message": "진행할까요?"}}
        graph = editor_graph(ask, edges=[("start", "ask")])
        graph["edges"] += [{"id": b, "source": "ask", "target": "end", "branch": b} for b in ("approved", "rejected")]
        await client.put(f"/api/workflows/{workflow}", json={"name": "보고", "draft_graph": graph})
        await client.post(f"/api/workflows/{workflow}/releases", json={})
        run = (await client.post(f"/api/workflows/{workflow}/runs", json={"inputs": {"month": "3월"}})).json()["thread_id"]
        for thread in (chat, test, run):
            assert (await events_until_finished(live, thread))[-1]["status"] == "waiting"
        async with db_sessions() as session:
            await session.execute(update(ApprovalRequest).values(approver_user_id=boss.id))
            await session.execute(update(User).where(User.id == me.id).values(is_active=False))
            await session.commit()

        waiting = (await approver.get("/api/approvals?box=to_decide&status=pending")).json()
        assert {a["thread_id"] for a in waiting} == {chat, test, run}
        for approval in waiting:
            assert (await approver.post(f"/api/approvals/{approval['id']}/decision", json={"outcome": "approved"})).status_code == 200
            last = (await events_until_finished(live, approval["thread_id"], runs=2))[-1]
            assert last["status"] == "failed" and "계정이 꺼져" in last["error"]
        async with db_sessions() as session:
            ended = await session.get(WorkflowRun, UUID(run))
            told = (await session.scalars(select(Notification).where(
                Notification.user_id == boss.id, Notification.title.startswith("승인한 일이 실행되지 않았어요")))).all()
        assert executed == [] and (ended.status, ended.output["stopped_at"]) == ("failed", "부서장 확인") and ended.finished_at
        assert len(told) == 3 and all("계정이 꺼져" in n.body for n in told)


@needs_db
async def test_runs_cut_off_by_a_restart_are_closed_but_waiting_ones_stay(db_sessions):
    """서버가 꺼지며 끊긴 실행만 '실패'로 끝낸다. 승인·대기를 기다리는 것은 다시 켠 서버가 이어 갈 수 있어 그대로 둔다."""
    async with db_sessions() as session:
        await seed_org(session)
        me = await session.scalar(select(User.id).where(User.login_id == "G1002"))
        workflow = Workflow(owner_user_id=me, name="아침 정리", draft_graph={})
        session.add(workflow)
        await session.flush()
        runs = {name: WorkflowRun(workflow_id=workflow.id, release_no=1, user_id=me, trigger=trigger, status=status, inputs={},
                                  graph_snapshot={"nodes": []})
                for name, trigger, status in (("도는 중", "schedule", "running"), ("승인 대기", "manual", "waiting"),
                                              ("이어 가던 중", "manual", "waiting"), ("끝남", "manual", "completed"), ("줄 섬", "manual", "queued"))}
        session.add_all(runs.values())
        await session.flush()
        session.add_all([ApprovalRequest(kind="workflow_step", thread_id=str(runs[name].id), interrupt_id="i", requester_user_id=me,
                                         title="확인", payload={}, status=status)
                         for name, status in (("승인 대기", "pending"), ("이어 가던 중", "approved"))])
        await session.commit()

    await LiveRuns(None, sessions=db_sessions).close_interrupted()
    async with db_sessions() as session:
        after = {name: await session.get(WorkflowRun, run.id) for name, run in runs.items()}
        told = (await session.scalars(select(Notification).where(Notification.user_id == me))).all()
    assert {name: run.status for name, run in after.items()} == {
        "도는 중": "failed", "승인 대기": "waiting", "이어 가던 중": "failed", "끝남": "completed", "줄 섬": "queued"}
    assert "서버가 다시 시작돼" in after["도는 중"].error and after["도는 중"].finished_at
    assert [n.payload["workflow_run_id"] for n in told] == [str(after["도는 중"].id)]  # 저절로 돈 실행은 알림함에도


@needs_db
async def test_only_the_requester_follows_run_events(db_sessions):
    """승인자는 승인함에서 결정만 한다. 요청한 직원의 대화나 워크플로 실행 이벤트는 받지 못한다."""
    async with db_sessions() as session:
        await seed_org(session)
        me, boss = [await session.scalar(select(User).where(User.login_id == login)) for login in ("G1002", "H1002")]
        chat, workflow = ChatSession(user_id=me.id), Workflow(owner_user_id=me.id, name="보고", draft_graph={})
        session.add_all([chat, workflow])
        await session.flush()
        run = WorkflowRun(workflow_id=workflow.id, release_no=1, user_id=me.id, trigger="manual", status="waiting", inputs={},
                          graph_snapshot={})
        session.add(run)
        await session.flush()
        session.add_all([ApprovalRequest(kind=kind, thread_id=str(thread.id), interrupt_id=kind, requester_user_id=me.id,
                                         approver_user_id=boss.id, title="승인", payload={})
                         for kind, thread in (("tool", chat), ("workflow_step", run))])
        await session.commit()

    async with serving(db_sessions, {}, None) as (live, login):
        approver = await login("H1002")
        assert len((await approver.get("/api/approvals?box=to_decide&status=pending")).json()) == 2
        for thread in (chat, run):
            assert (await approver.get(f"/api/threads/{thread.id}/events")).status_code == 404
            async with db_sessions() as session:
                assert await _can_watch(session, me, str(thread.id), live)
                assert not await _can_watch(session, boss, str(thread.id), live)


@needs_db
async def test_workflow_and_chat_run_in_background_and_stream_events(db_sessions):
    login_id = "G1002"
    password = token_urlsafe(24)
    async with db_sessions() as session:
        await seed_org(session)
        await seed_department_policy(session)
        await session.execute(update(User).where(User.login_id == login_id).values(
            password_hash=hash_password(password), failed_login_count=0, locked_until=None))
        user = await session.scalar(select(User).where(User.login_id == login_id))
        agents = [Agent(owner_user_id=user.id, name=name, draft_spec={}) for name in ("정리", "보고")]
        session.add_all(agents)
        await session.flush()
        session.add_all([AgentVersion(agent_id=a.id, version_no=1, spec={"name": a.name, "system_prompt": "답하세요."})
                         for a in agents])
        await session.commit()

    test_session, graph_sessions = request_scoped(db_sessions)

    tools = tool_registry([])
    stores = build_permission_stores(load_permission_config(), graph_sessions)
    guards = GuardDeps(checker=stores.checker, audit=stores.audit, tools=tools, doc_grades=stores.doc_grades)
    execution = AgentExecution(tools, lambda _: scripted(AIMessage(content="단계 완료")),
                               middleware_factory(load_middleware_config(), guards, load_catalog()),
                               InMemorySaver(), Runner(DbApprovalStore(graph_sessions)))
    live = LiveRuns(execution, sessions=graph_sessions)
    app.dependency_overrides[get_session] = test_session
    app.state.live_runs = live
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
            assert (await client.post("/api/auth/login", json={"login_id": login_id, "password": password})).status_code == 200

            created = (await client.post("/api/workflows", json={"name": "월간 보고"})).json()
            wid = created["id"]
            assert created["latest_release_no"] is None and created["draft_graph"]["nodes"] == []
            again = (await client.post("/api/workflows", json={"name": "월간 보고"})).json()
            assert again["id"] == wid  # 한 번도 저장하지 않은 빈 초안은 새로 만들지 않고 다시 쓴다
            graph = editor_graph(agent_node("n1", agents[0].id), agent_node("n2", agents[1].id),
                                 edges=[("start", "n1"), ("n1", "n2"), ("n2", "end")])
            saved = await client.put(f"/api/workflows/{wid}", json={"name": "월간 보고", "draft_graph": graph})
            assert saved.json()["draft_graph"] == graph
            # 두 창에서 같은 빈 초안을 열었다: 먼저 저장한 창은 되고, 그 전 내용을 고치던 창은 덮어쓸지 정해야 한다
            url, other = f"/api/workflows/{wid}", editor_graph(agent_node("n1", agents[1].id), edges=[("start", "n1"), ("n1", "end")])
            late = await client.put(url, json={"name": "월간 보고", "draft_graph": other, "base_updated_at": again["updated_at"]})
            assert late.status_code == 409 and (await client.get(url)).json()["draft_graph"] == graph
            assert again["updated_at"] == created["updated_at"]
            mine = await client.put(url, json={"name": "월간 보고", "draft_graph": graph, "base_updated_at": saved.json()["updated_at"]})
            assert mine.status_code == 200
            assert (await client.post(f"/api/workflows/{wid}/runs", json={"inputs": {}})).status_code == 409

            release = await client.post(f"/api/workflows/{wid}/releases", json={"note": "첫 배포"})
            assert release.status_code == 201 and release.json()["release_no"] == 1
            assert [w["latest_release_no"] for w in (await client.get("/api/workflows")).json() if w["id"] == wid] == [1]

            started = await client.post(f"/api/workflows/{wid}/runs", json={"inputs": {"month": "2027-01"}})
            assert started.status_code == 202
            thread = started.json()["thread_id"]
            events = await events_until_finished(live, thread)
            assert events[0]["type"] == "run_started" and events[-1] == {"type": "run_finished", "status": "completed"}
            nodes = [(e["node_id"], e["status"]) for e in events if e["type"] == "node"]
            # 도는 동안 칸마다 시작·끝을 차례로 알리고, 끝나면 모든 칸 값을 한 번 더 보낸다
            assert [node_id for node_id, status in nodes if status == "running"] == ["start", "n1", "n2", "end"]
            assert nodes[-4:] == [("start", "done"), ("n1", "done"), ("n2", "done"), ("end", "done")]

            bad = editor_graph(agent_node("n1", agents[0].id), {"id": "w", "type": "wait", "position": {"x": 0, "y": 0},
                               "data": {"label": "대기", "mode": "duration", "minutes": 1}}, edges=[("start", "n1")])
            await client.put(f"/api/workflows/{wid}", json={"name": "월간 보고", "draft_graph": bad})
            rejected = await client.post(f"/api/workflows/{wid}/releases", json={})
            assert rejected.status_code == 422 and "대기" in rejected.json()["detail"]
            lost = editor_graph({**agent_node("n1", agents[0].id), "data": {**agent_node("n1", agents[0].id)["data"], "task": "{{n9.reply}}"}},
                                edges=[("start", "n1"), ("n1", "end")])
            await client.put(f"/api/workflows/{wid}", json={"name": "월간 보고", "draft_graph": lost})
            rejected = await client.post(f"/api/workflows/{wid}/releases", json={})
            assert rejected.status_code == 422 and "n9.reply" in rejected.json()["detail"]

            chat = (await client.post("/api/chat/sessions", json={"agent_id": agents[0].id})).json()
            again = (await client.post("/api/chat/sessions", json={"agent_id": agents[0].id})).json()
            assert again["id"] == chat["id"]  # 보내기 전 빈 대화는 새로 만들지 않고 다시 쓴다
            sent = await client.post(f"/api/chat/sessions/{chat['id']}/messages", json={"text": "이번 달 정리해 줘"})
            assert sent.status_code == 202
            events = await events_until_finished(live, chat["id"])
            (answer,) = [e for e in events if e["type"] == "message_delta"]
            assert answer["text"] == "단계 완료"
            history = (await client.get(f"/api/chat/sessions/{chat['id']}/messages")).json()
            assert [(m["role"], m["content"]) for m in history] == [("user", "이번 달 정리해 줘"), ("assistant", "단계 완료")]
            assert answer["saved_id"] == history[1]["id"]  # 끝나는 순간 연 대화가 같은 답을 두 번 보이지 않게
            sessions = (await client.get("/api/chat/sessions")).json()
            assert sessions[0]["title"] == "이번 달 정리해 줘" and sessions[0]["agent_name"] == "정리"
            fresh = (await client.post("/api/chat/sessions", json={"agent_id": agents[0].id})).json()
            assert fresh["id"] != chat["id"]  # 한 번 보낸 대화는 다시 쓰지 않는다
            async with db_sessions() as session:  # 공유가 끝나 남의 개인 에이전트가 되면 이어서 보낼 수 없고 읽을 수만 있다
                stranger_id = await session.scalar(select(User.id).where(User.id != user.id).limit(1))
                await session.execute(update(Agent).where(Agent.id == agents[0].id).values(owner_user_id=stranger_id))
                await session.commit()
            refused = await client.post(f"/api/chat/sessions/{chat['id']}/messages", json={"text": "하나 더"})
            assert refused.status_code == 403 and "공유가 끝나" in refused.json()["detail"]
            assert (await client.get(f"/api/chat/sessions/{chat['id']}/messages")).json() == history
            assert (await client.get("/api/approvals?box=to_decide&status=pending")).json() == []
            async with db_sessions() as session:
                run = await session.get(WorkflowRun, UUID(thread))
                assert (run.status, run.user_id, run.inputs) == ("completed", user.id, {"month": "2027-01"})
                queued = WorkflowRun(workflow_id=UUID(wid), user_id=user.id, release_no=1,
                                     trigger="schedule", status="queued")
                session.add(queued)
                await session.flush()
                await session.commit()
            assert (await client.delete(f"/api/workflows/{wid}")).status_code == 409
            assert (await client.post(f"/api/workflows/{wid}/runs/{queued.id}/stop")).status_code == 204
            recorded = (await client.get(f"/api/workflows/{wid}/runs")).json()
            assert next(row["status"] for row in recorded if row["id"] == str(queued.id)) == "cancelled"
            assert (await client.delete(f"/api/workflows/{wid}")).status_code == 204
            assert (await client.get(f"/api/workflows/{wid}")).status_code == 404
            assert (await client.delete(f"/api/chat/sessions/{fresh['id']}")).status_code == 204
            assert (await client.get(f"/api/chat/sessions/{fresh['id']}/messages")).status_code == 404
            other = (await client.post("/api/chat/sessions", json={"agent_id": agents[1].id})).json()
            stranger = str(uuid4())  # 내 대화가 아닌 id 는 건너뛴다
            picked = await client.post("/api/chat/sessions/delete", json={"ids": [chat["id"], other["id"], stranger]})
            assert picked.status_code == 200
            assert sorted(picked.json()["deleted"]) == sorted([chat["id"], other["id"]]) and picked.json()["running"] == []
            assert (await client.get(f"/api/chat/sessions/{chat['id']}/messages")).status_code == 404
            assert {s["id"] for s in (await client.get("/api/chat/sessions")).json()} & {chat["id"], other["id"]} == set()
            assert (await client.post("/api/chat/sessions/delete", json={"ids": []})).status_code == 422
    finally:
        app.dependency_overrides.pop(get_session)
        app.state.live_runs = None


@needs_db
async def test_chat_waits_for_tool_approval_then_resumes_after_decision(db_sessions):
    login_id = "G1002"
    password = token_urlsafe(24)
    async with db_sessions() as session:
        await seed_org(session)
        await session.execute(update(User).where(User.login_id == login_id).values(
            password_hash=hash_password(password), failed_login_count=0, locked_until=None))
        await session.execute(text("""INSERT INTO policy_rule (policy_rule_id, priority, tool, decision, reason)
            VALUES ('t-ask-send', 0, 'send_mail', 'ask', '메일은 보내기 전에 확인합니다')"""))
        user = await session.scalar(select(User).where(User.login_id == login_id))
        agent = Agent(owner_user_id=user.id, name="메일", draft_spec={})
        session.add(agent)
        await session.flush()
        session.add(AgentVersion(agent_id=agent.id, version_no=1,
                                 spec={"name": "메일", "system_prompt": "", "tools": ["send_mail"]}))
        await session.commit()

    test_session, graph_sessions = request_scoped(db_sessions)

    executed: list[str] = []
    tools = make_tools(executed)
    # 이어 갈 때 그래프를 다시 만들어도 같은 모델이 다음 답을 이어서 준다
    model = scripted(AIMessage(content="", tool_calls=[{"name": "send_mail", "args": {"to": "x"}, "id": "c1", "type": "tool_call"}]),
                     AIMessage(content="보냈어요"))
    stores = build_permission_stores(load_permission_config(), graph_sessions)
    guards = GuardDeps(checker=stores.checker, audit=stores.audit, tools=tools, doc_grades=stores.doc_grades)
    execution = AgentExecution(tools, lambda _: model, middleware_factory(load_middleware_config(), guards, load_catalog()),
                               InMemorySaver(), Runner(DbApprovalStore(graph_sessions)))
    live = LiveRuns(execution, sessions=graph_sessions)
    app.dependency_overrides[get_session] = test_session
    app.state.live_runs = live
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
            assert (await client.post("/api/auth/login", json={"login_id": login_id, "password": password})).status_code == 200
            chat = (await client.post("/api/chat/sessions", json={"agent_id": agent.id})).json()
            listed = (await client.get("/api/chat/sessions")).json()[0]
            assert listed["tools"] == chat["tools"] == ["send_mail"]  # 계정 연결이 필요한 도구를 대화 전에 알리는 데 쓴다
            await client.post(f"/api/chat/sessions/{chat['id']}/messages", json={"text": "메일 보내"})
            events = await events_until_finished(live, chat["id"])
            assert events[-1] == {"type": "run_finished", "status": "waiting"} and executed == []
            (required,) = [e["approval"] for e in events if e["type"] == "approval_required"]
            assert (required["tool_name"], required["source"]["type"], required["requester"]["id"]) == ("send_mail", "chat", user.id)
            pending = (await client.get("/api/approvals?box=to_decide&status=pending")).json()
            assert [a["id"] for a in pending] == [required["id"]]

            decided = await client.post(f"/api/approvals/{required['id']}/decision", json={"outcome": "approved", "comment": "확인했어요"})
            assert decided.status_code == 200 and decided.json()["resumed"] is True
            mine = (await client.get("/api/approvals?box=requested&status=done")).json()
            assert [(a["id"], a["decision_comment"]) for a in mine] == [(required["id"], "확인했어요")]
            assert decided.json()["approval"]["status"] == "approved"
            events = await events_until_finished(live, chat["id"], runs=2)
            assert events[-1] == {"type": "run_finished", "status": "completed"} and executed == ["send_mail"]
            assert [e["text"] for e in events if e["type"] == "message_delta"][-1] == "보냈어요"
            again = await client.post(f"/api/approvals/{required['id']}/decision", json={"outcome": "approved"})
            assert again.status_code == 409

            # 대화를 지우면 승인 요청도 지워지지만, 누가 왜 승인했는지는 감사 로그에 남는다
            assert (await client.delete(f"/api/chat/sessions/{chat['id']}")).status_code == 204
            async with db_sessions() as session:
                assert await session.get(ApprovalRequest, required["id"]) is None
                log = (await session.scalars(select(AuditLog).where(AuditLog.event_type == "approval_decided",
                                                                    AuditLog.run_id == UUID(chat["id"])))).one()
            assert (log.user_id, log.tool_name, log.approval, log.reason) == (user.id, "send_mail", "approved", "확인했어요")
    finally:
        app.dependency_overrides.pop(get_session)
        app.state.live_runs = None


@needs_db
async def test_draft_test_run_before_publish_with_approval(db_sessions):
    login_id = "G1002"
    password = token_urlsafe(24)
    async with db_sessions() as session:
        await seed_org(session)
        await session.execute(update(User).where(User.login_id.in_((login_id, "G1003"))).values(
            password_hash=hash_password(password), failed_login_count=0, locked_until=None))
        await session.execute(text("""INSERT INTO policy_rule (policy_rule_id, priority, tool, decision, reason)
            VALUES ('t-ask-send', 0, 'send_mail', 'ask', '메일은 보내기 전에 확인합니다')"""))
        user = await session.scalar(select(User).where(User.login_id == login_id))
        agent = Agent(owner_user_id=user.id, name="메일", draft_spec={  # 배포한 버전 없음
            "name": "메일", "system_prompt": "", "model_id": None, "tools": ["send_mail"], "subagents": [], "middleware": []})
        session.add(agent)
        await session.commit()

    test_session, graph_sessions = request_scoped(db_sessions)
    executed: list[str] = []
    tools = make_tools(executed)
    model = scripted(AIMessage(content="", tool_calls=[{"name": "send_mail", "args": {"to": "x"}, "id": "c1", "type": "tool_call"}]),
                     AIMessage(content="보냈어요"))
    stores = build_permission_stores(load_permission_config(), graph_sessions)
    guards = GuardDeps(checker=stores.checker, audit=stores.audit, tools=tools, doc_grades=stores.doc_grades)
    execution = AgentExecution(tools, lambda _: model, middleware_factory(load_middleware_config(), guards, load_catalog()),
                               InMemorySaver(), Runner(DbApprovalStore(graph_sessions)))
    live = LiveRuns(execution, sessions=graph_sessions)
    app.dependency_overrides[get_session] = test_session
    app.state.live_runs, app.state.agent_execution = live, execution
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client, \
                AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as other:
            assert (await client.post("/api/auth/login", json={"login_id": login_id, "password": password})).status_code == 200
            assert (await other.post("/api/auth/login", json={"login_id": "G1003", "password": password})).status_code == 200
            assert (await other.post(f"/api/agents/{agent.id}/test-runs", json={"message": "x"})).status_code in (403, 404)

            started = await client.post(f"/api/agents/{agent.id}/test-runs", json={"message": "메일 보내"})
            assert started.status_code == 202
            thread_id = started.json()["thread_id"]
            assert thread_id.startswith(f"test-{agent.id}-")
            events = await events_until_finished(live, thread_id)
            assert events[-1] == {"type": "run_finished", "status": "waiting"} and executed == []
            (required,) = [e["approval"] for e in events if e["type"] == "approval_required"]
            assert required["source"] == {"type": "test", "name": "메일 시험"}

            decided = await client.post(f"/api/approvals/{required['id']}/decision", json={"outcome": "approved"})
            assert decided.json()["resumed"] is True
            events = await events_until_finished(live, thread_id, runs=2)
            assert events[-1] == {"type": "run_finished", "status": "completed"} and executed == ["send_mail"]
            assert [e["text"] for e in events if e["type"] == "message_delta"][-1] == "보냈어요"
            assert all(c["agent_id"] != agent.id for c in (await client.get("/api/chat/sessions")).json())  # 대화 목록에 없다

            # 같은 시험 대화를 이어 보내면 같은 스레드, 남이 모르는 id 를 보내면 새 스레드
            again = await client.post(f"/api/agents/{agent.id}/test-runs", json={"message": "또", "thread_id": thread_id})
            assert again.json()["thread_id"] == thread_id
            await events_until_finished(live, thread_id)
            fresh = await client.post(f"/api/agents/{agent.id}/test-runs", json={"message": "x", "thread_id": "test-1-x"})
            assert fresh.json()["thread_id"] != "test-1-x"
            await events_until_finished(live, fresh.json()["thread_id"])
    finally:
        app.dependency_overrides.pop(get_session)
        app.state.live_runs = app.state.agent_execution = None


@needs_db
async def test_one_step_reuses_values_and_document_grade_of_a_past_run(db_sessions):
    """한 칸만 돌리면 앞 칸의 값과 읽은 문서 등급을 지난 실행에서 이어받는다. 이어받은 칸은 이번에 돈 것으로 세지 않는다."""
    login_id, password = "G1002", token_urlsafe(24)
    async with db_sessions() as session:
        await seed_org(session)
        await session.execute(update(User).where(User.login_id == login_id).values(
            password_hash=hash_password(password), failed_login_count=0, locked_until=None))
        await session.commit()
    test_session, graph_sessions = request_scoped(db_sessions)
    tools, saver = tool_registry([]), InMemorySaver()
    stores = build_permission_stores(load_permission_config(), graph_sessions)
    guards = GuardDeps(checker=stores.checker, audit=stores.audit, tools=tools, doc_grades=stores.doc_grades)
    execution = AgentExecution(tools, lambda _: scripted(), middleware_factory(load_middleware_config(), guards, load_catalog()),
                               saver, Runner(DbApprovalStore(graph_sessions)))
    live = LiveRuns(execution, sessions=graph_sessions)

    def step(node_id: str, kind: str, **data) -> dict:
        return {"id": node_id, "type": kind, "position": {"x": 0, "y": 0}, "data": {"label": f"{node_id} 단계", **data}}

    graph = {"inputs": [{"key": "month", "type": "string", "description": "기준 월"}],
             "nodes": [step("start", "start"), step("a", "transform", assignments=[{"key": "x", "value": "{{input.month}}"}]),
                       step("ap", "approval", approver_user_id=None, message="", timeout_hours=None),
                       step("b", "transform", assignments=[{"key": "y", "value": "{{a.x}} 보고"}]),
                       step("end", "end", outputs=[{"key": "r", "value": "{{b.y}}!"}])],
             "edges": [{"source": "start", "target": "a"}, {"source": "a", "target": "ap"},
                       {"source": "ap", "target": "b", "branch": "approved"}, {"source": "ap", "target": "b", "branch": "rejected"},
                       {"source": "b", "target": "end"}]}
    state_of = compile_workflow(EditorGraph.parse(graph), Parts(), config=load_workflow_config(), checkpointer=saver)
    app.dependency_overrides[get_session] = test_session
    app.state.live_runs, app.state.agent_execution = live, execution
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
            assert (await client.post("/api/auth/login", json={"login_id": login_id, "password": password})).status_code == 200
            wid = (await client.post("/api/workflows", json={"name": "한 칸 시험"})).json()["id"]
            await client.put(f"/api/workflows/{wid}", json={"name": "한 칸 시험", "draft_graph": graph})

            async def test_run(runs: int = 1, **body) -> tuple[str, list[dict]]:
                started = await client.post(f"/api/workflows/{wid}/test-runs", json=body)
                assert started.status_code == 202, started.text
                thread = started.json()["thread_id"]
                return thread, await events_until_finished(live, thread, runs)

            full, events = await test_run(inputs={"month": "1월"})
            (asked,) = [e["approval"] for e in events if e["type"] == "approval_required"]
            await client.post(f"/api/approvals/{asked['id']}/decision", json={"outcome": "rejected"})
            await events_until_finished(live, full, runs=2)
            before = (await client.get(f"/api/workflows/{wid}/runs/{full}")).json()
            assert before["status"] == "rejected" and before["outputs"]["end"] == {"r": "1월 보고!"}
            await state_of.aupdate_state(Runner.config(full), {"doc_label": 3, "doc_sources": ["7"]}, as_node="end")

            _, events = await test_run(inputs={}, node_id="b")  # 이어받지 않으면 앞 칸 값이 없다
            assert events[-1]["status"] == "failed" and "값을 찾을 수 없습니다" in events[-1]["error"]

            only_b, events = await test_run(inputs={}, node_id="b", from_run_id=full)
            assert events[-1] == {"type": "run_finished", "status": "completed"}
            assert {e["node_id"] for e in events if e["type"] == "node"} == {"start", "b"}
            after = (await client.get(f"/api/workflows/{wid}/runs/{only_b}")).json()
            assert after["status"] == "completed"  # 이어받은 승인 칸이 반려였어도 이번 실행은 완료
            assert after["outputs"]["b"] == {"y": "1월 보고"} and after["steps"]["a"] == before["steps"]["a"]
            assert [node["id"] for node in after["graph"]["nodes"]] == ["start", "b"]
            carried = (await state_of.aget_state(Runner.config(only_b))).values
            assert (carried["doc_label"], carried["doc_sources"]) == (3, ["7"])

            only_end, _ = await test_run(inputs={}, node_id="end", from_run_id=only_b)  # 이어받은 실행에서 또 이어받는다
            assert (await client.get(f"/api/workflows/{wid}/runs/{only_end}")).json()["outputs"]["end"] == {"r": "1월 보고!"}

            typo = {**graph, "nodes": [step("b", "transform", assignments=[{"key": "y", "value": "{{a.none}}"}])
                                       if node["id"] == "b" else node for node in graph["nodes"]]}
            await client.put(f"/api/workflows/{wid}", json={"name": "한 칸 시험", "draft_graph": typo})
            broken, _ = await test_run(inputs={}, node_id="b", from_run_id=only_end)
            assert (await client.get(f"/api/workflows/{wid}/runs/{broken}")).json()["stopped_at"] == "b 단계"
            await client.put(f"/api/workflows/{wid}", json={"name": "한 칸 시험", "draft_graph": graph})
            fixed, _ = await test_run(inputs={}, node_id="b", from_run_id=broken)  # 실패한 실행도 이어받은 값은 갖고 있다
            assert (await client.get(f"/api/workflows/{wid}/runs/{fixed}")).json()["outputs"]["b"] == {"y": "1월 보고"}
            for body, status in (({"inputs": {}, "node_id": "a"}, 422),  # 이 칸이 쓰는 입력은 있어야 한다
                                 ({"inputs": {}, "node_id": "b", "from_run_id": str(uuid4())}, 404)):
                assert (await client.post(f"/api/workflows/{wid}/test-runs", json=body)).status_code == status
    finally:
        app.dependency_overrides.pop(get_session)
        app.state.live_runs = app.state.agent_execution = None


@needs_db
async def test_workflow_approval_lands_once_in_the_deciders_inbox(db_sessions):
    async with db_sessions() as session:
        requester, approver = (await session.scalars(select(User.id).order_by(User.id).limit(2))).all()
        asks = [ApprovalRequest(kind="workflow_step", thread_id=str(uuid4()), interrupt_id=f"i{n}",
                                requester_user_id=requester, approver_user_id=who, title="큰 금액 승인",
                                reason="진행할까요?", status="pending") for n, who in enumerate((approver, None))]
        session.add_all(asks)
        await session.flush()
        await notify_approvers(session, asks)
        await notify_approvers(session, asks)  # 같은 승인을 다시 받아도 한 번만 알린다
        sent = (await session.execute(select(Notification.user_id, Notification.title, Notification.payload).where(
            Notification.payload["approval_id"].as_integer().in_([a.id for a in asks])))).all()
    assert sorted(sent) == sorted([(approver, "승인 요청 · 큰 금액 승인", {"approval_id": asks[0].id}),
                                   (requester, "승인 요청 · 큰 금액 승인", {"approval_id": asks[1].id})])
