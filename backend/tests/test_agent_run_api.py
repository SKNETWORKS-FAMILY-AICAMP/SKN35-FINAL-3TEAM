import json
from contextlib import asynccontextmanager
from contextvars import ContextVar
from secrets import token_urlsafe
from uuid import UUID

from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.main import app
from app.routers.agents import get_agent_execution
from app.services.agent_execution import AgentExecution
from app.services.auth import hash_password
from app.services.runs import DbApprovalStore, Runner
from core.middleware.stack import GuardDeps, load_middleware_config, middleware_factory
from core.models import load_catalog
from core.tools.get_review_case import GetReviewCaseTool
from core.tools.registry import tool_registry
from core.tools.review_store import ReviewStore
from db.engine import get_session
from db.models import Agent, AgentVersion, AuditLog, ChatSession, User
from db.seed_demo_org import seed_demo_org
from db.seed_department_policy import seed_department_policy
from permission.store import build_permission_stores, load_permission_config
from tests.conftest import needs_db
from tests.fakes import call_tool, scripted


@needs_db
async def test_shared_agent_runs_with_callers_department(db_sessions, tmp_path):
    creator_login = "demo.credit-risk.associate"
    other_login = "demo.digital-it.associate"
    password = token_urlsafe(24)
    async with db_sessions() as session:
        await seed_demo_org(session)
        await seed_department_policy(session)
        await session.execute(update(User).where(User.login_id.in_((creator_login, other_login))).values(
            password_hash=hash_password(password), failed_login_count=0, locked_until=None,
        ))
        creator = await session.scalar(select(User).where(User.login_id == creator_login))
        other = await session.scalar(select(User).where(User.login_id == other_login))
        shared = Agent(owner_user_id=creator.id, name="심사 조회", scope="company", draft_spec={"unused": True})
        private = Agent(owner_user_id=creator.id, name="개인 에이전트", draft_spec={})
        unpublished = Agent(owner_user_id=creator.id, name="게시 전", scope="company", draft_spec={})
        session.add_all([shared, private, unpublished])
        await session.flush()
        published = {"name": "review", "system_prompt": "심사 건을 조회하세요.", "tools": ["get_review_case"]}
        session.add_all([
            AgentVersion(agent_id=shared.id, version_no=1, spec={"name": "old"}),
            AgentVersion(agent_id=shared.id, version_no=2, spec=published),
            AgentVersion(agent_id=private.id, version_no=1, spec=published),
        ])
        await session.commit()

    cases = tmp_path / "review_cases.json"
    cases.write_text(json.dumps([{
        "case_id": "REVIEW-TEST", "applicant_name": "company", "product_name": "credit",
        "requested_amount": 100, "status": "review", "dept_id": creator.dept_id,
        "security_grade": 2, "submitted_docs": [], "missing_docs": [],
    }]), encoding="utf-8")
    tools = tool_registry([GetReviewCaseTool(ReviewStore(cases, tmp_path / "requests.sqlite3"))])

    # HTTP dependencies and the graph use the same rollback transaction in this test.
    request_db: ContextVar[AsyncSession] = ContextVar("request_db")

    async def test_session():
        async with db_sessions() as session:
            token = request_db.set(session)
            try:
                yield session
            finally:
                request_db.reset(token)

    @asynccontextmanager
    async def graph_sessions():
        yield request_db.get()

    stores = build_permission_stores(load_permission_config(), graph_sessions)
    catalog = load_catalog()
    guards = GuardDeps(checker=stores.checker, audit=stores.audit, tools=tools, doc_grades=stores.doc_grades)
    execution = AgentExecution(
        tools, lambda _: scripted(call_tool("get_review_case", {"case_id": "REVIEW-TEST"}, "lookup"),
                                  AIMessage(content="처리 완료")),
        middleware_factory(load_middleware_config(), guards, catalog),
        InMemorySaver(), Runner(DbApprovalStore(graph_sessions)),
    )
    app.dependency_overrides[get_session] = test_session
    app.dependency_overrides[get_agent_execution] = lambda: execution
    try:
        results = []
        for login_id in (creator_login, other_login):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
                login = await client.post("/api/auth/login", json={"login_id": login_id, "password": password})
                assert login.status_code == 200
                assert (await client.post(f"/api/agents/{unpublished.id}/run", json={"message": "조회"})).status_code == 409
                if login_id == other_login:
                    assert (await client.post(f"/api/agents/{private.id}/run", json={"message": "조회"})).status_code == 404
                    spoof = await client.post(f"/api/agents/{shared.id}/run",
                                              json={"message": "조회", "dept_id": creator.dept_id})
                    assert spoof.status_code == 422
                response = await client.post(f"/api/agents/{shared.id}/run", json={"message": "조회"})
                assert response.status_code == 200
                assert response.json()["version_no"] == 2 and response.json()["status"] == "completed"
                results.append(response.json()["session_id"])
        assert len(set(results)) == 2

        async with db_sessions() as session:
            for user, expected, thread in zip((creator, other), ("allow", "deny"), results, strict=True):
                chat = await session.get(ChatSession, UUID(thread))
                record = (await session.scalars(select(AuditLog).where(AuditLog.session_id == chat.id))).one()
                assert chat.user_id == user.id and chat.agent_version_no == 2
                assert record.user_id == user.id and record.principal_snapshot["dept_id"] == user.dept_id
                assert record.decision == expected and record.executed == (expected == "allow")
                if expected == "allow":
                    assert record.tool_ok
    finally:
        app.dependency_overrides.pop(get_session)
        app.dependency_overrides.pop(get_agent_execution)
