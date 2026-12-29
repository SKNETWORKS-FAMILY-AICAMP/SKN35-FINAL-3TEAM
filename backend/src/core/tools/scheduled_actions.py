"""사용자 알림과 메일을 함께 다루는 영속 예약 작업 도구."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import or_, select, update

from app.services.inbox import DbInboxStore
from app.services.mail_accounts import GmailAccountResolver
from app.settings import settings
from core.config import config_dir
from core.tools.contracts import ApprovalPreview, ToolResult, ToolSpec
from core.tools.today import calculate_business_date, load_holidays
from core.tools.gmail import resolve_gmail_requester_id
from core.tools.mcp_client import McpServer, user_map_from_env
from db.engine import session_scope
from db.models import ChatSession, Notification, ScheduledAction, User, WorkflowRun
from permission.contracts import ToolCall

log = logging.getLogger(__name__)
SessionFactory = Callable[[], AbstractAsyncContextManager]
CANCELLABLE = ("scheduled", "awaiting_run")
RUN_STATUS = {"failed": "실패", "cancelled": "중지됨", "waiting": "승인 대기"}  # 알림에 적을, 끝까지 가지 못한 실행의 상태


class MailArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    to: list[str] = Field(min_length=1, max_length=10, description="받는 사람 이메일 목록")
    cc: list[str] = Field(default_factory=list, max_length=10, description="참조 이메일 목록")
    subject: str = Field(min_length=1, max_length=200, description="메일 제목")
    body: str = Field(min_length=1, max_length=20000, description="일반 텍스트 본문")
    send_at: datetime = Field(strict=False, description="발송 시각 ISO 8601. 예: 2027-01-10T09:00:00+09:00. 시간대 없는 값은 서울 시간으로 처리")


class NotificationArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=200, description="알림함에 표시할 제목")
    message: str = Field(min_length=1, max_length=4000, description="알림 내용 또는 완료 뒤 함께 전달할 메모")
    trigger: Literal["before_deadline", "at_time", "after_minutes", "run_complete"] = Field(
        description="before_deadline은 기한 N영업일 전, at_time은 notify_at 시각에, after_minutes는 지정한 시간 뒤, "
                    "run_complete는 현재 에이전트 실행이 끝났을 때 알림")
    deadline: date | None = Field(default=None, strict=False, description="trigger가 before_deadline일 때 기한 날짜 YYYY-MM-DD")
    business_days_before: int | None = Field(default=None, ge=0, le=60,
                                             description="trigger가 before_deadline일 때 기한 며칠(영업일) 전에 알릴지. 0이면 기한 당일")
    notify_time: str = Field(default="09:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$",
                             description="before_deadline 알림 시각 HH:MM (서울 시간). 기본 09:00")
    notify_at: datetime | None = Field(default=None, strict=False,
                                       description="trigger가 at_time일 때 알림 시각 ISO 8601. 예: 2027-01-10T09:00:00+09:00. 시간대 없는 값은 서울 시간")
    delay_minutes: int | None = Field(default=None, ge=1, le=525600,
                                      description="trigger가 after_minutes일 때 지연 분. 1분부터 1년")


class ActionIdArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    scheduled_action_id: str = Field(min_length=36, max_length=36, description="예약 목록에서 반환된 ID")


def _future_time(value: datetime, now: datetime | None = None) -> datetime:
    zone = settings().timezone
    if value.tzinfo is None:
        value = value.replace(tzinfo=zone)
    value = value.astimezone(timezone.utc)
    now = now or datetime.now(timezone.utc)
    if value < now + timedelta(minutes=1):
        raise ValueError("예약 시각은 현재보다 최소 1분 이후여야 합니다.")
    if value > now + timedelta(days=365):
        raise ValueError("예약 시각은 1년 이내로 지정해 주세요.")
    return value


async def _owned_thread(session, call: ToolCall, user_id: int) -> str | None:
    """현재 에이전트 실행의 thread가 본인 채팅 또는 워크플로인지 확인한다."""
    if not call.run_id:
        return None
    try:
        thread = UUID(call.run_id)
    except ValueError:
        return None
    chat = await session.scalar(select(ChatSession.id).where(ChatSession.id == thread, ChatSession.user_id == user_id))
    if chat is not None:
        return str(chat)
    workflow = await session.scalar(select(WorkflowRun.id).where(WorkflowRun.id == thread, WorkflowRun.user_id == user_id))
    return str(workflow) if workflow is not None else None


class ScheduleNotificationTool:
    def __init__(self, *, sessions: SessionFactory = session_scope, holiday_path: Path | None = None):
        self.holiday_path = holiday_path or config_dir() / "holidays.json"  # 영업일 계산용 공휴일 (today 도구와 같은 파일)
        self.spec = ToolSpec(
            name="schedule_notification", display_name="알림 예약", effect="write", domain="예약", requires_approval=True,
            description="사용자 알림함에 알림을 예약합니다. 실행 전 승인이 필요합니다. '기한 N영업일 전'이면 trigger=before_deadline, deadline, business_days_before 를 넘깁니다 (주말·공휴일은 도구가 뺍니다). 정해진 날짜·시각에 알리려면 trigger=at_time과 notify_at을 씁니다 (분을 직접 계산하지 않습니다). trigger=after_minutes면 delay_minutes 뒤에 알립니다. trigger=run_complete면 현재 에이전트 또는 워크플로 실행이 끝난 뒤 결과와 함께 알립니다. 현재 실행이 5분 안에 끝나지 않으면 결과가 준비될 때 알려줍니다. 내부 예약 ID는 사용자 답변에 표시하지 않습니다.",
            parameters=NotificationArgs.model_json_schema(),
        )
        self.sessions = sessions

    async def _plan(self, call: ToolCall) -> tuple[NotificationArgs, datetime | None]:
        """입력을 확인하고 알릴 시각을 정한다. 승인 전 점검(check)과 실행(run)이 같이 쓴다. 쓸 수 없는 입력이면 ValueError(이유)."""
        try:
            args = NotificationArgs.model_validate(call.arguments)
        except ValidationError as error:
            fields = ", ".join(sorted({str(e["loc"][0]) for e in error.errors() if e["loc"]}))
            raise ValueError(f"알림 예약 입력 형식을 확인해 주세요 ({fields}). "
                             "날짜는 YYYY-MM-DD, 시각은 YYYY-MM-DDTHH:MM:00+09:00 형식입니다.") from error
        if args.trigger == "after_minutes" and args.delay_minutes is None:
            raise ValueError("몇 분 뒤 알릴지 delay_minutes를 지정해 주세요.")
        if args.trigger == "at_time" and args.notify_at is None:
            raise ValueError("언제 알릴지 notify_at을 지정해 주세요.")
        if args.trigger == "before_deadline" and (args.deadline is None or args.business_days_before is None):
            raise ValueError("기한(deadline)과 며칠 전(business_days_before)을 지정해 주세요.")
        if args.trigger != "before_deadline" and (args.deadline is not None or args.business_days_before is not None):
            raise ValueError("deadline·business_days_before는 trigger=before_deadline일 때만 넣습니다.")
        if args.trigger != "after_minutes" and args.delay_minutes is not None:
            raise ValueError("delay_minutes는 trigger=after_minutes일 때만 넣습니다.")
        if args.trigger != "at_time" and args.notify_at is not None:
            raise ValueError("notify_at은 trigger=at_time일 때만 넣습니다.")
        if args.trigger == "before_deadline":
            # 모델이 날짜를 세지 않게 도구가 계산한다: 기한에서 영업일(주말·공휴일 제외)을 거꾸로 센다
            try:
                holidays = await asyncio.to_thread(load_holidays, self.holiday_path)
            except (OSError, UnicodeError, ValueError) as error:
                raise ValueError("공휴일 데이터를 읽을 수 없어 영업일을 계산하지 못했습니다.") from error
            day = date.fromisoformat(calculate_business_date(args.deadline.isoformat(), -args.business_days_before, holidays))
            hour, minute = map(int, args.notify_time.split(":"))
            try:
                return args, _future_time(datetime.combine(day, time(hour, minute)))
            except ValueError as error:
                raise ValueError(f"{day} {args.notify_time} 알림: {error}") from error
        return args, _future_time(args.notify_at) if args.trigger == "at_time" else None  # 시간대 없으면 서울 시간, 1분 뒤~1년 이내

    async def check(self, call: ToolCall) -> str | None:
        try:
            await self._plan(call)
        except ValueError as error:
            return str(error)
        return None

    async def run(self, call: ToolCall) -> ToolResult:
        try:
            args, notify_at = await self._plan(call)
        except ValueError as error:
            return ToolResult(call.call_id, False, str(error))

        async with self.sessions() as session:
            user = await session.scalar(select(User).where(User.login_id == call.principal.user_id, User.is_active))
            if user is None:
                return ToolResult(call.call_id, False, "활성 로그인 사용자를 확인할 수 없습니다.")
            thread_id = await _owned_thread(session, call, user.id)
            if thread_id is None:
                return ToolResult(call.call_id, False, "저장된 대화나 워크플로에서만 알림을 예약할 수 있습니다.")
            if args.trigger == "run_complete":
                status, due_at, db_trigger = "awaiting_run", None, "run_complete"
            elif args.trigger in ("at_time", "before_deadline"):
                status, due_at, db_trigger = "scheduled", notify_at, "time"
            else:
                status, due_at, db_trigger = "scheduled", datetime.now(timezone.utc) + timedelta(minutes=args.delay_minutes), "time"
            row = ScheduledAction(user_id=user.id, kind="notification", trigger=db_trigger, thread_id=thread_id,
                                  due_at=due_at, payload={"title": args.title, "message": args.message,
                                                         "notification_trigger": args.trigger}, status=status)
            session.add(row)
            await session.flush()
            result = {"scheduled_action_id": str(row.id), "kind": row.kind, "trigger": args.trigger,
                      "due_at": row.due_at.isoformat() if row.due_at else None, "status": row.status}
            await session.commit()
        if args.trigger == "run_complete":
            summary = "현재 실행이 끝나면 결과를 알림함으로 보내겠습니다."
        elif args.trigger in ("at_time", "before_deadline"):
            summary = f"{notify_at.astimezone(settings().timezone):%Y-%m-%d %H:%M}에 알림함에 알려드리겠습니다."
        else:
            summary = f"{args.delay_minutes}분 뒤 알림함에 알려드리겠습니다."
        return ToolResult(call.call_id, True, summary, data=result)


class ScheduleMailTool:
    def __init__(self, *, user_map: dict[str, str], account_resolver: GmailAccountResolver | None = None,
                 sessions: SessionFactory = session_scope):
        self.spec = ToolSpec(
            name="schedule_mail", display_name="메일 예약 발송", effect="send", domain="메일", editable=("subject", "body"),
            description="본인 Gmail로 메일을 정해진 시각에 예약 발송합니다. 발송 전에 기존 권한·승인 절차를 거칩니다. 시간대 없는 시각은 서울 시간이며 1분 뒤부터 1년 이내로 지정합니다.",
            parameters=MailArgs.model_json_schema(),
        )
        self.user_map, self.account_resolver, self.sessions = user_map, account_resolver, sessions

    @staticmethod
    def _plan(call: ToolCall) -> tuple[MailArgs, datetime]:
        """입력과 발송 시각 확인. 승인 전 점검(check)과 실행(run)이 같이 쓴다. 쓸 수 없는 입력이면 ValueError(이유)."""
        try:
            args = MailArgs.model_validate(call.arguments)
        except ValidationError as error:
            raise ValueError("예약 메일 입력 형식을 확인해 주세요.") from error
        return args, _future_time(args.send_at)

    async def check(self, call: ToolCall) -> str | None:
        try:
            self._plan(call)
        except ValueError as error:
            return str(error)
        return None

    async def run(self, call: ToolCall) -> ToolResult:
        try:
            args, send_at = self._plan(call)
            mailbox_user_id = await resolve_gmail_requester_id(call.principal, self.user_map, self.account_resolver)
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
            row = ScheduledAction(
                user_id=user.id, kind="mail", trigger="time", thread_id=call.run_id, due_at=send_at,
                payload={"mailbox_user_id": mailbox_user_id, "to": args.to, "cc": args.cc,
                         "subject": args.subject, "body": args.body}, status="scheduled",
            )
            session.add(row)
            await session.flush()
            result = {"scheduled_action_id": str(row.id), "kind": row.kind, "due_at": send_at.isoformat(),
                      "status": row.status, "subject": row.payload["subject"]}
            await session.commit()
        return ToolResult(call.call_id, True,
                          f"{send_at.astimezone(settings().timezone):%Y-%m-%d %H:%M}에 메일을 예약했습니다.",
                          data=result)


class ListScheduledActionsTool:
    def __init__(self, *, sessions: SessionFactory = session_scope):
        self.spec = ToolSpec(
            name="list_scheduled_actions", display_name="예약한 알림·메일 확인", effect="read", domain="예약",
            description="본인의 최근 예약 알림·메일 작업 30건을 조회합니다. 상태를 확인하거나 취소할 예약의 ID를 찾을 때 사용합니다. ID는 답에 적지 않습니다.",
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
        )
        self.sessions = sessions

    async def run(self, call: ToolCall) -> ToolResult:
        async with self.sessions() as session:
            user_id = await session.scalar(select(User.id).where(User.login_id == call.principal.user_id))
            if user_id is None:
                return ToolResult(call.call_id, False, "로그인 사용자를 확인할 수 없습니다.")
            rows = list((await session.scalars(select(ScheduledAction).where(ScheduledAction.user_id == user_id)
                                               .order_by(ScheduledAction.created_at.desc()).limit(30))).all())
        items = [{"scheduled_action_id": str(row.id), "kind": row.kind,
                  "trigger": row.payload.get("notification_trigger", row.trigger),
                  "due_at": row.due_at.astimezone(settings().timezone).isoformat(timespec="minutes") if row.due_at else None,
                  "status": row.status, "title": row.payload.get("title") or row.payload.get("subject")} for row in rows]
        return ToolResult(call.call_id, True, json.dumps(items, ensure_ascii=False), data=items)


class CancelScheduledActionTool:
    def __init__(self, *, sessions: SessionFactory = session_scope):
        self.spec = ToolSpec(
            name="cancel_scheduled_action", display_name="예약한 알림·메일 취소", effect="write", domain="예약", destructive=True,
            description="목록에서 확인한 예약 알림 또는 메일을 취소합니다. 아직 발송 대기 중인 본인 예약만 취소할 수 있습니다.",
            parameters=ActionIdArgs.model_json_schema(),
        )
        self.sessions = sessions

    @staticmethod
    def _mine(call: ToolCall, action_id: UUID):
        """본인 예약이고 아직 나가지 않았다."""
        return (ScheduledAction.id == action_id, ScheduledAction.status.in_(CANCELLABLE),
                ScheduledAction.user_id == select(User.id).where(User.login_id == call.principal.user_id).scalar_subquery())

    async def approval_preview(self, call: ToolCall) -> ApprovalPreview:
        action_id = UUID(ActionIdArgs.model_validate(call.arguments).scheduled_action_id)
        async with self.sessions() as session:
            row = await session.scalar(select(ScheduledAction).where(*self._mine(call, action_id)))
        if row is None:
            return {"title": "취소할 예약", "items": {}, "note": "취소할 예약을 찾지 못했어요. 이미 나갔거나 취소한 예약일 수 있어요."}
        due = f"{row.due_at.astimezone(settings().timezone):%Y-%m-%d %H:%M}" if row.due_at else "실행이 끝난 뒤"
        shown = {key: row.payload[key] for key in ("to", "cc", "title", "subject", "message", "body") if row.payload.get(key)}
        return {"title": "취소할 예약", "items": {"kind": "메일" if row.kind == "mail" else "알림", "due_at": due, **shown}}

    async def run(self, call: ToolCall) -> ToolResult:
        try:
            args = ActionIdArgs.model_validate(call.arguments)
            action_id = UUID(args.scheduled_action_id)
        except (ValidationError, ValueError):
            return ToolResult(call.call_id, False, "예약 작업 ID 형식을 확인해 주세요.")
        async with self.sessions() as session:
            result = await session.execute(update(ScheduledAction).where(
                *self._mine(call, action_id),
            ).values(status="cancelled", updated_at=datetime.now(timezone.utc)).returning(ScheduledAction.id))
            cancelled = result.scalar_one_or_none()
            await session.commit()
        if cancelled is None:
            return ToolResult(call.call_id, False, "취소할 예약이 없거나 처리 중입니다.")
        return ToolResult(call.call_id, True, "예약 작업을 취소했습니다.",
                          data={"scheduled_action_id": str(cancelled), "status": "cancelled"})


def build_scheduled_action_tools(*, account_resolver: GmailAccountResolver | None = None):
    tools = [ScheduleNotificationTool(), ListScheduledActionsTool(), CancelScheduledActionTool()]
    if McpServer.from_env("GMAIL_MCP") is not None:
        tools.append(ScheduleMailTool(user_map=user_map_from_env("GMAIL_MCP_USER_MAP"),
                                      account_resolver=account_resolver))
    return tools


async def complete_scheduled_notifications(thread_id: str, result_text: str, run_status: str, *,
                                           sessions: SessionFactory = session_scope) -> None:
    """Persist the result for due reminders and release completion-triggered alerts."""
    now = datetime.now(timezone.utc)
    async with sessions() as session:
        rows = list((await session.scalars(select(ScheduledAction).where(
            ScheduledAction.kind == "notification", ScheduledAction.thread_id == thread_id,
            ScheduledAction.status.in_(("scheduled", "awaiting_run")),
        ).with_for_update())).all())
        for row in rows:
            row.payload = {**row.payload, "run_result": result_text[:12000], "run_status": run_status}
            if row.status == "awaiting_run":
                row.status, row.due_at = "scheduled", now
            row.updated_at = now
        if rows:
            await session.commit()


def _unsent_mail_notice(row: ScheduledAction) -> Notification:
    """예약한 메일이 나가지 않았거나(failed) 나갔는지 모를 때(unknown) 예약한 직원에게 넣는 알림. 그 시각에 화면을 보고 있지 않다."""
    title = "예약한 메일을 보내지 못했어요" if row.status == "failed" else "예약한 메일이 나갔는지 확인할 수 없어요"
    lines = [f"제목: {row.payload['subject']}", f"받는 사람: {', '.join([*row.payload['to'], *row.payload['cc']])}",
             f"예약 시각: {row.due_at.astimezone(settings().timezone):%Y-%m-%d %H:%M}", f"이유: {row.result['detail']}"]
    return Notification(user_id=row.user_id, kind="agent_reminder", title=f"{title} · {row.payload['subject']}"[:200],
                        body="\n".join(lines), payload={"scheduled_action_id": str(row.id)})


async def dispatch_scheduled_action_once(server: McpServer | None, *, enabled_mail: Callable[[], bool] = lambda: True,
                                         sessions: SessionFactory = session_scope,
                                         inbox: DbInboxStore | None = None,
                                         now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    inbox = inbox or DbInboxStore(sessions)
    async with sessions() as session:
        conditions = [ScheduledAction.kind == "notification"]
        if server is not None and enabled_mail():
            conditions.append(ScheduledAction.kind == "mail")
        row = await session.scalar(select(ScheduledAction).where(
            ScheduledAction.status == "scheduled", ScheduledAction.due_at <= now, or_(*conditions),
        ).order_by(ScheduledAction.due_at, ScheduledAction.id).limit(1).with_for_update(skip_locked=True))
        if row is None:
            return False
        if row.kind == "notification" and row.thread_id and "run_result" not in row.payload:
            row.status, row.due_at = "awaiting_run", None
            row.updated_at = now
            await session.commit()
            return True
        user = await session.get(User, row.user_id)
        if user is None or not user.is_active:
            row.status, row.result, row.updated_at = "cancelled", {"detail": "사용자 계정이 비활성화되었습니다."}, now
            await session.commit()
            return True
        if row.kind == "mail" and (server is None or not enabled_mail()):
            return False
        row.status, row.updated_at = "sending", now
        user_login_id = user.login_id
        action_id, thread_id = row.id, row.thread_id
        kind, payload = row.kind, dict(row.payload)
        await session.commit()

    if kind == "notification":
        title = payload["title"]
        body = payload["message"]
        if payload.get("run_result"):
            body += f"\n\n작업 결과\n{payload['run_result']}"
        if payload.get("run_status") not in (None, "completed"):
            body += f"\n\n실행 상태: {RUN_STATUS.get(payload['run_status'], payload['run_status'])}"
        try:
            await inbox.add(user_login_id, "agent_reminder", title, body, False,
                            {"scheduled_action_id": str(action_id), "thread_id": thread_id,
                             "run_status": payload.get("run_status")}, session_id=thread_id)
        except Exception as error:
            log.warning("Scheduled inbox notification outcome is unknown (%s)", type(error).__name__)
            status, result = "unknown", {"detail": "알림 저장 결과를 확인할 수 없습니다."}
        else:
            status, result = "sent", {"detail": "알림함에 전달했습니다."}
    else:
        assert server is not None
        arguments = {"requester_id": payload["mailbox_user_id"], "to": payload["to"], "cc": payload["cc"],
                     "subject": payload["subject"], "body": payload["body"]}
        try:
            reply = await server.call("send_mail", arguments)
        except Exception as error:
            log.warning("Scheduled Gmail send outcome is unknown (%s)", type(error).__name__)
            status, result = "unknown", {"detail": "메일 서버 응답을 받지 못해 발송 여부를 확인할 수 없습니다. 보낸편지함을 확인해 주세요."}
        else:
            status = "sent" if reply.ok else "failed"
            result = {"detail": (reply.text or ("발송 완료" if reply.ok else "메일 서버가 발송을 거부했습니다."))[:2000]}

    async with sessions() as session:
        current = await session.get(ScheduledAction, action_id, with_for_update=True)
        if current is not None and current.status == "sending":
            current.status, current.result, current.updated_at = status, result, datetime.now(timezone.utc)
            if status == "sent":
                current.sent_at = datetime.now(timezone.utc)
            elif kind == "mail":
                session.add(_unsent_mail_notice(current))
            await session.commit()
    return True


async def close_interrupted_actions(sessions: SessionFactory = session_scope) -> None:
    """보내는 중에 서버가 꺼져 결과를 모르는 작업을 닫는다. 나갔을 수도 있어 다시 보내지 않는다."""
    now = datetime.now(timezone.utc)
    async with sessions() as session:
        rows = (await session.scalars(select(ScheduledAction).where(
            ScheduledAction.status == "sending", ScheduledAction.updated_at < now - timedelta(minutes=10),
        ).with_for_update(skip_locked=True))).all()
        for row in rows:
            row.status, row.updated_at = "unknown", now
            row.result = {"detail": "서버 재시작 전 처리 시도가 끝나지 않아 결과를 확인할 수 없습니다."
                                    + (" 보낸편지함을 확인해 주세요." if row.kind == "mail" else "")}
        session.add_all([_unsent_mail_notice(row) for row in rows if row.kind == "mail"])
        await session.commit()


async def scheduled_action_worker(server: McpServer | None, *, interval: float = 15, sessions: SessionFactory = session_scope,
                                  enabled_mail: Callable[[], bool] = lambda: True) -> None:
    """Run due internal alerts and connected Gmail sends. Never automatically retry uncertain sends."""
    while True:
        try:
            await close_interrupted_actions(sessions)
            count = 0
            while count < 30 and await dispatch_scheduled_action_once(
                server, enabled_mail=enabled_mail, sessions=sessions):
                count += 1
        except Exception:
            log.exception("Scheduled action worker iteration failed")
        await asyncio.sleep(interval)
