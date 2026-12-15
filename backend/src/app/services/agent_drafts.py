"""에이전트 초안 만들기: 추천 템플릿·다른 에이전트 복사·말로 설명.

초안(agent.draft_spec)은 화면 모양 그대로다: 서브에이전트는 기본 서브에이전트 id 목록.
게시할 때 routers/agents.py 의 publish 가 id 를 서브에이전트 설정으로 풀어 버전에 굳힌다.
"""

import json
import os
from dataclasses import asdict
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import BaseTool

from agents.deep.subagents import CONFIG_DIR, load_subagents
from core.models import ModelCatalog

DEFAULT_DRAFT_CONFIG = CONFIG_DIR / "agent_draft.yaml"
EMPTY_SPEC = {"system_prompt": "", "model_id": None, "tools": [], "subagents": [], "middleware": []}


class DraftError(RuntimeError):
    """모델이 초안을 만들지 못했다 (호출 실패·JSON 아님)."""


def new_spec(name: str, base: Mapping[str, Any] | None = None) -> dict:
    """빈 초안 위에 base 를 얹고 이름은 새 에이전트 것으로."""
    return {**EMPTY_SPEC, **(base or {}), "name": name}


def spec_ready(spec: Mapping[str, Any], tools: Mapping[str, BaseTool], models: ModelCatalog) -> bool:
    """spec 의 모델·도구·서브에이전트가 지금 서버에 다 있는지 (템플릿 '준비 중' 표시)."""
    presets = load_subagents()
    model_id = spec.get("model_id")
    return ((model_id is None or model_id in models.models)
            and all(name in tools for name in spec.get("tools") or [])
            and all(isinstance(item, str) and item in presets
                    and all(t in tools for t in presets[item].spec.tools) for item in spec.get("subagents") or []))


def draft_from_published(spec: Mapping[str, Any]) -> dict:
    """게시 버전 spec → 초안 모양. 풀어 둔 서브에이전트 설정을 기본 서브에이전트 id 로 되돌린다."""
    presets = load_subagents()
    subagents = [item if isinstance(item, str) else item.get("name") for item in spec.get("subagents") or []]
    return {**spec, "subagents": [name for name in subagents if name in presets]}


def expand_subagents(spec: Mapping[str, Any]) -> dict:
    """초안 → 실행·게시용 spec. 기본 서브에이전트 id 를 설정으로 푼다. 없는 id 면 KeyError."""
    presets = load_subagents()
    return {**spec, "subagents": [asdict(presets[item].spec) if isinstance(item, str) else item
                                  for item in spec.get("subagents") or []]}


def _load_config(path: str | Path | None = None) -> dict:
    path = Path(path or os.environ.get("AGENT_DRAFT_CONFIG") or DEFAULT_DRAFT_CONFIG)
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def draft_model_id() -> str | None:
    return _load_config().get("model_id")


def _catalog_text(tools: Mapping[str, BaseTool], models: ModelCatalog) -> str:
    lines = ["모델:"]
    lines += [f"- {m.id}: {m.label}" for m in models.models.values()]
    lines.append("도구:")
    for name, tool in tools.items():
        meta = tool.metadata or {}
        lines.append(f"- {name} ({meta.get('display_name', name)}, {meta.get('effect', 'write')}): {tool.description.splitlines()[0]}")
    lines.append("서브에이전트:")
    lines += [f"- {key}: {entry.spec.description.strip()}" for key, entry in load_subagents().items()
              if all(t in tools for t in entry.spec.tools)]
    return "\n".join(lines)


def _json_object(text: str) -> dict:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise DraftError("모델 답에 JSON 이 없습니다.")
    try:
        value = json.loads(text[start:end + 1])
    except json.JSONDecodeError as error:
        raise DraftError("모델 답의 JSON 을 읽지 못했습니다.") from error
    if not isinstance(value, dict):
        raise DraftError("모델 답이 JSON 객체가 아닙니다.")
    return value


async def draft_edit(model: BaseChatModel, spec: Mapping[str, Any], instruction: str,
                     tools: Mapping[str, BaseTool], models: ModelCatalog) -> tuple[dict, str]:
    """설명이나 고칠 말로 초안을 고친다. 목록에 없는 도구·서브에이전트·모델은 버린다. 저장은 하지 않는다."""
    config = _load_config()
    current = {key: spec.get(key) for key in ("system_prompt", "model_id", "tools", "subagents")}
    messages = [
        SystemMessage(config["system_prompt"].format(catalog=_catalog_text(tools, models))),
        HumanMessage(f"지금 설정:\n{json.dumps(current, ensure_ascii=False)}\n\n요청:\n{instruction}"),
    ]
    try:
        reply = await model.ainvoke(messages)
    except Exception as error:  # 모델 서버 오류는 종류가 많아 한데 묶는다
        raise DraftError("초안 모델을 부르지 못했습니다.") from error
    answer = _json_object(reply.text)

    presets = load_subagents()
    usable = {key for key, entry in presets.items() if all(t in tools for t in entry.spec.tools)}
    model_id = answer.get("model_id")
    edited = {
        **spec,
        "system_prompt": str(answer.get("system_prompt") or spec.get("system_prompt") or ""),
        "model_id": model_id if model_id in models.models else spec.get("model_id"),
        "tools": list(dict.fromkeys(t for t in answer.get("tools") or [] if t in tools)),
        "subagents": list(dict.fromkeys(s for s in answer.get("subagents") or [] if s in usable)),
    }
    return edited, str(answer.get("summary") or "초안을 고쳤어요.")
