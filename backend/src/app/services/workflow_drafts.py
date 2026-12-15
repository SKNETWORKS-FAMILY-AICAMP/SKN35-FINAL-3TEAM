"""말로 설명해 워크플로 초안 만들기. 저장은 하지 않는다 (화면이 편집기에 펼친 뒤 직원이 저장한다).

모델이 낸 그래프는 게시 때와 같은 검사(EditorGraph.parse)를 거치고, 통과하지 못하면 오류를 알려 주고 다시 시킨다.
에이전트는 직원이 쓸 수 있는 게시 버전만, 툴은 지금 서버에 있는 것만 받는다.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.tools import BaseTool

from agents.workflow.compiler import EditorGraph, GraphError
from app.services.agent_drafts import DraftError, _json_object

DEFAULT_CONFIG = Path(__file__).resolve().parents[3] / "config" / "workflow_draft.yaml"


def load_config(path: str | Path | None = None) -> dict:
    return yaml.safe_load(Path(path or os.environ.get("WORKFLOW_DRAFT_CONFIG") or DEFAULT_CONFIG).read_text(encoding="utf-8"))


def _agents_text(agents: Sequence[Mapping[str, Any]]) -> str:
    lines = [f"- {a['id']} / v{a['latest_version_no']} / {a['name']}: {(a.get('description') or '').strip()}"
             for a in agents if a.get("latest_version_no")]
    return "\n".join(lines) or "(없음)"


def _tools_text(tools: Mapping[str, BaseTool]) -> str:
    return "\n".join(f"- {name} / {(t.metadata or {}).get('display_name', name)} / {(t.metadata or {}).get('effect', 'write')}"
                     for name, t in tools.items()) or "(없음)"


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


def _layout(raw: dict) -> dict:
    """편집기가 다시 정렬하므로 자리만 채운다."""
    for index, node in enumerate(raw.get("nodes") or []):
        node.setdefault("position", {"x": index * 240, "y": 0})
        node.setdefault("data", {}).setdefault("label", node.get("id"))
    for index, edge in enumerate(raw.get("edges") or []):
        edge.setdefault("id", f"e{index + 1}")
    raw.setdefault("inputs", [])
    return raw


async def draft_workflow(model: BaseChatModel, prompt: str, agents: Sequence[Mapping[str, Any]],
                         tools: Mapping[str, BaseTool]) -> tuple[dict, str]:
    """→ (편집기 그래프, 요약). 끝까지 검사를 통과하지 못하면 DraftError."""
    config = load_config()
    published = {int(a["id"]): int(a["latest_version_no"]) for a in agents if a.get("latest_version_no")}
    messages: list = [
        SystemMessage(config["system_prompt"].format(agents=_agents_text(agents), tools=_tools_text(tools))),
        HumanMessage(prompt),
    ]
    problem = "초안을 만들지 못했습니다."
    for _ in range(int(config.get("max_attempts") or 1)):
        try:
            reply = await model.ainvoke(messages)
        except Exception as error:  # 모델 서버 오류는 종류가 많아 한데 묶는다
            raise DraftError("초안 모델을 부르지 못했습니다.") from error
        try:
            answer = _json_object(reply.text)
            raw = _layout(dict(answer.get("graph") or {}))
            graph = EditorGraph.parse(raw)
            _check_refs(graph, published, tools)
            return raw, str(answer.get("summary") or "워크플로 초안을 만들었어요.")
        except (DraftError, GraphError) as error:
            problem = str(error)
            messages += [AIMessage(reply.text), HumanMessage(f"이 그래프는 쓸 수 없습니다: {problem}\n고친 JSON 하나로만 다시 답하세요.")]
    raise DraftError(f"초안 그래프가 올바르지 않습니다: {problem}")
