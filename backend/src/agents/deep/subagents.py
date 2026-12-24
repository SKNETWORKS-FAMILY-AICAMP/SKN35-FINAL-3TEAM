"""플랫폼 기본 서브에이전트 목록 (config/subagents.yaml + 업종 프로필) → SubAgentSpec.

불러올 때 확인하는 것:
- 적은 툴 ID 가 config/tools.yaml 에 있고 켜져 있는지
- 발송 툴(effect: send)이 없는지 (보내는 일은 메인 에이전트가 한다)
- 툴을 적었는지. 글만 쓰는 서브에이전트는 [] 로 적는다 (빠뜨린 것과 구분한다)
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from agents.deep.builder import SubAgentSpec
from core.config import load_yaml

BLOCKED_EFFECTS = frozenset({"send"})


@dataclass(frozen=True)
class SubAgentEntry:
    label: str  # 화면 이름
    spec: SubAgentSpec
    icon: str | None = None  # 화면 카드 아이콘 키 (template_icons.yaml 의 icons)


def _tool_effects(path: str | Path | None) -> dict[str, str]:
    """켜진 툴 ID → effect."""
    tools = load_yaml("tools.yaml", path)["tools"]
    return {tool_id: entry["effect"] for tool_id, entry in tools.items() if entry.get("enabled")}


def load_subagents(
    path: str | Path | None = None,
    *,
    tools_path: str | Path | None = None,
) -> dict[str, SubAgentEntry]:
    effects = _tool_effects(tools_path)
    raw: Mapping[str, Mapping] = load_yaml("subagents.yaml", path)["subagents"]

    entries: dict[str, SubAgentEntry] = {}
    for name, item in raw.items():
        if item.get("tools") is None:
            raise ValueError(f"서브에이전트 {name}: 툴을 적어야 합니다 (툴 없이 글만 쓰면 [])")
        tools = tuple(item["tools"])
        unknown = [t for t in tools if t not in effects]
        if unknown:
            raise ValueError(f"서브에이전트 {name}: 없거나 꺼진 툴입니다: {', '.join(unknown)}")
        blocked = [t for t in tools if effects[t] in BLOCKED_EFFECTS]
        if blocked:
            raise ValueError(f"서브에이전트 {name}: 발송 툴은 넣을 수 없습니다: {', '.join(blocked)}")
        entries[name] = SubAgentEntry(
            label=item["label"],
            icon=item.get("icon"),
            spec=SubAgentSpec(
                name=name,
                description=item["description"],
                system_prompt=item["system_prompt"],
                tools=tools,
                model_id=item.get("model"),
            ),
        )
    return entries
