from secrets import token_urlsafe

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select, update

from app.main import app
from app.services.agent_drafts import DraftError, draft_edit, draft_from_published, spec_ready
from app.services.agent_execution import AgentExecution
from app.services.auth import hash_password
from app.services.live_runs import LiveRuns
from app.services.runs import DbApprovalStore, Runner
from db.engine import get_session
from db.models import Agent, AgentTemplate, AgentVersion, User
from db.seed_demo_org import seed_demo_org
from tests.conftest import needs_db
from tests.fakes import make_tools, scripted, test_catalog

SPEC = {"name": "x", "system_prompt": "", "model_id": None, "tools": [], "subagents": [], "middleware": []}


async def test_draft_edit_keeps_only_known_ids():
    tools = make_tools([])
    answer = ('설정입니다:\n{"system_prompt": "문서를 찾아 답하세요.", "model_id": "없는모델", '
              '"tools": ["search_doc", "지어낸_도구", "search_doc"], "subagents": ["없는"], "summary": "문서 검색을 넣었어요."}')
    spec, summary = await draft_edit(scripted(AIMessage(content=answer)), {**SPEC, "model_id": "fake"},
                                     "내규 찾아 주는 에이전트", tools, test_catalog())
    assert (spec["system_prompt"], spec["tools"], spec["subagents"], spec["model_id"]) == \
           ("문서를 찾아 답하세요.", ["search_doc"], [], "fake")
    assert summary == "문서 검색을 넣었어요." and spec["middleware"] == []


async def test_draft_edit_rejects_non_json_answer():
    with pytest.raises(DraftError):
        await draft_edit(scripted(AIMessage(content="잘 모르겠어요")), SPEC, "아무거나", make_tools([]), test_catalog())


def test_published_spec_becomes_draft_with_subagent_ids():
    published = {**SPEC, "subagents": [{"name": "doc-researcher", "description": "d", "system_prompt": "p"},
                                       {"name": "사라진", "description": "d", "system_prompt": "p"}]}
    assert draft_from_published(published)["subagents"] == ["doc-researcher"]


def test_spec_ready_needs_every_tool_and_model():
    tools, models = make_tools([]), test_catalog()
    assert spec_ready({**SPEC, "tools": ["search_doc"]}, tools, models)
    assert not spec_ready({**SPEC, "tools": ["없는_도구"]}, tools, models)
    assert not spec_ready({**SPEC, "model_id": "없는모델"}, tools, models)


@needs_db
async def test_create_from_template_copy_and_description(db_sessions):
    password = token_urlsafe(24)
    async with db_sessions() as session:
        await session.run_sync(lambda s: AgentTemplate.__table__.create(s.connection(), checkfirst=True))  # 되돌리는 트랜잭션 안
        await seed_demo_org(session)
        await session.execute(update(User).where(User.login_id.in_(("admin", "G1002", "G1003"))).values(
            password_hash=hash_password(password), failed_login_count=0, locked_until=None))
        owner = await session.scalar(select(User).where(User.login_id == "G1003"))
        shared = Agent(owner_user_id=owner.id, name="부서 공유", scope="company", draft_spec={})
        hidden = Agent(owner_user_id=owner.id, name="개인", draft_spec={})
        session.add_all([shared, hidden])
        await session.flush()
        session.add_all([AgentVersion(agent_id=shared.id, version_no=1, spec={
            **SPEC, "name": "부서 공유", "system_prompt": "공유된 지시문", "tools": ["search_doc"],
            "subagents": [{"name": "doc-researcher", "description": "d", "system_prompt": "p"}]}),
            AgentVersion(agent_id=hidden.id, version_no=1, spec=SPEC)])
        await session.commit()

    async def test_session():
        async with db_sessions() as session:
            yield session

    tools = make_tools([])
    answer = '{"system_prompt": "메일을 정리하세요.", "tools": ["send_mail"], "summary": "메일 발송을 넣었어요."}'
    execution = AgentExecution(tools, lambda _: scripted(AIMessage(content=answer)), lambda *a, **k: [], InMemorySaver(),
                               Runner(DbApprovalStore(db_sessions)))
    app.dependency_overrides[get_session] = test_session
    app.state.agent_execution, app.state.live_runs = execution, LiveRuns(execution)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as admin, \
                AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
            assert (await admin.post("/api/auth/login", json={"login_id": "admin", "password": password})).status_code == 200
            assert (await client.post("/api/auth/login", json={"login_id": "G1002", "password": password})).status_code == 200

            body = {"name": "문서 도우미", "description": "내규 찾기", "example": "연체 규정 찾아줘",
                    "spec": {**SPEC, "system_prompt": "내규를 찾아 답하세요.", "tools": ["search_doc"]}, "enabled": True}
            assert (await client.post("/api/admin/templates", json=body)).status_code == 403
            ready = (await admin.post("/api/admin/templates", json=body)).json()
            broken = (await admin.post("/api/admin/templates", json={**body, "name": "준비 중",
                                                                     "spec": {**SPEC, "tools": ["없는_도구"]}})).json()
            off = (await admin.post("/api/admin/templates", json={**body, "name": "꺼짐", "enabled": False})).json()
            assert (ready["ready"], broken["ready"], ready["spec"]["name"]) == (True, False, "문서 도우미")
            listed = {t["id"]: t for t in (await client.get("/api/templates")).json()}
            assert ready["id"] in listed and broken["id"] in listed and off["id"] not in listed

            made = await client.post("/api/agents", json={"name": "내 문서 도우미", "from_template_id": ready["id"]})
            assert made.status_code == 201
            detail = (await client.get(f"/api/agents/{made.json()['id']}")).json()
            assert detail["draft_spec"]["system_prompt"] == "내규를 찾아 답하세요." and detail["draft_spec"]["name"] == "내 문서 도우미"
            assert (await client.post("/api/agents", json={"name": "a", "from_template_id": broken["id"]})).status_code == 409
            assert (await client.post("/api/agents", json={"name": "a", "from_template_id": off["id"]})).status_code == 404

            copied = await client.post("/api/agents", json={"name": "복사본", "from_agent_id": shared.id})
            draft = (await client.get(f"/api/agents/{copied.json()['id']}")).json()["draft_spec"]
            assert (draft["system_prompt"], draft["subagents"], draft["name"]) == ("공유된 지시문", ["doc-researcher"], "복사본")
            assert (await client.post("/api/agents", json={"name": "a", "from_agent_id": hidden.id})).status_code == 404

            edited = await client.post("/api/agents/draft-edit", json={"spec": SPEC, "instruction": "메일 정리해서 보내는 에이전트"})
            assert edited.json() == {"spec": {**SPEC, "system_prompt": "메일을 정리하세요.", "tools": ["send_mail"]},
                                     "summary": "메일 발송을 넣었어요."}

            assert (await admin.delete(f"/api/admin/templates/{off['id']}")).status_code == 204
            assert off["id"] not in {t["id"] for t in (await admin.get("/api/admin/templates")).json()}
    finally:
        app.dependency_overrides.pop(get_session)
        app.state.agent_execution = app.state.live_runs = None
