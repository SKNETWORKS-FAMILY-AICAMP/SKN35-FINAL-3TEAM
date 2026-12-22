"""추천 템플릿 시드: config/templates/*.json 을 검사하고, --apply 일 때만 agent_template 에 넣는다.

    python -m db.seed_templates            # 검사만 (DB 에 쓰지 않는다)
    python -m db.seed_templates --apply    # 같은 이름이 없는 것만 꺼진 상태(enabled=false)로 넣는다

관리자가 화면에서 내용을 확인한 뒤 켠다. 이미 있는 이름은 건드리지 않는다 (관리자가 고친 것을 덮지 않기 위해).
"""

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import select

from agents.deep.subagents import load_subagents
from app.services.agent_drafts import new_spec
from core.config import config_dir, load_yaml
from core.middleware.stack import load_middleware_config

from .engine import dispose_engine, session_scope
from .models import AgentTemplate

FIELDS = ("name", "description", "example", "category", "display_order", "spec")


def template_dir() -> Path:
    return config_dir() / "templates"


def load_seed_templates(path: Path | None = None) -> dict[str, dict[str, Any]]:
    """파일 이름(확장자 뺀 것) → 템플릿 내용."""
    folder = path or template_dir()
    return {file.stem: json.loads(file.read_text(encoding="utf-8")) for file in sorted(folder.glob("*.json"))}


def check_template(template: dict[str, Any]) -> list[str]:
    """서버 설정과 안 맞는 곳을 문장으로 돌려준다. 빈 목록이면 통과."""
    return [f"'{key}' 가 없습니다" for key in FIELDS if key not in template] + check_spec(template.get("spec") or {})


def check_spec(spec: dict[str, Any]) -> list[str]:
    """spec 이 서버 설정(도구·서브에이전트 프리셋·미들웨어)과 안 맞는 곳. 기본 에이전트 시드도 쓴다."""
    problems: list[str] = []
    tools = load_yaml("tools.yaml")["tools"]
    presets = load_subagents()
    selectable = load_middleware_config().selectable

    if not str(spec.get("system_prompt") or "").strip():
        problems.append("system_prompt 가 비었습니다")
    for name in spec.get("tools") or []:
        if name not in tools:
            problems.append(f"없는 도구: {name}")
        elif not tools[name].get("enabled", False):
            problems.append(f"꺼진 도구: {name}")
    for name in spec.get("subagents") or []:
        if name not in presets:
            problems.append(f"없는 서브에이전트: {name}")
    for item in spec.get("middleware") or []:
        key = item.get("key") if isinstance(item, dict) else item
        if key not in selectable:
            problems.append(f"고를 수 없는 미들웨어: {key}")
            continue
        extra = set((item.get("params") or {}) if isinstance(item, dict) else {}) - set(selectable[key].get("params") or [])
        if extra:
            problems.append(f"{key} 에 없는 params: {', '.join(sorted(extra))}")
    if not spec.get("tools") and not spec.get("subagents"):
        problems.append("도구도 서브에이전트도 없습니다")
    return problems


async def seed_templates(session, templates: dict[str, dict[str, Any]]) -> list[str]:
    """같은 이름이 없는 템플릿만 꺼진 상태로 넣고, 넣은 이름을 돌려준다."""
    names = [t["name"] for t in templates.values()]
    existing = set(await session.scalars(select(AgentTemplate.name).where(AgentTemplate.name.in_(names))))
    added = []
    for template in templates.values():
        if template["name"] in existing:
            continue
        session.add(AgentTemplate(name=template["name"], description=template["description"],
                                  example=template["example"], category=template["category"],
                                  display_order=template["display_order"],
                                  spec=new_spec(template["name"], template["spec"]), enabled=False))
        added.append(template["name"])
    return added


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="검사를 통과하면 DB 에 넣는다")
    args = parser.parse_args()
    load_dotenv(Path(__file__).resolve().parents[3] / ".env")

    templates = load_seed_templates()
    failed = {stem: problems for stem, t in templates.items() if (problems := check_template(t))}
    for stem, template in templates.items():
        print(f"{'실패' if stem in failed else '통과'}  {stem}  {template.get('name', '')}")
        for problem in failed.get(stem, []):
            print(f"      - {problem}")
    if failed or not args.apply:
        raise SystemExit(1 if failed else 0)

    try:
        async with session_scope() as session, session.begin():
            added = await seed_templates(session, templates)
    finally:
        await dispose_engine()
    print(f"템플릿 {len(added)}개 추가 (꺼진 상태): {', '.join(added) or '없음'}")


if __name__ == "__main__":
    # Windows 기본 Proactor 루프는 psycopg async 가 못 쓴다: 앱(app.main:selector_loop)처럼 Selector 루프로 돈다
    asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)
