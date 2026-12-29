"""워크플로 공유와 지난 실행: 받은 사람은 승인된 버전을 자기 권한으로 돌리고, 실행 기록은 돌린 사람만 본다."""

from contextlib import AsyncExitStack, asynccontextmanager
from secrets import token_urlsafe
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select, update

from agents.workflow.compiler import GraphError
from app.main import app
from app.services.agent_execution import AgentExecution
from app.services.auth import hash_password
from app.services.live_runs import LiveRuns
from app.services.runs import DbApprovalStore, Runner
from app.services.workflow_execution import _check_inputs
from app.services.workflow_triggers import launch_queued
from core.middleware.stack import GuardDeps, load_middleware_config, middleware_factory, tool_middleware
from core.models import load_catalog
from core.tools.registry import tool_registry
from db.engine import get_session
from db.models import Agent, AgentVersion, AuditLog, Notification, User, WorkflowRun
from db.seed_department_policy import seed_department_policy
from db.seed_org import seed_org
from permission.store import build_permission_stores, load_permission_config
from tests.conftest import needs_db
from tests.fakes import scripted
from tests.test_live_runs import agent_node, editor_graph, events_until_finished, request_scoped

OWNER, HEAD, MATE, OUTSIDER = "G1002", "G1001", "G1003", "H1002"  # 만든 사람 · 같은 부서장 · 같은 부서원 · 다른 부서


@asynccontextmanager
async def running_app(db_sessions, reply="단계 완료", tools=()):
    """로그인한 브라우저들과 뒤에서 도는 실행. reply 가 예외이면 모델이 그 오류를 낸다. tools: 우리 도구 구현."""
    password = token_urlsafe(24)
    async with db_sessions() as session:
        await seed_org(session)
        await seed_department_policy(session)
        await session.execute(update(User).where(User.login_id.in_((OWNER, HEAD, MATE, OUTSIDER, "admin"))).values(
            password_hash=hash_password(password), failed_login_count=0, locked_until=None))
        await session.commit()
    test_session, graph_sessions = request_scoped(db_sessions)
    tools = tool_registry(tools)
    stores = build_permission_stores(load_permission_config(), graph_sessions)
    guards = GuardDeps(checker=stores.checker, audit=stores.audit, tools=tools, doc_grades=stores.doc_grades)

    def model(_):
        if isinstance(reply, Exception):
            raise reply
        return scripted(AIMessage(content=reply))

    execution = AgentExecution(tools, model, middleware_factory(load_middleware_config(), guards, load_catalog()),
                               InMemorySaver(), Runner(DbApprovalStore(graph_sessions)),
                               tool_middleware=lambda: tool_middleware(load_middleware_config(), guards, None))
    live = LiveRuns(execution, sessions=graph_sessions)
    app.dependency_overrides[get_session] = test_session
    app.state.live_runs = live
    try:
        async with AsyncExitStack() as stack:
            async def browser(login_id: str) -> AsyncClient:
                client = await stack.enter_async_context(AsyncClient(transport=ASGITransport(app=app), base_url="https://test"))
                assert (await client.post("/api/auth/login", json={"login_id": login_id, "password": password})).status_code == 200
                return client

            yield browser, live
    finally:
        app.dependency_overrides.pop(get_session)
        app.state.live_runs = None


async def published_agent(db_sessions, scope="personal") -> int:
    async with db_sessions() as session:
        owner = await session.scalar(select(User.id).where(User.login_id == OWNER))
        agent = Agent(owner_user_id=owner, name="시험 정리", scope=scope, draft_spec={})
        session.add(agent)
        await session.flush()
        session.add(AgentVersion(agent_id=agent.id, version_no=1, spec={"name": agent.name, "system_prompt": "답하세요."}))
        await session.commit()
        return agent.id


async def publish(client, name, graph) -> str:
    wid = (await client.post("/api/workflows", json={"name": name})).json()["id"]
    assert (await client.put(f"/api/workflows/{wid}", json={"name": name, "draft_graph": graph})).status_code == 200
    assert (await client.post(f"/api/workflows/{wid}/releases", json={})).status_code == 201
    return wid


@needs_db
async def test_shared_workflow_runs_the_approved_version_as_the_caller(db_sessions):
    async with running_app(db_sessions) as (browser, live):
        owner, head, mate, outsider = [await browser(login) for login in (OWNER, HEAD, MATE, OUTSIDER)]
        agent_id = await published_agent(db_sessions)
        graph = editor_graph(agent_node("n1", agent_id), edges=[("start", "n1"), ("n1", "end")])
        wid = await publish(owner, "부서 정리", graph)
        url = f"/api/workflows/{wid}"
        asked = {"scope": "dept", "comment": "매달 씁니다"}

        # 나만 쓰는 에이전트가 들어 있으면 공유할 수 없다
        check = (await owner.get(f"{url}/share")).json()
        assert check["release_no"] == 1 and [(a["id"], a["dept"], a["company"]) for a in check["agents"]] == [(agent_id, False, False)]
        blocked = await owner.post(f"{url}/share-requests", json=asked)
        assert blocked.status_code == 409 and "시험 정리" in blocked.json()["detail"]
        async with db_sessions() as session:
            await session.execute(update(Agent).where(Agent.id == agent_id).values(scope="company"))
            await session.commit()

        assert (await mate.post(f"{url}/runs", json={"inputs": {"month": "1월"}})).status_code == 404
        share = (await owner.post(f"{url}/share-requests", json=asked)).json()
        assert share["status"] == "pending" and share["release_no"] == 1
        assert (await owner.post(f"{url}/share-requests", json=asked)).status_code == 409  # 이미 대기 중
        decision = f"/api/share-requests/{share['id']}/decision"
        listed = [s for s in (await head.get("/api/share-requests")).json() if s["id"] == share["id"]]
        assert [(s["kind"], s["name"], s["can_decide"], s["comment"]) for s in listed] == [("workflow", "부서 정리", True, "매달 씁니다")]
        submitted = (await head.get(f"/api/share-requests/{share['id']}")).json()
        assert submitted["submitted_graph"] == graph and submitted["agents"][0]["dept"] is True
        assert (await mate.get(f"/api/share-requests/{share['id']}")).status_code == 404
        assert (await owner.post(decision, json={"approved": True})).status_code == 403
        assert (await head.post(decision, json={"approved": True})).json()["status"] == "approved"
        assert (await head.post(decision, json={"approved": False})).status_code == 409  # 이미 결정함

        # 같은 부서 사람에게만 보이고, 새 버전을 게시해도 승인받은 버전이 돈다
        assert (await owner.post(f"{url}/releases", json={"note": "검토 안 된 새 버전"})).json()["release_no"] == 2
        assert wid not in [w["id"] for w in (await outsider.get("/api/workflows/shared")).json()]
        row = next(w for w in (await mate.get("/api/workflows/shared")).json() if w["id"] == wid)
        assert (row["latest_release_no"], row["scope"], row["owner"]["name"], row["last_run"]) == (1, "dept", "김도영", None)
        assert [f["key"] for f in row["inputs"]] == ["month"]
        started = await mate.post(f"{url}/runs", json={"inputs": {"month": "2027-01"}})
        thread = started.json()["thread_id"]
        await events_until_finished(live, thread)
        assert (await mate.get(f"{url}/runs/{thread}")).json()["release_no"] == 1

        # 고치거나 지우거나 예약하는 것은 만든 사람만, 실행 기록은 돌린 사람만
        assert (await mate.get(url)).status_code == 404
        assert (await mate.put(url, json={"name": "바꿈", "draft_graph": graph})).status_code == 404
        assert (await mate.delete(url)).status_code == 404
        assert (await mate.put(f"{url}/triggers/schedule", json={"time": "09:00"})).status_code == 404
        assert (await owner.get(f"{url}/runs/{thread}")).status_code == 404
        assert thread not in [r["id"] for r in (await owner.get(f"{url}/runs")).json()]
        assert next(w["last_run"] for w in (await owner.get("/api/workflows")).json() if w["id"] == wid) is None
        assert (await outsider.post(f"{url}/copy")).status_code == 404
        copied = (await mate.post(f"{url}/copy")).json()
        assert (await mate.get(f"{url}/releases/1")).json()["graph"] == copied["draft_graph"]  # 승인된 버전만 볼 수 있다
        assert (await mate.get(f"{url}/releases/2")).status_code == (await outsider.get(f"{url}/releases/1")).status_code == 404
        assert copied["name"] == "부서 정리 사본" and copied["draft_graph"] == graph and copied["latest_release_no"] is None
        assert (await mate.delete(f"/api/workflows/{copied['id']}")).status_code == 204

        # 새 버전은 다시 승인받아야 바뀌고, 앞 공유는 끝난 것으로 남는다
        renewed = (await owner.post(f"{url}/share-requests", json=asked)).json()
        assert renewed["release_no"] == 2
        assert (await owner.get(url)).json()["share"] == {"approved": {"scope": "dept", "release_no": 1},
                                                         "pending": {"scope": "dept", "release_no": 2}}
        assert (await head.post(f"/api/share-requests/{renewed['id']}/decision", json={"approved": True})).status_code == 200
        assert next(w["latest_release_no"] for w in (await mate.get("/api/workflows/shared")).json() if w["id"] == wid) == 2
        states = {s["id"]: s["status"] for s in (await owner.get("/api/share-requests")).json()}
        assert (states[share["id"]], states[renewed["id"]]) == ("revoked", "approved")

        assert (await owner.delete(f"{url}/share")).status_code == 204
        assert (await mate.post(f"{url}/runs", json={"inputs": {"month": "1월"}})).status_code == 404
        assert (await mate.get(f"{url}/runs/{thread}")).status_code == 200  # 내가 돌린 기록은 남는다
        async with db_sessions() as session:
            head_id, owner_id = [await session.scalar(select(User.id).where(User.login_id == login)) for login in (HEAD, OWNER)]
            told = [(n.user_id, n.title) for n in await session.scalars(select(Notification).where(
                Notification.payload["share_request_id"].astext == share["id"]).order_by(Notification.id))]
        assert told == [(head_id, "워크플로 공유 요청"), (owner_id, "워크플로 공유 요청 승인")]

        # 지우면 공유 요청도 같이 지워지지만, 누가 게시하고 결정하고 지웠는지는 감사 로그에 남는다
        assert (await owner.delete(url)).status_code == 204
        async with db_sessions() as session:
            logs = (await session.scalars(select(AuditLog).where(
                AuditLog.context["name"].astext == "부서 정리", AuditLog.user_id.in_((head_id, owner_id))).order_by(AuditLog.id))).all()
        assert [(a.event_type, a.user_id, a.approval) for a in logs] == [
            ("workflow_published", owner_id, None), ("share_decided", head_id, "approved"), ("workflow_published", owner_id, None),
            ("share_decided", head_id, "approved"), ("workflow_deleted", owner_id, None)]
        assert (logs[1].context["requester"]["id"], logs[1].context["version_no"], logs[1].context["scope"]) == (owner_id, 1, "dept")
        assert all(a.decision is None for a in logs)  # 대시보드의 허용·승인·거부 수에 섞이지 않는다


@needs_db
async def test_company_share_needs_an_administrator_and_shared_child_workflows(db_sessions):
    async with running_app(db_sessions) as (browser, live):
        owner, head, admin, outsider = [await browser(login) for login in (OWNER, HEAD, "admin", OUTSIDER)]
        agent_id = await published_agent(db_sessions, scope="company")
        child = await publish(owner, "하위", editor_graph(agent_node("n1", agent_id), edges=[("start", "n1"), ("n1", "end")]))
        call = {"id": "c", "type": "subworkflow", "position": {"x": 0, "y": 0}, "data": {
            "label": "하위 부르기", "workflow_id": child, "release_no": 1, "inputs": [{"key": "month", "value": "{{input.month}}"}]}}
        wid = await publish(owner, "전사 정리", editor_graph(call, edges=[("start", "c"), ("c", "end")]))
        url = f"/api/workflows/{wid}"
        assert [a["id"] for a in (await owner.get(f"{url}/share")).json()["agents"]] == [agent_id]  # 하위 워크플로의 에이전트까지
        share = (await owner.post(f"{url}/share-requests", json={"scope": "company"})).json()
        decision = f"/api/share-requests/{share['id']}/decision"
        assert (await head.post(decision, json={"approved": True})).status_code == 403
        assert (await admin.post(decision, json={"approved": True})).status_code == 200
        assert (await owner.post(f"{url}/share-requests", json={"scope": "dept"})).status_code == 409  # 전사가 더 넓다
        # 다른 부서 사람이 돌려도 만든 사람의 하위 워크플로까지 실행된다
        started = await outsider.post(f"{url}/runs", json={"inputs": {"month": "2027-01"}})
        assert started.status_code == 202
        events = await events_until_finished(live, started.json()["thread_id"])
        assert events[-1] == {"type": "run_finished", "status": "completed"}
        assert (await outsider.post(f"/api/workflows/{child}/runs", json={"inputs": {"month": "1월"}})).status_code == 404


@needs_db
async def test_past_run_shows_steps_decision_and_rejection(db_sessions):
    async with running_app(db_sessions) as (browser, live):
        owner = await browser(OWNER)
        agent_id = await published_agent(db_sessions)
        ask = {"id": "ok", "type": "approval", "position": {"x": 0, "y": 0}, "data": {"label": "확인", "message": "진행할까요?"}}
        graph = editor_graph(agent_node("n1", agent_id), ask, edges=[("start", "n1"), ("n1", "ok"), ("ok", "end")])
        graph["edges"][-1]["branch"] = "approved"  # 반려 갈래는 잇지 않는다 → 반려하면 멈춘다
        wid = await publish(owner, "승인 받기", graph)
        url = f"/api/workflows/{wid}"
        thread = (await owner.post(f"{url}/runs", json={"inputs": {"month": "2027-01"}})).json()["thread_id"]
        await events_until_finished(live, thread)
        waiting = (await owner.get(f"{url}/runs/{thread}")).json()
        assert (waiting["status"], waiting["steps"]["ok"]["status"], waiting["steps"]["n1"]["status"]) == ("waiting", "waiting", "done")
        approval = waiting["approvals"]["ok"]
        assert approval["status"] == "pending"
        assert (await owner.post(f"/api/approvals/{approval['id']}/decision", json={"outcome": "rejected"})).status_code == 200
        await events_until_finished(live, thread, runs=2)
        past = (await owner.get(f"{url}/runs/{thread}")).json()
        assert (past["status"], past["stopped_at"], past["inputs"]) == ("rejected", "확인", {"month": "2027-01"})
        assert past["outputs"]["n1"] == {"reply": "단계 완료"} and past["approvals"]["ok"]["decided_by"] == "김도영"
        assert past["steps"]["ok"]["started_at"] == waiting["steps"]["ok"]["started_at"]  # 승인은 물은 때부터 센다
        assert [n["id"] for n in past["graph"]["nodes"]][:3] == ["start", "n1", "ok"]
        assert (await owner.get(f"{url}/runs")).json()[0]["status"] == "rejected"
        assert (await owner.get(f"{url}/releases/1")).json()["graph"] == past["graph"]
        assert (await owner.get(f"{url}/releases/9")).status_code == 404


@needs_db
async def test_automatic_run_failure_reaches_the_owners_inbox(db_sessions):
    async with running_app(db_sessions, reply=RuntimeError("모델 서버가 꺼져 있음")) as (browser, live):
        owner = await browser(OWNER)
        agent_id = await published_agent(db_sessions)
        wid = await publish(owner, "아침 정리", editor_graph(agent_node("n1", agent_id), edges=[("start", "n1"), ("n1", "end")]))
        async with db_sessions() as session:
            user_id = await session.scalar(select(User.id).where(User.login_id == OWNER))
            await session.execute(update(WorkflowRun).where(WorkflowRun.status == "queued").values(status="cancelled"))
            runs = [WorkflowRun(workflow_id=UUID(wid), user_id=user_id, release_no=release_no, trigger="schedule", status="queued",
                                inputs={"month": "2027-01"}) for release_no in (1, 99)]  # 모델 오류 · 없는 버전
            session.add_all(runs)
            await session.commit()
        await launch_queued(live)
        for run in runs:
            if live.running(str(run.id)):
                await events_until_finished(live, str(run.id))
        async with db_sessions() as session:
            told = {str(n.run_id): n for n in await session.scalars(select(Notification).where(
                Notification.user_id == user_id, Notification.run_id.in_([run.id for run in runs])))}
        assert {n.title for n in told.values()} == {"‘아침 정리’ 예약 실행이 실패했어요"} and len(told) == 2
        assert told[str(runs[1].id)].body.startswith("‘아침 정리’ 워크플로를 끝까지 실행하지 못했습니다.\n이유: 워크플로 게시본을")
        assert told[str(runs[0].id)].payload == {"workflow_id": wid, "workflow_run_id": str(runs[0].id),
                                                  "workflow_run_status": "failed", "trigger": "schedule"}
        assert "모델 서버가 꺼져 있음" not in told[str(runs[0].id)].body  # 안쪽 오류 글은 보이지 않는다


@pytest.mark.parametrize("field, value, message", [
    ({"key": "n", "type": "number", "description": "금액"}, "삼백", "금액: 숫자만"),
    ({"key": "f", "type": "file"}, "report.pdf", "f: 파일을 붙여"),
    ({"key": "q", "type": "string", "description": "질문"}, " ", "질문: 값을 넣어"),
])
async def test_run_inputs_are_checked_by_type(field, value, message):
    with pytest.raises(GraphError, match=message):
        await _check_inputs(None, None, {"inputs": [field]}, {field["key"]: value})
