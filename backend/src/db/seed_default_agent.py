"""기본 에이전트 시드: config/default_agent.yaml 을 검사하고, --apply 일 때만 DB 에 넣는다.

    python -m db.seed_default_agent            # 검사만 (DB 에 쓰지 않는다)
    python -m db.seed_default_agent --apply    # 없으면 만들고, 설정 파일의 spec 이 바뀌었으면 새 버전을 올린다

기본 에이전트는 회사 공개(company) 에이전트 하나다 (agent.is_default). 관리자가 화면에서 고친 버전은
설정 파일이 바뀌지 않는 한 덮지 않는다: 이 시드가 마지막으로 올린 버전(note 로 구분)과만 비교한다.
"""

import argparse
import asyncio
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import func, select

from app.services.agent_drafts import new_spec
from core.config import load_yaml

from .engine import dispose_engine, session_scope
from .models import Agent, AgentVersion, User
from .seed_templates import check_spec

NOTE = "기본 에이전트 설정 파일(config/default_agent.yaml)에서"
FIELDS = ("owner_login_id", "name", "description", "spec")


def load_default_agent(path: Path | None = None) -> dict[str, Any]:
    return load_yaml("default_agent.yaml", path)


def check_default_agent(config: dict[str, Any]) -> list[str]:
    """서버 설정과 안 맞는 곳을 문장으로 돌려준다. 빈 목록이면 통과."""
    return [f"'{key}' 가 없습니다" for key in FIELDS if not config.get(key)] + check_spec(config.get("spec") or {})


async def seed_default_agent(session, config: dict[str, Any]) -> str:
    """기본 에이전트를 만들거나 설정 파일에 맞춘다. 한 일을 문장으로 돌려준다."""
    owner = await session.scalar(select(User.id).where(User.login_id == config["owner_login_id"]))
    if owner is None:
        raise ValueError(f"주인 계정이 없습니다: {config['owner_login_id']}")
    spec = new_spec(config["name"], config["spec"])
    agent = await session.scalar(select(Agent).where(Agent.is_default).with_for_update())
    if agent is None:
        agent = Agent(owner_user_id=owner, name=config["name"], description=config["description"],
                      draft_spec=spec, scope="company", is_default=True)
        session.add(agent)
        await session.flush()
        session.add(AgentVersion(agent_id=agent.id, version_no=1, spec=spec, published_by=owner, note=NOTE))
        return f"만들었습니다: {agent.name} (agent {agent.id}, v1)"

    changed = []
    if (agent.name, agent.description) != (config["name"], config["description"]):
        agent.name, agent.description = config["name"], config["description"]
        changed.append("이름·설명")
    seeded = await session.scalar(select(AgentVersion.spec).where(AgentVersion.agent_id == agent.id, AgentVersion.note == NOTE)
                                  .order_by(AgentVersion.version_no.desc()).limit(1))
    if seeded != spec:
        latest = await session.scalar(select(func.max(AgentVersion.version_no)).where(AgentVersion.agent_id == agent.id))
        version = (latest or 0) + 1
        agent.draft_spec = spec
        session.add(AgentVersion(agent_id=agent.id, version_no=version, spec=spec, published_by=owner, note=NOTE))
        changed.append(f"v{version} 게시")
    if changed:
        agent.updated_at = func.now()
    return f"{agent.name} (agent {agent.id}): {', '.join(changed) if changed else '바뀐 것 없음'}"


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="검사를 통과하면 DB 에 넣는다")
    args = parser.parse_args()
    load_dotenv(Path(__file__).resolve().parents[3] / ".env")

    config = load_default_agent()
    problems = check_default_agent(config)
    print(f"{'실패' if problems else '통과'}  {config.get('name', '')}")
    for problem in problems:
        print(f"      - {problem}")
    if problems or not args.apply:
        raise SystemExit(1 if problems else 0)

    try:
        async with session_scope() as session, session.begin():
            print(await seed_default_agent(session, config))
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)  # Windows 기본 루프로는 psycopg 가 DB 에 붙지 못한다
