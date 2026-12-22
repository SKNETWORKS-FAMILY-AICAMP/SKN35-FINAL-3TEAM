"""기본 에이전트: 설정 파일 검사, 시드(만들기·그대로·새 버전), 목록에서 빠지고 누구나 쓰는지. 공용 DB 에서 돌리고 되돌린다."""

from sqlalchemy import select, update

from app.services.agent_sharing import can_use_agent, default_agent, visible_agents
from db.models import Agent, AgentVersion, User
from db.seed_default_agent import check_default_agent, load_default_agent, seed_default_agent
from tests.conftest import needs_db

EMPLOYEE = "G1002"  # 기본 에이전트 주인(관리자)이 아닌 직원


def test_default_agent_config_matches_server():
    assert check_default_agent(load_default_agent()) == []


@needs_db
async def test_seed_creates_once_keeps_admin_edits_and_hides_from_lists(db_sessions):
    config = load_default_agent()
    async with db_sessions() as s:
        await s.execute(update(Agent).where(Agent.is_default).values(is_default=False))  # 이미 넣은 기본 에이전트는 이 시험 안에서만 뗀다

        assert (await seed_default_agent(s, config)).startswith("만들었습니다")
        await s.flush()
        agent = await default_agent(s, EMPLOYEE)
        assert agent is not None and agent.scope == "company" and agent.name == config["name"]
        assert "바뀐 것 없음" in await seed_default_agent(s, config)

        # 관리자가 화면에서 올린 버전은 설정 파일이 그대로면 덮지 않는다
        s.add(AgentVersion(agent_id=agent.id, version_no=2, spec={**agent.draft_spec, "system_prompt": "관리자 수정"}))
        await s.flush()
        assert "바뀐 것 없음" in await seed_default_agent(s, config)
        # 설정 파일의 spec 이 바뀌면 새 버전을 올린다
        changed = {**config, "spec": {**config["spec"], "system_prompt": "새 지시"}}
        assert "v3 게시" in await seed_default_agent(s, changed)

        employee = await s.scalar(select(User).where(User.login_id == EMPLOYEE))
        assert agent.id not in [row["id"] for row in await visible_agents(s, employee)]
        assert await can_use_agent(s, agent.id, EMPLOYEE)
