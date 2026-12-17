"""템플릿 카드 아이콘: 저장할 때 모델이 묶음에서 고르고 spec.icon 에 넣는다. 에이전트 초안으로는 복사하지 않는다."""

import asyncio
from secrets import token_urlsafe

from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select, update

from app.main import app
from app.routers import templates as templates_router
from app.services.agent_execution import AgentExecution
from app.services.auth import hash_password
from app.services.live_runs import LiveRuns
from app.services.runs import DbApprovalStore, Runner
from app.services.template_icons import icon_config, parse_icon, pick_icon, without_icon
from db.engine import get_session
from db.models import AgentTemplate, User
from db.seed_demo_org import seed_demo_org
from tests.conftest import needs_db
from tests.fakes import make_tools, scripted, test_catalog

ICONS = {"calculator": "계산", "trending-up": "시장", "landmark": "은행"}
CONFIG = {"icons": ICONS, "timeout_seconds": 1}


def test_parse_icon_takes_only_keys_in_the_list():
    assert parse_icon("trending-up", ICONS) == "trending-up"
    assert parse_icon('"Landmark" 가 어울립니다', ICONS) == "landmark"
    assert parse_icon("그래프 아이콘", ICONS) is None
    assert parse_icon("chart-line", ICONS) is None  # 목록에 없는 키는 쓰지 않는다


def test_config_icons_are_lowercase_kebab_keys():
    icons = icon_config()["icons"]
    assert len(icons) >= 40
    assert all(parse_icon(key, icons) == key for key in icons)


def test_without_icon_keeps_the_rest_of_spec():
    assert without_icon({"name": "a", "tools": ["x"], "icon": "calculator"}) == {"name": "a", "tools": ["x"]}


async def test_pick_icon_returns_none_when_model_fails_or_is_slow():
    assert await pick_icon(scripted(AIMessage(content="calculator")), "계산", None, None, [], CONFIG) == "calculator"

    class Broken:
        async def ainvoke(self, _messages):
            raise RuntimeError("모델 서버 꺼짐")

    class Slow:
        async def ainvoke(self, _messages):
            await asyncio.sleep(5)

    assert await pick_icon(Broken(), "계산", None, None, [], CONFIG) is None
    assert await pick_icon(Slow(), "계산", None, None, [], CONFIG) is None


@needs_db
async def test_template_save_picks_icon_once_and_agent_copy_drops_it(db_sessions, monkeypatch):
    password = token_urlsafe(24)
    async with db_sessions() as session:
        await seed_demo_org(session)
        await session.execute(update(User).where(User.login_id.in_(("admin", "G1002"))).values(
            password_hash=hash_password(password), failed_login_count=0, locked_until=None))
        await session.commit()

    async def test_session():
        async with db_sessions() as session:
            yield session

    asked: list[str] = []
    answers = iter(["landmark", "trending-up"])

    def resolve(model_id: str):
        asked.append(model_id)
        return scripted(AIMessage(content=next(answers)))

    monkeypatch.setattr(templates_router, "load_catalog", test_catalog)
    monkeypatch.setattr(templates_router, "draft_model", lambda models, requested, configured: "main")
    monkeypatch.setattr(templates_router, "icon_config", lambda: CONFIG)
    execution = AgentExecution(make_tools([]), resolve, lambda *a, **k: [], InMemorySaver(),
                               Runner(DbApprovalStore(db_sessions)))
    app.dependency_overrides[get_session] = test_session
    app.state.agent_execution, app.state.live_runs = execution, LiveRuns(execution)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as admin, \
                AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
            assert (await admin.post("/api/auth/login", json={"login_id": "admin", "password": password})).status_code == 200
            assert (await client.post("/api/auth/login", json={"login_id": "G1002", "password": password})).status_code == 200
            spec = {"name": "x", "system_prompt": "여신 만기를 안내합니다.", "model_id": None, "tools": ["search_doc"],
                    "subagents": [], "middleware": []}
            body = {"name": "만기 안내", "description": "만기 여신 정리", "example": None, "spec": spec, "enabled": True}

            made = (await admin.post("/api/admin/templates", json=body)).json()
            assert made["spec"]["icon"] == "landmark" and asked == ["main"]

            same = (await admin.put(f"/api/admin/templates/{made['id']}", json={**body, "spec": made["spec"]})).json()
            assert same["spec"]["icon"] == "landmark" and len(asked) == 1  # 바뀐 게 없으면 다시 묻지 않는다

            changed = (await admin.put(f"/api/admin/templates/{made['id']}",
                                       json={**body, "description": "환율 추이 보고"})).json()
            assert changed["spec"]["icon"] == "trending-up" and len(asked) == 2

            agent = (await client.post("/api/agents", json={"name": "내 만기 안내", "from_template_id": made["id"]})).json()
            draft = (await client.get(f"/api/agents/{agent['id']}")).json()["draft_spec"]
            assert "icon" not in draft and draft["system_prompt"] == "여신 만기를 안내합니다."

            async with db_sessions() as session:
                stored = await session.scalar(select(AgentTemplate.spec).where(AgentTemplate.id == made["id"]))
            assert stored["icon"] == "trending-up"
    finally:
        app.dependency_overrides.pop(get_session)
        app.state.agent_execution = app.state.live_runs = None
