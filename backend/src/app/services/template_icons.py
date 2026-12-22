"""템플릿 카드 아이콘: 템플릿을 저장할 때 모델이 아이콘 묶음(config/template_icons.yaml)에서 하나를 고른다.

고른 키는 템플릿 spec 의 "icon" 에 넣는다 (DB 칸을 늘리지 않으려고 spec 안에 둔다).
spec 을 에이전트 초안으로 복사할 때는 without_icon 으로 뺀다.
모델이 없거나 늦거나 묶음 밖의 답을 하면 None — 저장은 막지 않고, 화면이 도구 분류로 아이콘을 정한다.
"""

import asyncio
import logging
import re
from collections.abc import Mapping, Sequence
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage

from core.config import load_yaml

log = logging.getLogger(__name__)

ICON_KEY = "icon"


def icon_config() -> dict:
    return load_yaml("template_icons.yaml")


def without_icon(spec: Mapping[str, Any]) -> dict:
    """에이전트 초안으로 복사할 spec (아이콘은 템플릿 카드에만 쓴다)."""
    return {key: value for key, value in spec.items() if key != ICON_KEY}


def icon_inputs(name: str, description: str | None, example: str | None, spec: Mapping[str, Any]) -> tuple:
    """아이콘을 다시 골라야 하는지 견주는 값 (이름·설명·예시·도구가 같으면 이전 아이콘을 쓴다)."""
    return name, description or "", example or "", tuple(spec.get("tools") or ())


def _prompt(icons: Mapping[str, str]) -> str:
    lines = "\n".join(f"- {key}: {meaning}" for key, meaning in icons.items())
    return ("너는 업무용 AI 에이전트 템플릿에 어울리는 아이콘을 고른다.\n"
            "아래 목록의 키 중 템플릿이 하는 일을 가장 잘 나타내는 것 하나만 골라, 그 키만 답한다. 다른 말은 쓰지 않는다.\n\n"
            f"아이콘 목록 (키: 뜻):\n{lines}")


def _question(name: str, description: str | None, example: str | None, tool_labels: Sequence[str]) -> str:
    return "\n".join(line for line in (
        f"템플릿 이름: {name}",
        f"설명: {description}" if description else "",
        f"예시 요청: {example}" if example else "",
        f"쓰는 도구: {', '.join(tool_labels)}" if tool_labels else "",
    ) if line)


def parse_icon(answer: str, icons: Mapping[str, str]) -> str | None:
    """모델 답에서 목록에 있는 키를 찾는다 (따옴표·설명이 섞여도 키만). 없으면 None."""
    for token in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", answer.lower()):
        if token in icons:
            return token
    return None


async def pick_icon(model: BaseChatModel, name: str, description: str | None, example: str | None,
                    tool_labels: Sequence[str], config: Mapping[str, Any] | None = None) -> str | None:
    config = config if config is not None else icon_config()
    icons = config.get("icons") or {}
    if not icons:
        return None
    try:
        reply = await asyncio.wait_for(model.ainvoke([
            SystemMessage(_prompt(icons)), HumanMessage(_question(name, description, example, tool_labels)),
        ]), timeout=float(config.get("timeout_seconds") or 20))
    except Exception as error:  # 모델 서버 오류·시간 초과: 아이콘 없이 저장한다
        log.warning("템플릿 아이콘을 고르지 못했습니다 (%s): %s", name, error)
        return None
    icon = parse_icon(reply.text if hasattr(reply, "text") else str(reply.content), icons)
    if icon is None:
        log.warning("템플릿 아이콘 답이 목록에 없습니다 (%s): %r", name, getattr(reply, "content", reply))
    return icon
