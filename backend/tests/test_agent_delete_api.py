from secrets import token_urlsafe

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.main import app
from app.services.auth import hash_password
from db.engine import get_session
from db.models import Agent, AgentVersion, AuditLog, ChatSession, User, Workflow
from db.seed_demo_org import seed_demo_org
from tests.conftest import needs_db


@needs_db
async def test_owner_deletes_unused_agent_and_others_cannot(db_sessions):
    password = token_urlsafe(24)
    async with db_sessions() as session:
        await seed_demo_org(session)
        owner, other = [await session.scalar(select(User).where(User.login_id == login)) for login in ("G1002", "H1002")]
        for user in (owner, other):
            user.password_hash = hash_password(password)
            user.failed_login_count = 0
            user.locked_until = None
        unused = Agent(name="지울 에이전트", owner_user_id=owner.id, draft_spec={"tools": []})
        used_by_flow = Agent(name="워크플로가 쓰는 에이전트", owner_user_id=owner.id, draft_spec={})
        used_as_sub = Agent(name="서브로 쓰이는 에이전트", owner_user_id=owner.id, draft_spec={})
        session.add_all([unused, used_by_flow, used_as_sub])
        await session.flush()
        session.add(AgentVersion(agent_id=unused.id, version_no=1, spec={"tools": []}))
        chat = ChatSession(user_id=owner.id, agent_id=unused.id, agent_version_no=1, title="지울 에이전트와 대화")
        session.add(chat)
        session.add(Workflow(name="쓰는 워크플로", owner_user_id=owner.id,
                             draft_graph={"nodes": [{"id": "a", "type": "agent", "agent_id": used_by_flow.id, "version_no": 1}]}))
        session.add(Agent(name="부모 에이전트", owner_user_id=other.id,
                          draft_spec={"subagents": [{"agent_id": str(used_as_sub.id), "version_no": 1}]}))
        await session.commit()
        ids = (unused.id, used_by_flow.id, used_as_sub.id)
        chat_id = chat.id

    async def test_session():
        async with db_sessions() as session:
            yield session

    app.dependency_overrides[get_session] = test_session
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
            assert (await client.post("/api/auth/login", json={"login_id": "H1002", "password": password})).status_code == 200
            assert (await client.delete(f"/api/agents/{ids[0]}")).status_code == 403  # 남의 개인 에이전트

        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
            assert (await client.post("/api/auth/login", json={"login_id": "G1002", "password": password})).status_code == 200
            flow = await client.delete(f"/api/agents/{ids[1]}")
            assert flow.status_code == 409 and "쓰는 워크플로" in flow.json()["detail"]
            sub = await client.delete(f"/api/agents/{ids[2]}")  # 참조 id 가 문자열이어도 찾는다
            assert sub.status_code == 409 and "부모 에이전트" in sub.json()["detail"]
            assert (await client.delete(f"/api/agents/{ids[0]}")).status_code == 204
            assert (await client.get(f"/api/agents/{ids[0]}")).status_code == 404
    finally:
        app.dependency_overrides.pop(get_session)

    async with db_sessions() as session:
        assert await session.get(Agent, ids[0]) is None
        kept = await session.get(ChatSession, chat_id)
        assert kept is not None and kept.agent_removed and kept.agent_id is None  # 대화는 남고 삭제됨 표시
        assert await session.scalar(select(AgentVersion.id).where(AgentVersion.agent_id == ids[0])) is None
        assert await session.scalar(select(AuditLog.id).where(AuditLog.event_type == "agent_deleted",
                                                              AuditLog.agent_id == ids[0])) is not None

