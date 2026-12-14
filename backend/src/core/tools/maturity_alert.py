"""만기 대출 알림을 내 알림함으로 보낸다 (UC-03).

모델이 넘기는 것은 기간과 안내 문장뿐이다. 대출 목록은 여기서 다시 조회해 만든다 (모델이 바꾼 목록을 보내지 않도록).
안내 문장에 목록에 없는 숫자가 있으면 문장을 빼고 목록만 보낸다 (UC-03 5a).
받는 사람은 항상 로그인한 본인이다.
"""

from __future__ import annotations

import asyncio
import json

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import SQLAlchemyError

from core.tools.contracts import ToolResult, ToolSpec
from permission.contracts import ToolCall
from core.tools.loans import LoanStore
from core.tools.number_check import unknown_numbers


class AlertInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    days: int = Field(default=30, ge=1, le=90, description="loans_maturing 을 부를 때 쓴 기간(일)")
    summary: str = Field(default="", max_length=300,
                         description="오늘 먼저 할 일 안내 1~2문장 (선택). 비워도 목록은 보내진다. 목록에 있는 숫자만 쓴다")


SEND_MATURITY_ALERT_SPEC = ToolSpec(
    name="send_maturity_alert",
    display_name="만기도래 알림 등록",
    effect="write",
    domain="여신",
    description=(
        "내 담당 만기 대출 목록을 내 알림함으로 보냅니다. 받는 사람은 항상 본인입니다. "
        "대출 목록은 이 도구가 직접 다시 조회해 붙이므로 목록을 넘기지 말고, 기간(days)과 안내 문장(summary, 선택)만 넘기세요. "
        "안내 문장이 없어도 목록은 보내집니다. "
        "안내 문장에 목록에 없는 숫자가 있으면 문장은 빠지고 목록만 보내집니다. 고객에게 보내는 메일이 아닙니다."
    ),
    parameters=AlertInput.model_json_schema(),
)


class SendMaturityAlertTool:
    spec = SEND_MATURITY_ALERT_SPEC

    def __init__(self, loans: LoanStore, inbox) -> None:
        self.loans, self.inbox = loans, inbox

    async def _send(self, call: ToolCall, arguments: AlertInput) -> dict:
        listing = await asyncio.to_thread(self.loans.maturing, call.principal, arguments.days)
        if not listing["has_customers"]:
            return {"sent": False, "message": listing["message"]}
        title = f"{listing['as_of']} 기준 {arguments.days}일 이내 만기 대출 {listing['total']}건"
        key = f"{listing['as_of']}:{arguments.days}"
        existing = await self.inbox.find(call.principal.user_id, "maturity_alert", key)
        if existing is not None:
            # 같은 기준일·같은 기간의 알림은 한 번만. 새로 만들지 않고 있던 알림을 알려 준다
            return {"sent": False, "already_sent": True, "alert_id": existing["alert_id"], "alert_title": existing["title"],
                    "total": listing["total"], "counts": listing["counts"],
                    "message": "같은 기준일·기간의 알림이 이미 알림함에 있어 새로 보내지 않았습니다. 알림함에서 열어 보세요."}
        bad = unknown_numbers(arguments.summary, json.dumps(listing, ensure_ascii=False))
        summary = "" if bad else arguments.summary
        alert = await self.inbox.add(call.principal.user_id, "maturity_alert", title, summary, bool(bad),
                                     {**listing, "key": key}, has_customer_info=True, session_id=call.session_id)
        return {
            "sent": True, "alert_id": alert["alert_id"], "alert_title": title, "total": listing["total"],
            "counts": listing["counts"], "summary_dropped": bool(bad),
            "message": ("안내 문장에 목록에 없는 숫자(" + ", ".join(sorted(bad)) + ")가 있어 문장을 빼고 목록만 보냈습니다.")
            if bad else "알림함으로 보냈습니다.",
        }

    async def run(self, call: ToolCall) -> ToolResult:
        try:
            arguments = AlertInput.model_validate(call.arguments)
        except ValidationError:
            return ToolResult(call.call_id, False, "days 는 1~90 정수, summary 는 300자 이내로 입력해 주세요.")
        try:
            payload = await self._send(call, arguments)
        except (OSError, ValueError, KeyError, SQLAlchemyError):
            return ToolResult(call.call_id, False, "알림을 보내지 못했습니다. 여신 데이터와 알림함 저장소를 확인해 주세요.")
        return ToolResult(call.call_id, True, json.dumps(payload, ensure_ascii=False), data=payload)
