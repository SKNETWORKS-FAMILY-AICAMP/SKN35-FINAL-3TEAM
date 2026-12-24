"""말로 설명해 워크플로 초안 만들기. 저장은 하지 않는다 (화면이 편집기에 펼친 뒤 직원이 저장한다).

모델이 낸 그래프는 게시 때와 같은 검사(EditorGraph.parse)를 거치고, 통과하지 못하면 오류를 알려 주고 다시 시킨다.
에이전트는 직원이 쓸 수 있는 게시 버전만, 툴은 지금 서버에 있는 것만 받는다.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import BaseTool

from agents.workflow.compiler import EditorGraph, GraphError
from agents.workflow.nodes import tool_params
from app.services.agent_drafts import DraftAnswerError, ask_json, json_model
from core.config import load_yaml

log = logging.getLogger(__name__)


def load_config(path: str | Path | None = None) -> dict:
    return load_yaml("workflow_draft.yaml", path)


def _agents_text(agents: Sequence[Mapping[str, Any]]) -> str:
    lines = [f"- agent_id {a['id']}, version_no {a['latest_version_no']} / {a['name']}: {(a.get('description') or '').strip()}"
             for a in agents if a.get("latest_version_no")]
    return "\n".join(lines) or "(없음)"


def _tools_text(tools: Mapping[str, BaseTool]) -> str:
    """툴마다 넘길 값의 이름까지 적는다. 이름을 모르면 모델이 args 의 key 를 지어낸다."""
    def line(name: str, tool: BaseTool) -> str:
        meta = tool.metadata or {}
        params = ", ".join(p["name"] + ("(필수)" if p["required"] else "") for p in tool_params(tool))
        return f"- {name} / {meta.get('display_name', name)} / {meta.get('effect', 'write')} / {params or '없음'}"
    return "\n".join(line(name, tool) for name, tool in tools.items()) or "(없음)"


def _check_refs(graph: EditorGraph, agents: Mapping[int, int], tools: Mapping[str, BaseTool]) -> None:
    """목록에 없는 에이전트(또는 다른 버전)·툴을 쓴 칸이 있으면 GraphError."""
    for node in graph.of_type("agent", "loop"):
        if agents.get(node.data.agent_id) is None or node.data.version_no > agents[node.data.agent_id]:
            raise GraphError(f"{node.name}: 목록에 없는 에이전트·버전입니다 ({node.data.agent_id} v{node.data.version_no}).")
    for node in graph.of_type("tool"):
        if node.data.tool_id not in tools:
            raise GraphError(f"{node.name}: 목록에 없는 툴입니다 ({node.data.tool_id}).")
    if graph.of_type("subworkflow"):
        raise GraphError("초안에서는 하위 워크플로 칸을 쓰지 않습니다.")


def _text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _pairs(value: Any) -> list[dict]:
    """값 목록 [{key, value}]. 모델이 {이름: 값} 으로 적거나 값을 숫자로 적어도 받는다."""
    items = [{"key": key, "value": item} for key, item in value.items()] if isinstance(value, Mapping) else value or []
    return [{**item, "value": _text(item.get("value", ""))} if isinstance(item, Mapping) else item for item in items]


PAIRS = {"end": "outputs", "tool": "args", "transform": "assignments"}  # 값 목록을 담는 칸 → 그 이름


def _tidy(raw: dict, agents: Mapping[int, int], tools: Mapping[str, BaseTool]) -> dict:
    """뜻은 맞고 적는 모양만 어긋난 곳을 고친다. 뜻을 짐작해야 하는 것은 고치지 않고 검사에서 걸리게 둔다.
    자리는 편집기가 다시 정렬하므로 채우기만 한다."""
    for index, node in enumerate(raw.get("nodes") or []):
        node.setdefault("position", {"x": index * 240, "y": 0})
        kind, data = node.get("type"), {key: value for key, value in (node.get("data") or {}).items() if value is not None}
        data.setdefault("label", node.get("id"))
        if kind in ("agent", "loop"):
            agent_id = str(data.get("agent_id", "")).strip()
            if agent_id.isdigit() and int(agent_id) in agents:  # 초안은 늘 지금 게시된 버전을 쓴다
                data["agent_id"], data["version_no"] = int(agent_id), agents[int(agent_id)]
        if kind in PAIRS and PAIRS[kind] in data:
            data[PAIRS[kind]] = _pairs(data[PAIRS[kind]])
        if kind == "tool" and data.get("tool_id") in tools:
            known = {p["name"] for p in tool_params(tools[data["tool_id"]])}
            data["args"] = [arg for arg in data.get("args") or [] if not isinstance(arg, Mapping) or arg.get("key") in known]
        if kind == "notify":
            data.setdefault("channel", "inbox")
        node["data"] = data
    for index, edge in enumerate(raw.get("edges") or []):
        edge.setdefault("id", f"e{index + 1}")
    raw.setdefault("inputs", [])
    return raw


async def draft_workflow(model: BaseChatModel, prompt: str, agents: Sequence[Mapping[str, Any]],
                         tools: Mapping[str, BaseTool]) -> tuple[dict, str]:
    """→ (편집기 그래프, 요약). 모델을 못 부르면 DraftError, 끝까지 검사를 통과하지 못하면 DraftAnswerError."""
    config = load_config()
    published = {int(a["id"]): int(a["latest_version_no"]) for a in agents if a.get("latest_version_no")}
    messages: list = [
        SystemMessage(config["system_prompt"].format(agents=_agents_text(agents), tools=_tools_text(tools))),
        HumanMessage(prompt),
    ]

    def check(answer: dict) -> tuple[dict, str]:
        try:
            raw = _tidy(dict(answer.get("graph") or {}), published, tools)
        except (AttributeError, TypeError, ValueError) as error:
            raise DraftAnswerError("graph 의 nodes·edges·data 가 안내한 JSON 모양과 다릅니다.") from error
        try:
            _check_refs(EditorGraph.parse(raw), published, tools)
        except GraphError as error:
            raise DraftAnswerError(str(error)) from error
        return raw, str(answer.get("summary") or "워크플로 초안을 만들었어요.")

    try:
        return await ask_json(json_model(model, config), messages, int(config.get("max_attempts") or 1), check)
    except DraftAnswerError as error:
        log.warning("워크플로 초안이 검사를 통과하지 못함: %s", error)  # 사용 기록에는 이유가 남지 않는다
        raise DraftAnswerError(f"초안 그래프가 올바르지 않습니다: {error}") from error
