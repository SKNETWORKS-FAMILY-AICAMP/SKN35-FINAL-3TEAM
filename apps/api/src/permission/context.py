"""권한 판정 직전에 ToolCall.context 를 채운다 (contracts/permission.py ToolCall.context).

주체(principal)·인자(args) 말고 정책이 볼 속성을 서버가 만든다. LLM 이 고칠 수 없다.
  tool      {effect}                     툴 명세의 효과 (read · write · send). 툴 이름은 ToolCall.tool_name
  envelope  {label, sources, checked}    이번 실행에서 읽은 문서의 최고 등급과 근거, 검증 역할을 거쳤는지
  recipient {external, clearance}        발송 툴만. 받는 사람이 외부인지, 볼 수 있는 최고 등급
  env       {business_hours}             BUSINESS_HOURS=09-18 을 줄 때만 계산. 없으면 늘 true
  agent     {id, role, effects}          워크플로 역할 노드가 넣어 준다 (여기서 만들지 않는다)
호출자(워크플로)는 agent, envelope.checked, approval 만 넣을 수 있다. 서버가 계산하는 값(tool·envelope.label·
envelope.sources·recipient·env)은 호출자 값으로 바뀌지 않는다.
"""

from __future__ import annotations

import os
import re
from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from contracts.harness import ToolSpec
from contracts.permission import Principal, ToolCall

PUBLIC = 1  # 외부 사람이 볼 수 있는 등급 (공개)
CUSTOMER_TOOLS = {"send_maturity_notice"}  # 받는 사람이 늘 고객 (외부)
MAIL_TOOLS = {"send_mail"}
CALLER_KEYS = ("agent", "approval")  # 호출자가 넣는 키 (envelope 는 checked 만 받는다)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_HOURS = re.compile(r"^\s*(\d{1,2})\s*-\s*(\d{1,2})\s*$")

# (받는 주소, 요청자) → 그 직원의 보안등급 (직원이 아니면 None)
Clearance = Callable[[str, Principal], Awaitable[int | None]]


def business_hours(now: datetime | None = None, setting: str | None = None) -> bool:
    """BUSINESS_HOURS (예: 09-18, 평일만) 안이면 True. 설정이 없거나 틀리면 늘 True (막지 않는다)."""
    setting = os.environ.get("BUSINESS_HOURS", "") if setting is None else setting
    match = _HOURS.match(setting or "")
    if not match:
        return True
    start, end = int(match[1]), int(match[2])
    now = now or datetime.now(ZoneInfo(os.environ.get("BUSINESS_TZ", "Asia/Seoul")))
    return now.weekday() < 5 and start <= now.hour < end


def addresses(value: Any) -> list[str]:
    """인자 값(문자열·리스트)에서 메일 주소만 뽑는다."""
    if isinstance(value, str):
        return _EMAIL.findall(value)
    if isinstance(value, (list, tuple)):
        return [a for v in value for a in addresses(v)]
    return []


async def recipient(call: ToolCall, clearance: Clearance | None) -> dict | None:
    """발송 툴의 받는 사람. 고객 안내는 늘 외부. 메일은 직원 주소면 그 직원 등급 중 가장 낮은 값."""
    if call.tool_name in CUSTOMER_TOOLS:
        return {"external": True, "clearance": PUBLIC}
    if call.tool_name not in MAIL_TOOLS:
        return None
    args = call.arguments or {}
    found = addresses([args.get(k) for k in ("to", "cc", "bcc")])
    if not found:  # 받는 사람을 모르면 외부로 본다 (막는 쪽)
        return {"external": True, "clearance": PUBLIC}
    grades: list[int] = []
    for address in found:
        grade = await clearance(address, call.principal) if clearance is not None else None
        if grade is None:  # 직원 목록에 없으면 외부로 본다
            return {"external": True, "clearance": PUBLIC}
        grades.append(int(grade))
    return {"external": False, "clearance": min(grades)}


async def build_context(call: ToolCall, spec: ToolSpec, *, label: int = PUBLIC, sources: Iterable[str] = (),
                        clearance: Clearance | None = None) -> dict[str, Any]:
    given = dict(call.context or {})
    checked = (given.get("envelope") or {}).get("checked") is True
    context: dict[str, Any] = {
        "tool": {"effect": spec.effect},
        "envelope": {"label": label, "sources": sorted(set(sources)), "checked": checked},
        "env": {"business_hours": business_hours()},
    }
    if spec.effect == "send":
        who = await recipient(call, clearance)
        if who is not None:
            context["recipient"] = who
    for key in CALLER_KEYS:
        if isinstance(given.get(key), dict):
            context[key] = given[key]
    return context
