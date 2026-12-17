from contextlib import AsyncExitStack
from secrets import token_urlsafe

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update

from app.main import app
from app.services.auth import hash_password
from db.engine import get_session
from db.models import Agent, AgentShareRequest, User
from db.seed_demo_org import seed_demo_org
from tests.conftest import needs_db


@needs_db
@pytest.mark.parametrize("already_shared", [False, True], ids=["personal", "department-promotion"])
async def test_company_share_removes_creators_edit_permission(db_sessions, already_shared):
    creator = "G1002"
    head = "G1001"
    admin = "admin"
    password = token_urlsafe(24)
    async with db_sessions() as session:
        await seed_demo_org(session)
        for login_id in (creator, head, admin):
            await session.execute(update(User).where(User.login_id == login_id).values(
                password_hash=hash_password(password), failed_login_count=0, locked_until=None,
            ))
        await session.commit()

    async def test_session():
        async with db_sessions() as session:
            yield session

    app.dependency_overrides[get_session] = test_session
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
                assert (await manager.post(rejected_url, json={"approved": False})).json()["status"] == "rejected"
                assert (await owner.get(url)).json()["scope"] == "dept"
                assert (await manager.patch(url, json={"name": "반려 후 부서장 수정"})).status_code == 200

            started = await owner.post(f"{url}/share-requests", json={"scope": "company"})
            assert started.status_code == 201
            assert started.json()["approver"] == head
            assert (await manager.get("/api/share-requests")).json()[0]["id"] == started.json()["id"]
            approval = f"/api/share-requests/{started.json()['id']}/decision"
            assert (await owner.patch(url, json={"name": "승인 대기 중 수정"})).status_code == owner_status_while_pending
            if already_shared:
                assert (await manager.patch(url, json={"name": "승격 대기 중 부서장 수정"})).status_code == 409
                assert (await owner.post(f"{url}/share-requests", json={"scope": "company"})).status_code == 409
            assert (await platform.post(approval, json={"approved": True})).status_code == 403
            assert (await owner.post(approval, json={"approved": True})).status_code == 403
            first = await manager.post(approval, json={"approved": True})
            assert first.status_code == 200
            assert first.json()["stage"] == "admin" and first.json()["approver"] == admin
            assert (await owner.get(url)).json()["scope"] == scope_before
            assert (await owner.patch(url, json={"name": "최종 승인 대기 중 수정"})).status_code == owner_status_while_pending
            if already_shared:
                assert (await manager.patch(url, json={"name": "최종 승인 대기 중 부서장 수정"})).status_code == 409
            final = await platform.post(approval, json={"approved": True})
            assert final.status_code == 200
            assert final.json()["status"] == "approved"
            assert final.json()["dept_approved_by"] == head and final.json()["decided_by"] == admin
            assert (await owner.patch(url, json={"name": "승인 후 제작자 수정"})).status_code == 403
            assert (await owner.post(f"{url}/publish")).status_code == 403
            assert (await manager.patch(url, json={"name": "승인 후 팀장 수정"})).status_code == 403
            assert (await platform.patch(url, json={"name": "관리자 수정"})).status_code == 200
            public = (await manager.get(url)).json()
            assert public["scope"] == "company" and public["created_by"] == creator
            assert public["creator_name"] == "김도영"
            assert (await owner.post("/api/auth/logout")).status_code == 204
            assert (await owner.get("/api/auth/me")).status_code == 401

        async with db_sessions() as session:
            saved = await session.get(AgentShareRequest, started.json()["id"])
            agent = await session.get(Agent, saved.agent_id)
            owner_login = await session.scalar(select(User.login_id).where(User.id == agent.owner_user_id))
            assert agent.scope == "company" and owner_login == creator
            assert saved.dept_approved_at is not None and saved.decided_at >= saved.dept_approved_at
    finally:
        app.dependency_overrides.pop(get_session)
