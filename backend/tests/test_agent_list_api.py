from secrets import token_urlsafe

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.main import app
from app.services.auth import hash_password
from db.engine import get_session
from db.models import Agent, AgentAssignment, User
from db.seed_demo_org import seed_demo_org
from tests.conftest import needs_db


@needs_db
async def test_home_list_only_shows_agents_available_to_signed_in_employee(db_sessions):
    logins = ("G1002", "H1002")
    password = token_urlsafe(24)
    password_hash = hash_password(password)
    async with db_sessions() as session:
        await seed_demo_org(session)
        first, second = [await session.scalar(select(User).where(User.login_id == login)) for login in logins]
        for user in (first, second):
            user.password_hash = password_hash
            user.failed_login_count = 0
            user.locked_until = None

        own_first = Agent(name="개인 1", owner_user_id=first.id, draft_spec={"tools": ["search_doc"]})
        own_second = Agent(name="개인 2", owner_user_id=second.id, draft_spec={"tools": ["search_doc"]})
        dept_first = Agent(name="부서 1", owner_user_id=first.id, scope="dept", draft_spec={})
        dept_second = Agent(name="부서 2", owner_user_id=first.id, scope="dept", draft_spec={})
        company = Agent(name="전사 공유", owner_user_id=first.id, scope="company", draft_spec={})
        disabled = Agent(name="비활성", owner_user_id=first.id, scope="company", status="disabled", draft_spec={})
        agents = (own_first, own_second, dept_first, dept_second, company, disabled)
        session.add_all(agents)
        await session.flush()
        session.add_all([
            AgentAssignment(agent_id=dept_first.id, dept_id=first.dept_id, assigned_by=first.id),
            AgentAssignment(agent_id=dept_second.id, dept_id=second.dept_id, assigned_by=second.id),
        ])
        await session.commit()

    async def test_session():
        async with db_sessions() as session:
            yield session

    fixture_ids = {agent.id for agent in agents}
    app.dependency_overrides[get_session] = test_session
    try:
        for login, own, department in zip(logins, (own_first, own_second), (dept_first, dept_second), strict=True):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
                assert (await client.get("/api/agents")).status_code == 401
                login_response = await client.post("/api/auth/login", json={"login_id": login, "password": password})
                assert login_response.status_code == 200
                response = await client.get("/api/agents")
                assert response.status_code == 200
                visible = {scope: {item["id"] for item in items if item["id"] in fixture_ids}
                           for scope, items in response.json().items()}
                assert visible == {"personal": {own.id}, "dept": {department.id}, "company": {company.id}}
                assert all(set(item) == {"id", "name", "scope", "created_by", "creator_name", "creator_id",
                                         "description", "updated_at", "latest_version_no", "status", "tools",
                                         "subagent_count", "can_chat", "weekly_runs", "weekly_tests"}
                           for items in response.json().values() for item in items)
                filtered = await client.get("/api/agents", params={"q": "search_doc", "status": "draft", "tool": "search_doc"})
                assert filtered.status_code == 200
                matching = [item for items in filtered.json().values() for item in items if item["id"] in fixture_ids]
                assert [item["id"] for item in matching] == [own.id]
                assert matching[0]["can_chat"] is False
    finally:
        app.dependency_overrides.pop(get_session)
