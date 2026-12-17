"""DB에 저장하는 메일 예약 도구와 단일 시도 발송 작업자."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select, update

from app.services.mail_accounts import GmailAccountResolver
from app.settings import settings
from core.tools.contracts import ToolResult, ToolSpec
from core.tools.gmail import resolve_gmail_requester_id
from core.tools.mcp_client import McpServer, user_map_from_env
from db.engine import session_scope
from db.models import ScheduledMail, User
from permission.contracts import ToolCall

log = logging.getLogger(__name__)


class MailArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    to: list[str] = Field(min_length=1, max_length=10, description="받는 사람 이메일 목록")
    cc: list[str] = Field(default_factory=list, max_length=10, description="참조 이메일 목록")
    subject: str = Field(min_length=1, max_length=200, description="메일 제목")
    body: str = Field(min_length=1, max_length=20000, description="일반 텍스트 본문")


class ScheduleMailArgs(MailArgs):
    send_at: datetime = Field(strict=False, description="발송 시각 ISO 8601. 예: 2027-01-10T09:00:00+09:00. 시간대 없는 값은 서울 시간으로 처리")


class CancelArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    scheduled_mail_id: str = Field(min_length=36, max_length=36, description="예약 메일 조회 도구가 반환한 ID")


def _scheduled_time(value: datetime, now: datetime | None = None) -> datetime:
    zone = settings().timezone
    if value.tzinfo is None:
        value = value.replace(tzinfo=zone)
    value = value.astimezone(timezone.utc)
    now = now or datetime.now(timezone.utc)
    if value < now + timedelta(minutes=1):
        raise ValueError("발송 시각은 현재보다 최소 1분 이후여야 합니다.")
    if value > now + timedelta(days=365):
        raise ValueError("발송 시각은 1년 이내로 지정해 주세요.")
    return value


class ScheduleMailTool:
    def __init__(self, *, user_map: dict[str, str], account_resolver: GmailAccountResolver | None = None,
                 sessions=session_scope):
        self.spec = ToolSpec(
            name="schedule_mail", display_name="메일 예약 발송", effect="send", domain="메일",
            description="본인 Gmail로 메일을 지정한 시각에 예약 발송합니다. 예약 요청은 발송 승인 절차를 거칩니다. 시간대 없는 시각은 서울 시간으로 해석하며, 최소 1분 뒤부터 1년 이내로 지정합니다. 발송 후 취소는 불가능합니다.",
            parameters=ScheduleMailArgs.model_json_schema(),
        )
        self.user_map, self.account_resolver, self.sessions = user_map, account_resolver, sessions

    async def run(self, call: ToolCall) -> ToolResult:
        try:
            args = ScheduleMailArgs.model_validate(call.arguments)
            send_at = _scheduled_time(args.send_at)
            mailbox_user_id = await resolve_gmail_requester_id(call.principal, self.user_map, self.account_resolver)
        except ValidationError:
            return ToolResult(call.call_id, False, "예약 발송 입력 형식을 확인해 주세요.")
        except ValueError as error:
            return ToolResult(call.call_id, False, str(error))
        except Exception as error:
            log.warning("Gmail account lookup failed for scheduled mail (%s)", type(error).__name__)
            return ToolResult(call.call_id, False, "로그인 사용자의 Gmail 연결 정보를 확인할 수 없습니다.")
        if mailbox_user_id is None:
            return ToolResult(call.call_id, False, "본인 Gmail 계정이 연결되지 않았습니다. 계정을 연결한 뒤 다시 요청해 주세요.")

        async with self.sessions() as session:
            user = await session.scalar(select(User).where(User.login_id == call.principal.user_id, User.is_active))
            if user is None:
                return ToolResult(call.call_id, False, "활성 로그인 사용자를 확인할 수 없습니다.")
            row = ScheduledMail(user_id=user.id, mailbox_user_id=mailbox_user_id, to_addrs=args.to, cc_addrs=args.cc,
                                subject=args.subject, body=args.body, send_at=send_at, status="scheduled")
            session.add(row)
            await session.flush()
            result = {"scheduled_mail_id": str(row.id), "send_at": send_at.isoformat(), "status": row.status,
                      "subject": row.subject}
            await session.commit()
        return ToolResult(call.call_id, True, f"{send_at.astimezone(settings().timezone):%Y-%m-%d %H:%M}에 메일을 예약했습니다. 예약 ID: {result['scheduled_mail_id']}", data=result)


class ListScheduledMailTool:
    def __init__(self, *, sessions=session_scope):
        self.spec = ToolSpec(
            name="list_scheduled_mail", display_name="예약 메일 확인", effect="read", domain="메일",
            description="로그인한 본인의 최근 예약 메일 20건과 예약 ID, 발송 시각, 상태를 확인합니다.",
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
        )
        self.sessions = sessions

    async def run(self, call: ToolCall) -> ToolResult:
        async with self.sessions() as session:
            user_id = await session.scalar(select(User.id).where(User.login_id == call.principal.user_id))
            if user_id is None:
                return ToolResult(call.call_id, False, "로그인 사용자를 확인할 수 없습니다.")
            rows = list((await session.scalars(select(ScheduledMail).where(ScheduledMail.user_id == user_id)
                                               .order_by(ScheduledMail.created_at.desc()).limit(20))).all())
        items = [{"scheduled_mail_id": str(row.id), "subject": row.subject, "send_at": row.send_at.isoformat(),
                  "status": row.status} for row in rows]
        return ToolResult(call.call_id, True, json.dumps(items, ensure_ascii=False), data=items)


class CancelScheduledMailTool:
    def __init__(self, *, sessions=session_scope):
        self.spec = ToolSpec(
            name="cancel_scheduled_mail", display_name="예약 메일 취소", effect="write", domain="메일",
            description="예약 상태인 본인 메일을 발송 시각 전에 취소합니다. 조회 도구에서 확인한 예약 ID를 사용합니다.",
            parameters=CancelArgs.model_json_schema(),
        )
        self.sessions = sessions

    async def run(self, call: ToolCall) -> ToolResult:
        try:
            args = CancelArgs.model_validate(call.arguments)
            mail_id = UUID(args.scheduled_mail_id)
        except (ValidationError, ValueError):
            return ToolResult(call.call_id, False, "예약 메일 ID 형식을 확인해 주세요.")
        async with self.sessions() as session:
            result = await session.execute(
                update(ScheduledMail).where(
                    ScheduledMail.id == mail_id,
                    ScheduledMail.user_id == select(User.id).where(User.login_id == call.principal.user_id).scalar_subquery(),
                    ScheduledMail.status == "scheduled",
                ).values(status="cancelled", updated_at=datetime.now(timezone.utc)).returning(ScheduledMail.id)
            )
            cancelled = result.scalar_one_or_none()
            await session.commit()
        if cancelled is None:
            return ToolResult(call.call_id, False, "취소할 예약 메일이 없거나 이미 발송 처리가 시작됐습니다.")
        return ToolResult(call.call_id, True, "예약 메일을 취소했습니다.", data={"scheduled_mail_id": str(cancelled), "status": "cancelled"})


def build_scheduled_mail_tools(*, account_resolver: GmailAccountResolver | None = None):
    if McpServer.from_env("GMAIL_MCP") is None:
        return []
    user_map = user_map_from_env("GMAIL_MCP_USER_MAP")
    return [ScheduleMailTool(user_map=user_map, account_resolver=account_resolver),
            ListScheduledMailTool(), CancelScheduledMailTool()]


async def dispatch_due_once(server: McpServer, *, sessions=session_scope, now: datetime | None = None) -> bool:
    """Claim one due row, commit before sending, and never automatically retry a send attempt."""
    now = now or datetime.now(timezone.utc)
    async with sessions() as session:
        row = await session.scalar(select(ScheduledMail).where(
            ScheduledMail.status == "scheduled", ScheduledMail.send_at <= now,
        ).order_by(ScheduledMail.send_at, ScheduledMail.id).limit(1).with_for_update(skip_locked=True))
        if row is None:
            return False
        user = await session.get(User, row.user_id)
        if user is None or not user.is_active:
            row.status, row.result = "cancelled", {"detail": "사용자 계정이 비활성화되었습니다."}
            row.updated_at = now
            await session.commit()
            return True
        row.status, row.updated_at = "sending", now
        await session.commit()

    arguments = {"requester_id": row.mailbox_user_id, "to": row.to_addrs, "cc": row.cc_addrs,
                 "subject": row.subject, "body": row.body}
    try:
        reply = await server.call("send_mail", arguments)
    except Exception as error:
        log.warning("Scheduled Gmail send outcome is unknown (%s)", type(error).__name__)
        status, result = "unknown", {"detail": "메일 서버 응답을 받지 못해 발송 여부를 확인할 수 없습니다. 보낸편지함을 확인해 주세요."}
    else:
        status = "sent" if reply.ok else "failed"
        result = {"detail": (reply.text or ("발송 완료" if reply.ok else "메일 서버가 발송을 거부했습니다."))[:2000]}
    async with sessions() as session:
        current = await session.get(ScheduledMail, row.id, with_for_update=True)
        if current is not None and current.status == "sending":
            current.status, current.result, current.updated_at = status, result, datetime.now(timezone.utc)
            if status == "sent":
                current.sent_at = datetime.now(timezone.utc)
            await session.commit()
    return True


async def scheduled_mail_worker(server: McpServer, interval: float = 15, *, sessions=session_scope,
                                enabled: Callable[[], bool] = lambda: True) -> None:
    """Send due reservations. A stale in-flight send becomes unknown, never resent."""
    while True:
        try:
            async with sessions() as session:
                await session.execute(update(ScheduledMail).where(
                    ScheduledMail.status == "sending",
                    ScheduledMail.updated_at < datetime.now(timezone.utc) - timedelta(minutes=10),
                ).values(status="unknown", updated_at=datetime.now(timezone.utc),
                         result={"detail": "서버 재시작 전 발송 시도가 종료되지 않아 발송 여부를 확인할 수 없습니다. 보낸편지함을 확인해 주세요."}))
                await session.commit()
            sent_count = 0
            while enabled() and sent_count < 20 and await dispatch_due_once(server, sessions=sessions):
                sent_count += 1
        except Exception:
            log.exception("Scheduled mail worker iteration failed")
        await asyncio.sleep(interval)
