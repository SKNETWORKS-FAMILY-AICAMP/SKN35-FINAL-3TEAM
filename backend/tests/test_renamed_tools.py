"""없앤 도구의 예전 ID 가 저장된 에이전트에 남아 있어도 지금 도구로 읽힌다 (config/tools.yaml renamed_tools)."""

import json

from sqlalchemy import select, text

from app.services.run_steps import StepLabels
from core.config import load_yaml
from core.renamed_tools import renamed_tools, with_current_tools
from db.models import Agent, AgentVersion, User
from tests.conftest import needs_db
from tests.fakes import make_tools

OLD = {"name": "옛 에이전트", "tools": ["search_doc", "add", "calculate", "multiply", "today"],
       "subagents": ["calculator", {"name": "계산 담당", "tools": ["subtract", "multiply"]}, {"agent_id": 1, "version_no": 1}]}
NEW = {"name": "옛 에이전트", "tools": ["search_doc", "calculate", "today"],
       "subagents": ["calculator", {"name": "계산 담당", "tools": ["calculate"]}, {"agent_id": 1, "version_no": 1}]}


def test_renamed_ids_point_to_live_tools_only():
    tools = load_yaml("tools.yaml")["tools"]
    for old, new in renamed_tools().items():
        assert old not in tools, f"{old}: 아직 등록된 도구입니다"
        assert tools[new]["enabled"], f"{new}: 꺼진 도구입니다"


def test_old_ids_become_current_ones_everywhere_in_a_spec():
    before = json.dumps(OLD)
    assert with_current_tools(OLD) == NEW
    assert json.dumps(OLD) == before  # 받은 값은 고치지 않는다
    assert with_current_tools(NEW) is NEW
    for value in (None, ["add"], {}, {"tools": None}, {"tools": "add"}, {"subagents": None}):  # spec 이 아닌 값·빈 초안
        assert with_current_tools(value) == value


def test_past_chats_show_the_current_tool_name():
    labels = StepLabels(make_tools([]))
    labels.tools["calculate"], labels.reads = "계산", labels.reads | {"calculate"}
    assert labels.tool("multiply") == "계산" and labels.is_read("multiply")
    assert labels.tool("없는_도구") == "없는_도구"


@needs_db
async def test_saved_agents_are_read_with_current_ids(db_sessions):
    async with db_sessions() as session:
        owner = await session.scalar(select(User.id).order_by(User.id).limit(1))
        agent = Agent(owner_user_id=owner, name=OLD["name"], draft_spec={})
        session.add(agent)
        await session.flush()
        # 예전 코드가 저장한 그대로 (바꿔 쓰지 않게 SQL 로)
        await session.execute(text("UPDATE agent SET draft_spec = CAST(:s AS jsonb) WHERE id = :i"), {"s": json.dumps(OLD), "i": agent.id})
        await session.execute(text("INSERT INTO agent_version (agent_id, version_no, spec) VALUES (:i, 1, CAST(:s AS jsonb))"),
                              {"s": json.dumps(OLD), "i": agent.id})
        await session.refresh(agent)
        assert agent.draft_spec == NEW
        assert await session.scalar(select(AgentVersion.spec).where(AgentVersion.agent_id == agent.id)) == NEW
        latest = select(AgentVersion.spec).where(AgentVersion.agent_id == Agent.id).correlate(Agent).scalar_subquery()
        assert (await session.execute(select(latest.label("spec")).where(Agent.id == agent.id))).scalar_one() == NEW
        # 안쪽만 꺼내는 질의도 그대로 된다 (routers/chat.py AGENT_TOOLS)
        assert await session.scalar(select(AgentVersion.spec["subagents"]).where(AgentVersion.agent_id == agent.id)) == OLD["subagents"]
        agent.draft_spec = OLD  # 열어 둔 화면이 예전 ID 로 저장해도 지금 ID 로 들어간다
        await session.flush()
        saved = await session.scalar(text("SELECT draft_spec FROM agent WHERE id = :i"), {"i": agent.id})
        assert saved == NEW
