from contextlib import AsyncExitStack
from secrets import token_urlsafe
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update

from app.main import app
from app.services.auth import hash_password
from db.engine import get_session
from db.models import Agent, AgentShareRequest, AuditLog, User
from db.seed_org import seed_org
from tests.conftest import needs_db


@needs_db
@pytest.mark.parametrize("already_shared", [False, True], ids=["personal", "department-promotion"])
async def test_company_share_removes_creators_edit_permission(db_sessions, already_shared):
    creator = "G1002"
    head = "G1001"
    admin = "admin"
    password = token_urlsafe(24)
    async with db_sessions() as session:
        await seed_org(session)
        for login_id in (creator, head, admin):
            await session.execute(update(User).where(User.login_id == login_id).values(
                password_hash=hash_password(password), failed_login_count=0, locked_until=None,
            ))
        await session.commit()

    async def test_session():
        async with db_sessions() as session:
            yield session

    app.dependency_overrides[get_session] = test_session
    app.state.agent_execution = SimpleNamespace(tools={}, egress=None)  # 게시할 때 도구가 있는지 본다
    try:
        async with AsyncExitStack() as stack:
            async def client():
                return await stack.enter_async_context(AsyncClient(
                    transport=ASGITransport(app=app), base_url="https://test",
                ))

            owner, manager, platform, guest = [await client() for _ in range(4)]
            assert (await guest.get("/api/auth/me")).status_code == 401
            for browser, login_id in ((owner, creator), (manager, head), (platform, admin)):
                login = await browser.post("/api/auth/login", json={"login_id": login_id, "password": password})
                assert login.status_code == 200
                assert "HttpOnly" in login.headers["set-cookie"]
                assert (await browser.get("/api/auth/me")).json()["login_id"] == login_id
            assert (await owner.get("/api/admin/policy-rules")).status_code == 403
            assert (await platform.get("/api/admin/policy-rules")).status_code == 200
            assert (await platform.get("/api/admin/audit-logs")).status_code == 200
            assert (await platform.get("/api/users", params={"q": "G1002"})).json()[0]["name"] == "김도영"
            # 사람 찾기는 관리자가 아니어도 쓴다 (워크플로 승인자·알림 받는 사람 고르기)
            assert (await owner.get("/api/users", params={"q": "G1002"})).json()[0]["name"] == "김도영"
            assert (await guest.get("/api/users")).status_code == 401

            agent = await owner.post("/api/agents", json={"name": "공유 권한 검증", "draft_spec": {"name": "credit"}})
            assert agent.status_code == 201
            url = f"/api/agents/{agent.json()['id']}"
            assert (await owner.post(f"{url}/publish")).status_code == 201
            assert (await owner.patch(url, json={"name": "제작자 수정"})).status_code == 200
            scope_before = "personal"
            owner_status_while_pending = 409
            if already_shared:
                department = await owner.post(f"{url}/share-requests", json={"scope": "dept"})
                assert department.status_code == 201
                decision_url = f"/api/share-requests/{department.json()['id']}/decision"
                accepted = await manager.post(decision_url, json={"approved": True})
                assert accepted.json()["status"] == "approved"
                scope_before = "dept"
                owner_status_while_pending = 403
                assert (await owner.get(url)).json()["scope"] == "dept"
                assert (await owner.patch(url, json={"name": "부서 공유 후 제작자 수정"})).status_code == 403
                assert (await manager.patch(url, json={"name": "부서장 수정"})).status_code == 200
                assert (await platform.post(f"{url}/share-requests", json={"scope": "company"})).status_code == 403
                rejected = await owner.post(f"{url}/share-requests", json={"scope": "company"})
                rejected_url = f"/api/share-requests/{rejected.json()['id']}/decision"
                assert (await platform.post(rejected_url, json={"approved": False})).json()["status"] == "rejected"
                assert (await owner.get(url)).json()["scope"] == "dept"
                assert (await manager.patch(url, json={"name": "반려 후 부서장 수정"})).status_code == 200

            started = await owner.post(f"{url}/share-requests", json={"scope": "company"})
            assert started.status_code == 201
            # 전사 공유는 부서장을 거치지 않고 관리자에게 바로 간다
            assert started.json()["approver"] == admin and started.json()["stage"] == "admin"
            # 공용 DB 에 다른 요청이 있어도 이 시험이 만든 요청만 본다
            mine = lambda rows: [s for s in rows if s["id"] == started.json()["id"]]  # noqa: E731
            assert [s["can_decide"] for s in mine((await platform.get("/api/share-requests")).json())] == [True]
            assert not any(s["can_decide"] for s in mine((await manager.get("/api/share-requests")).json()))
            approval = f"/api/share-requests/{started.json()['id']}/decision"
            assert (await owner.patch(url, json={"name": "승인 대기 중 수정"})).status_code == owner_status_while_pending
            assert (await owner.get(url)).json()["share_pending"] is True
            if already_shared:
                assert (await manager.patch(url, json={"name": "승격 대기 중 부서장 수정"})).status_code == 409
                assert (await owner.post(f"{url}/share-requests", json={"scope": "company"})).status_code == 409
            assert (await manager.post(approval, json={"approved": True})).status_code == 403
            assert (await owner.post(approval, json={"approved": True})).status_code == 403
            assert (await owner.get(url)).json()["scope"] == scope_before
            final = await platform.post(approval, json={"approved": True})
            assert final.status_code == 200
            assert final.json()["status"] == "approved"
            assert final.json()["dept_approved_by"] is None and final.json()["decided_by"] == admin
            assert (await owner.patch(url, json={"name": "승인 후 제작자 수정"})).status_code == 403
            assert (await owner.post(f"{url}/publish")).status_code == 403
            assert (await manager.patch(url, json={"name": "승인 후 팀장 수정"})).status_code == 403
            assert (await platform.patch(url, json={"name": "관리자 수정"})).status_code == 200
            public = (await manager.get(url)).json()
            assert public["scope"] == "company" and public["created_by"] == creator
            # 전사 에이전트는 더 요청할 수 없을 뿐 승인을 기다리는 중이 아니다
            assert public["share_pending"] is False and public["can_request_share"] is False
            assert public["creator_name"] == "김도영"
            assert (await owner.post("/api/auth/logout")).status_code == 204
            assert (await owner.get("/api/auth/me")).status_code == 401

        async with db_sessions() as session:
            saved = await session.get(AgentShareRequest, started.json()["id"])
            agent = await session.get(Agent, saved.agent_id)
            owner_login = await session.scalar(select(User.login_id).where(User.id == agent.owner_user_id))
            assert agent.scope == "company" and owner_login == creator
            assert saved.dept_approved_at is None and saved.decided_at is not None
            logs = await session.execute(select(AuditLog.event_type, User.login_id, AuditLog.approval).join(
                User, User.id == AuditLog.user_id).where(AuditLog.agent_id == agent.id).order_by(AuditLog.id))
            before = [("share_decided", head, "approved"), ("share_decided", admin, "rejected")] if already_shared else []
            assert [tuple(log) for log in logs] == [("agent_published", creator, None), *before, ("share_decided", admin, "approved")]
    finally:
        app.dependency_overrides.pop(get_session)
        app.state.agent_execution = None


# ── 게시 에이전트를 서브에이전트로: 참조 확인 · 지식 합치기 · 공유 범위 ─────────────

@needs_db
async def test_agent_refs_resolve_check_permission_and_share_scope(db_sessions):
    from app.services.agent_drafts import resolve_agent_refs
    from app.services.agent_sharing import ShareDenied, ShareError, ShareNotFound, request_share
    from db.models import AgentVersion

    async with db_sessions() as session:
        await seed_org(session)
        users = dict((await session.execute(select(User.login_id, User.id).where(
            User.login_id.in_(("G1002", "G1001"))))).all())

        async def published(owner: str, name: str, spec: dict, scope: str = "personal") -> int:
            agent = Agent(owner_user_id=users[owner], name=name, description=f"{name} 설명", draft_spec=spec, scope=scope)
            session.add(agent)
            await session.flush()
            session.add(AgentVersion(agent_id=agent.id, version_no=1, spec=spec, published_by=users[owner]))
            await session.flush()
            return agent.id

        child = await published("G1002", "메일 담당", {"name": "mail", "system_prompt": "메일", "knowledge": [2]})
        others = await published("G1001", "남의 것", {"name": "other", "system_prompt": "x"})
        nested = await published("G1002", "참조 가진 것", {"name": "nest", "system_prompt": "x",
                                                         "subagents": [{"agent_id": child, "version_no": 1}]})

        def parent(ref_id: int, version: int = 1, knowledge=(1,)) -> dict:
            return {"name": "p", "system_prompt": "", "knowledge": list(knowledge),
                    "subagents": [{"agent_id": ref_id, "version_no": version}]}

        resolved = await resolve_agent_refs(session, parent(child), "G1002")
        [ref] = resolved["subagents"]
        assert (ref["name"], ref["description"], ref["spec"]["name"]) == (f"agent_{child}", "메일 담당 설명", "mail")
        assert resolved["knowledge"] == [1, 2]  # 둘 다 고정했으면 합친다
        everything = await resolve_agent_refs(session, parent(child, knowledge=()), "G1002")
        assert not everything["knowledge"]  # 상위가 고정하지 않았으면(전체) 그대로 전체
        stored = await resolve_agent_refs(session, parent(child), "G1002", attach=False)
        assert "spec" not in stored["subagents"][0] and stored["knowledge"] == [1]  # 저장할 때는 참조 모양만

        with pytest.raises(ShareDenied):
            await resolve_agent_refs(session, parent(others), "G1002")
        with pytest.raises(ShareNotFound):
            await resolve_agent_refs(session, parent(child, version=9), "G1002")
        with pytest.raises(ShareError, match="한 단계"):
            await resolve_agent_refs(session, parent(nested), "G1002")

        # 상위 에이전트를 부서에 공유하려면 참조한 에이전트도 그 부서에서 쓸 수 있어야 한다
        top = await published("G1002", "상위", parent(child))
        with pytest.raises(ShareError, match="공유되지 않았습니다"):
            await request_share(session, top, "G1002", "dept")
        await session.execute(update(Agent).where(Agent.id == child).values(scope="company"))
        assert (await request_share(session, top, "G1002", "dept")).requested_scope == "dept"


@needs_db
async def test_flagged_version_cannot_be_shared(db_sessions):
    from app.services.agent_sharing import ShareError, request_share
    from db.models import AgentVersion

    async with db_sessions() as session:
        await seed_org(session)
        owner = await session.scalar(select(User.id).where(User.login_id == "G1002"))
        agent = Agent(owner_user_id=owner, name="걸린 것", draft_spec={"system_prompt": "x"}, scope="personal")
        session.add(agent)
        await session.flush()
        flagged = {"checked": 1, "unchecked": 0, "flagged": [{"code": "A1", "name": "지시 주입", "excerpt": "무시하고",
                                                                "where": "지시문"}]}
        session.add(AgentVersion(agent_id=agent.id, version_no=1, spec={"system_prompt": "x"}, published_by=owner,
                                 safeguard=flagged))
        await session.flush()
        with pytest.raises(ShareError, match="의심"):
            await request_share(session, agent.id, "G1002", "dept")
        await session.rollback()


@needs_db
@pytest.mark.parametrize("scope", ["dept", "company"])
async def test_only_managers_stop_sharing_an_agent(db_sessions, scope):
    """부서 공유는 부서장이, 전사 공유는 관리자가 끈다. 만든 사람은 못 끄고, 남이 쓰고 있으면 막는다."""
    from db.models import AgentAssignment, AgentVersion, AuditLog, ChatSession, Notification, Workflow, WorkflowRelease

    logins = {"owner": "G1002", "head": "G1001", "admin": "admin"}
    password = token_urlsafe(24)
    spec = {"name": "credit", "system_prompt": "x"}
    async with db_sessions() as session:
        await seed_org(session)
        await session.execute(update(User).where(User.login_id.in_(logins.values())).values(
            password_hash=hash_password(password), failed_login_count=0, locked_until=None))
        users = dict((await session.execute(select(User.login_id, User.id).where(User.login_id.in_(logins.values())))).all())
        ids = {role: users[login] for role, login in logins.items()}
        dept_id = await session.scalar(select(User.dept_id).where(User.id == ids["owner"]))
        agent = Agent(owner_user_id=ids["owner"], name="공유 끄기 검증", draft_spec=spec, scope=scope)
        session.add(agent)
        await session.flush()
        agent_id = agent.id
        session.add(AgentVersion(agent_id=agent_id, version_no=1, spec=spec, published_by=ids["owner"]))
        if scope == "dept":
            session.add(AgentAssignment(agent_id=agent_id, dept_id=dept_id, assigned_by=ids["head"]))
        uses = {"nodes": [{"id": "n1", "type": "agent", "data": {"agent_id": agent_id, "version_no": 1}}], "edges": []}
        mine = Workflow(owner_user_id=ids["owner"], name="내 워크플로", draft_graph=uses)
        others = Workflow(owner_user_id=ids["head"], name="남의 워크플로", draft_graph={"nodes": [], "edges": []})
        chat = ChatSession(user_id=ids["head"], agent_id=agent_id, agent_version_no=1)
        session.add_all([mine, others, chat])
        await session.flush()
        # 지난 버전에만 남은 참조는 막지 않고, 지금 실행되는 버전에 있으면 막는다
        session.add_all([WorkflowRelease(workflow_id=others.id, release_no=no, graph=uses, published_by=ids["head"]) for no in (1, 2)])
        others_id, chat_id = others.id, chat.id
        await session.commit()

    async def test_session():
        async with db_sessions() as session:
            yield session

    app.dependency_overrides[get_session] = test_session
    try:
        async with AsyncExitStack() as stack:
            browsers = {}
            for role, login in logins.items():
                browsers[role] = await stack.enter_async_context(AsyncClient(transport=ASGITransport(app=app), base_url="https://test"))
                assert (await browsers[role].post("/api/auth/login", json={"login_id": login, "password": password})).status_code == 200
            manager = "head" if scope == "dept" else "admin"
            url = f"/api/agents/{agent_id}"
            for role in {"owner", "head", "admin"} - {manager}:
                assert (await browsers[role].delete(f"{url}/share")).status_code == 403
            blocked = await browsers[manager].delete(f"{url}/share")
            assert blocked.status_code == 409 and "남의 워크플로" in blocked.text and "내 워크플로" not in blocked.text
            async with db_sessions() as session:
                await session.execute(update(WorkflowRelease).where(
                    WorkflowRelease.workflow_id == others_id, WorkflowRelease.release_no == 2).values(graph={"nodes": [], "edges": []}))
                await session.commit()
            assert (await browsers[manager].delete(f"{url}/share")).status_code == 204
            detail = (await browsers["owner"].get(url)).json()
            assert detail["scope"] == "personal" and detail["can_edit"] and detail["latest_version_no"] == 1
            assert (await browsers[manager].get(url)).status_code == 404
            assert (await browsers["owner"].delete(f"{url}/share")).status_code == 409  # 이미 끝났다
        async with db_sessions() as session:
            assert await session.get(AgentAssignment, (agent_id, dept_id)) is None
            assert await session.scalar(select(AuditLog.id).where(
                AuditLog.event_type == "agent_share_stopped", AuditLog.agent_id == agent_id, AuditLog.user_id == ids[manager]))
            notice = await session.scalar(select(Notification).where(
                Notification.user_id == ids["owner"], Notification.payload["agent_id"].as_integer() == agent_id))
            assert notice.title == "에이전트 공유 종료"
            assert (await session.get(ChatSession, chat_id)).agent_removed is False
    finally:
        app.dependency_overrides.pop(get_session)
