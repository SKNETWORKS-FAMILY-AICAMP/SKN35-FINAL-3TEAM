"""플랫폼 기본 서브에이전트 목록 (config/subagents.yaml) → SubAgentSpec.

불러올 때 확인하는 것:
- 적은 툴 ID 가 config/tools.yaml 에 있고 켜져 있는지
- 발송 툴(effect: send)이 없는지 (보내는 일은 메인 에이전트가 한다)
- 툴을 하나 이상 적었는지 (비우면 deepagents 가 메인 툴을 전부 물려준다)
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml

from agents.deep.builder import SubAgentSpec

CONFIG_DIR = Path(__file__).resolve().parents[3] / "config"
DEFAULT_SUBAGENTS_PATH = CONFIG_DIR / "subagents.yaml"
DEFAULT_TOOLS_PATH = CONFIG_DIR / "tools.yaml"
BLOCKED_EFFECTS = frozenset({"send"})


@dataclass(frozen=True)
class SubAgentEntry:
    label: str  # 화면 이름
    spec: SubAgentSpec


def _tool_effects(path: Path) -> dict[str, str]:
    """켜진 툴 ID → effect."""
    tools = yaml.safe_load(path.read_text(encoding="utf-8"))["tools"]
    return {tool_id: entry["effect"] for tool_id, entry in tools.items() if entry.get("enabled")}


def load_subagents(
    path: str | Path | None = None,
    *,
    tools_path: str | Path | None = None,
) -> dict[str, SubAgentEntry]:
    path = Path(path or os.environ.get("SUBAGENTS_CONFIG") or DEFAULT_SUBAGENTS_PATH)
    effects = _tool_effects(Path(tools_path or os.environ.get("TOOLS_CONFIG") or DEFAULT_TOOLS_PATH))
    raw: Mapping[str, Mapping] = yaml.safe_load(path.read_text(encoding="utf-8"))["subagents"]

    entries: dict[str, SubAgentEntry] = {}
    for name, item in raw.items():
        tools = tuple(item.get("tools") or ())
        if not tools:
            raise ValueError(f"서브에이전트 {name}: 툴을 하나 이상 적어야 합니다")
        unknown = [t for t in tools if t not in effects]
        if unknown:
            raise ValueError(f"서브에이전트 {name}: 없거나 꺼진 툴입니다: {', '.join(unknown)}")
        blocked = [t for t in tools if effects[t] in BLOCKED_EFFECTS]
        if blocked:
            raise ValueError(f"서브에이전트 {name}: 발송 툴은 넣을 수 없습니다: {', '.join(blocked)}")
        entries[name] = SubAgentEntry(
            label=item["label"],
            spec=SubAgentSpec(
                name=name,
                description=item["description"],
                system_prompt=item["system_prompt"],
                tools=tools,
                model_id=item.get("model"),
            ),
        )
    return entries
