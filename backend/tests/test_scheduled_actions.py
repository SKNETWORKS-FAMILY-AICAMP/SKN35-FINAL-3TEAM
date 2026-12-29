from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select

from core.tools.mcp_client import McpReply
from core.tools.scheduled_actions import (CancelScheduledActionTool, ListScheduledActionsTool, MailArgs, NotificationArgs, ScheduleNotificationTool, _future_time,
                                           build_scheduled_action_tools, close_interrupted_actions, complete_scheduled_notifications,
                                           dispatch_scheduled_action_once)
from db.models import Notification, ScheduledAction, User
from db.seed_org import seed_org
from permission.contracts import Principal, ToolCall
from tests.conftest import needs_db


def test_schedule_mail_accepts_iso_time_and_uses_seoul_for_naive_values():
    now = datetime(2026, 12, 17, tzinfo=timezone.utc)
    args = MailArgs.model_validate({"to": ["a@example.com"], "subject": "보고서", "body": "본문",
                                    "send_at": "2026-12-18T09:00:00"})
    assert _future_time(args.send_at, now) == datetime(2026, 12, 18, 0, tzinfo=timezone.utc)


def test_schedule_notification_accepts_delay_and_completion_triggers():
    after = NotificationArgs.model_validate({"title": "결과 확인", "message": "요청한 결과예요",
                                              "trigger": "after_minutes", "delay_minutes": 5})
    done = NotificationArgs.model_validate({"title": "완료", "message": "요약도 포함해 주세요",
                                             "trigger": "run_complete"})
    assert after.delay_minutes == 5 and done.trigger == "run_complete"


def test_common_schedule_tools_exist_without_gmail_and_mail_tool_appears_with_gmail(monkeypatch):
    monkeypatch.delenv("GMAIL_MCP_URL", raising=False)
    names = {tool.spec.name for tool in build_scheduled_action_tools()}
    assert names == {"schedule_notification", "list_scheduled_actions", "cancel_scheduled_action"}
    monkeypatch.setenv("GMAIL_MCP_URL", "http://127.0.0.1:1/mcp")
    monkeypatch.setenv("GMAIL_MCP_USER_MAP", "{}")
    names = {tool.spec.name for tool in build_scheduled_action_tools()}
    assert names == {"schedule_notification", "list_scheduled_actions", "cancel_scheduled_action", "schedule_mail"}


class _ScheduleSession:
    def __init__(self):
        self.user = SimpleNamespace(id=73)
        self.calls = 0
        self.added = None
        self.committed = False

    async def scalar(self, _query):
        self.calls += 1
        if self.calls == 1:
            return self.user
        return uuid4()

    def add(self, row):
        self.added = row

    async def flush(self):
        self.added.id = uuid4()

    async def commit(self):
        self.committed = True


@pytest.mark.asyncio
async def test_notification_tool_persists_delayed_user_alert():
    session = _ScheduleSession()

    @asynccontextmanager
    async def sessions():
        yield session

    tool = ScheduleNotificationTool(sessions=sessions)
    call = ToolCall("c1", tool.spec.name, {"title": "결과 확인", "message": "완료되면 알려줘",
                                            "trigger": "after_minutes", "delay_minutes": 5},
                    Principal("employee"), "session", run_id=str(uuid4()))
    result = await tool.run(call)
    assert result.ok and session.committed
    assert session.added.kind == "notification"
    assert session.added.trigger == "time"
    assert session.added.status == "scheduled"
    assert session.added.due_at > datetime.now(timezone.utc)
    assert "예약 ID" not in result.content
    assert result.data["scheduled_action_id"]



@pytest.mark.asyncio
async def test_notification_tool_schedules_at_given_time():
    """모델이 분을 계산하지 않고 알림 시각을 바로 넘긴다. 시간대 없는 값은 서울 시간."""
    session = _ScheduleSession()

    @asynccontextmanager
    async def sessions():
        yield session

    tool = ScheduleNotificationTool(sessions=sessions)
    when = (datetime.now(timezone.utc) + timedelta(days=3)).astimezone(timezone(timedelta(hours=9)))
    call = ToolCall("c3", tool.spec.name, {"title": "서류 기한", "message": "제출 2영업일 전",
                                            "trigger": "at_time", "notify_at": when.strftime("%Y-%m-%dT09:00:00")},
                    Principal("employee"), "session", run_id=str(uuid4()))
    result = await tool.run(call)
    assert result.ok and session.committed
    assert session.added.trigger == "time" and session.added.payload["notification_trigger"] == "at_time"
    assert session.added.due_at == when.replace(hour=9, minute=0, second=0, microsecond=0).astimezone(timezone.utc)



@pytest.mark.asyncio
async def test_notification_tool_counts_business_days_before_deadline(tmp_path):
    """기한(수요일) 2영업일 전: 바로 앞 월요일이 휴일이면 빼고 그 전 금요일 09:00 (서울)."""
    today = datetime.now(timezone.utc).date()
    deadline = today + timedelta(days=(2 - today.weekday()) % 7 + 14)   # 2주 이상 뒤 수요일
    monday, friday = deadline - timedelta(days=2), deadline - timedelta(days=5)
    holidays = tmp_path / "holidays.json"
    holidays.write_text(f'{{"dates": ["{monday}"]}}', encoding="utf-8")
    session = _ScheduleSession()

    @asynccontextmanager
    async def sessions():
        yield session

    tool = ScheduleNotificationTool(sessions=sessions, holiday_path=holidays)
    call = ToolCall("c5", tool.spec.name, {"title": "약정서 기한", "message": "2영업일 전", "trigger": "before_deadline",
                                            "deadline": deadline.isoformat(), "business_days_before": 2},
                    Principal("employee"), "session", run_id=str(uuid4()))
    result = await tool.run(call)
    assert result.ok, result.content
    assert session.added.due_at == datetime(friday.year, friday.month, friday.day, 0, tzinfo=timezone.utc)


@pytest.mark.asyncio
@pytest.mark.parametrize("arguments", [
    {"trigger": "at_time"},                                              # 시각 없음
    {"trigger": "at_time", "notify_at": "2000-01-01T09:00:00"},          # 지난 시각
    {"trigger": "after_minutes", "delay_minutes": 5, "notify_at": "2099-01-01T09:00:00"},  # 섞어 씀
    {"trigger": "at_time", "notify_at": "2099-01-01T09:00:00", "delay_minutes": 5},
    {"trigger": "before_deadline", "deadline": "2027-01-11"},                       # 며칠 전 없음
    {"trigger": "at_time", "notify_at": "2099-01-01T09:00:00", "deadline": "2027-01-11"},
])
async def test_notification_tool_rejects_bad_time_arguments(arguments):
    session = _ScheduleSession()

    @asynccontextmanager
    async def sessions():
        yield session

    tool = ScheduleNotificationTool(sessions=sessions)
    call = ToolCall("c4", tool.spec.name, {"title": "t", "message": "m", **arguments},
                    Principal("employee"), "session", run_id=str(uuid4()))
    result = await tool.run(call)
    assert not result.ok and session.added is None

@pytest.mark.asyncio
async def test_notification_tool_waits_for_current_run_completion():
    session = _ScheduleSession()

    @asynccontextmanager
    async def sessions():
        yield session

    tool = ScheduleNotificationTool(sessions=sessions)
    call = ToolCall("c2", tool.spec.name, {"title": "결과 도착", "message": "결과를 보내줘",
                                            "trigger": "run_complete"},
                    Principal("employee"), "session", run_id=str(uuid4()))
    result = await tool.run(call)
    assert result.ok and session.committed
    assert session.added.trigger == "run_complete"
    assert session.added.status == "awaiting_run"
    assert session.added.due_at is None


@pytest.mark.asyncio
async def test_completion_trigger_waits_for_run_then_becomes_due():
    row = SimpleNamespace(kind="notification", thread_id="thread-1", status="awaiting_run", due_at=None,
                          payload={"title": "완료", "message": "결과 알려줘"}, updated_at=None)

    class Session:
        async def scalars(self, _query):
            return SimpleNamespace(all=lambda: [row])

        async def commit(self):
            pass

    @asynccontextmanager
    async def sessions():
        yield Session()

    await complete_scheduled_notifications("thread-1", "최종 답변", "completed", sessions=sessions)
    assert row.status == "scheduled"
    assert row.due_at is not None
    assert row.payload["run_result"] == "최종 답변"
    assert row.payload["run_status"] == "completed"


@pytest.mark.asyncio
async def test_due_alert_waits_for_result_and_then_enters_inbox_once():
    row = SimpleNamespace(id=uuid4(), user_id=73, thread_id="thread-1", kind="notification", trigger="after_minutes",
                          status="scheduled", due_at=datetime.now(timezone.utc),
                          payload={"title": "결과", "message": "결과를 알려줘"}, updated_at=None,
                          result=None, sent_at=None)
    user = SimpleNamespace(is_active=True, login_id="employee")
    inbox_calls = []
    select_calls = 0

    class Session:
        async def scalar(self, _query):
            nonlocal select_calls
            select_calls += 1
            return row if select_calls == 1 and row.status == "scheduled" else None

        async def get(self, model, _id, **_kwargs):
            return user if model.__name__ == "User" else row

        async def commit(self):
            pass

    @asynccontextmanager
    async def sessions():
        yield Session()

    class Inbox:
        async def add(self, *args, **kwargs):
            inbox_calls.append((args, kwargs))
            return {"alert_id": "5"}

    assert await dispatch_scheduled_action_once(None, sessions=sessions, inbox=Inbox())
    assert row.status == "awaiting_run"
    assert inbox_calls == []

    row.status, row.payload = "scheduled", {**row.payload, "run_result": "최종 결과", "run_status": "completed"}
    select_calls = 0
    assert await dispatch_scheduled_action_once(None, sessions=sessions, inbox=Inbox())
    assert inbox_calls[0][0][1] == "agent_reminder"
    assert "최종 결과" in inbox_calls[0][0][3]
    assert row.status == "sent"
    select_calls = 0
    assert await dispatch_scheduled_action_once(None, sessions=sessions, inbox=Inbox()) is False

    row.status, row.payload = "scheduled", {**row.payload, "run_status": "failed"}
    select_calls = 0
    assert await dispatch_scheduled_action_once(None, sessions=sessions, inbox=Inbox())
    assert "실행 상태: 실패" in inbox_calls[1][0][3]


def test_schedule_time_rejects_too_soon_and_over_one_year():
    now = datetime(2026, 12, 17, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="최소 1분"):
        _future_time(now + timedelta(seconds=30), now)
    with pytest.raises(ValueError, match="1년 이내"):
        _future_time(now + timedelta(days=366), now)


@pytest.mark.asyncio
async def test_cancel_preview_shows_what_will_be_cancelled():
    found = SimpleNamespace(kind="mail", due_at=datetime(2027, 1, 10, 0, 0, tzinfo=timezone.utc),
                            payload={"mailbox_user_id": "E1", "to": ["a@example.test"], "cc": [], "subject": "보고", "body": "본문"})
    queries = []

    class Session:
        row = found

        async def scalar(self, query):
            queries.append(str(query))
            return self.row

    @asynccontextmanager
    async def sessions():
        yield Session()

    tool = CancelScheduledActionTool(sessions=sessions)
    call = ToolCall("c1", tool.spec.name, {"scheduled_action_id": str(uuid4())}, Principal("employee"), "session")
    shown = await tool.approval_preview(call)
    assert shown["items"] == {"kind": "메일", "due_at": "2027-01-10 09:00", "to": ["a@example.test"], "subject": "보고", "body": "본문"}
    assert "users.login_id" in queries[0] and "scheduled_action.status IN" in queries[0]  # 본인의, 아직 안 나간 예약만

    Session.row = None
    missing = await tool.approval_preview(call)
    assert missing["items"] == {} and missing["note"]


async def test_unusable_schedule_is_reported_before_approval():
    """빠진 입력·지난 시각은 실행(run)과 같은 이유로 승인 전에(check) 알려 준다."""
    tool = ScheduleNotificationTool(sessions=None)

    def call(**arguments):
        return ToolCall("c", tool.spec.name, {"title": "회의", "message": "회의", **arguments}, Principal("employee"), "s")

    missing = call(trigger="at_time")
    assert await tool.check(missing) == (await tool.run(missing)).content == "언제 알릴지 notify_at을 지정해 주세요."
    past = datetime.now(timezone.utc) - timedelta(hours=1)
    assert "이후여야" in await tool.check(call(trigger="at_time", notify_at=past.isoformat()))
    assert await tool.check(call(trigger="after_minutes", delay_minutes=5)) is None


async def test_scheduled_list_shows_seoul_time():
    row = SimpleNamespace(id=uuid4(), kind="notification", trigger="time", status="scheduled", payload={"title": "회의"},
                          due_at=datetime(2027, 1, 10, 0, 0, tzinfo=timezone.utc))

    class Session:
        async def scalar(self, _query):
            return 1

        async def scalars(self, _query):
            return SimpleNamespace(all=lambda: [row])

    @asynccontextmanager
    async def sessions():
        yield Session()

    tool = ListScheduledActionsTool(sessions=sessions)
    result = await tool.run(ToolCall("c", tool.spec.name, {}, Principal("employee"), "s"))
    assert result.data[0]["due_at"] == "2027-01-10T09:00+09:00"


@needs_db
async def test_requester_is_told_when_scheduled_mail_did_not_go_out(db_sessions):
    """메일 서버가 거절했거나, 답이 없거나, 보내는 중에 서버가 꺼진 메일은 예약한 직원 알림함에 이유를 넣는다. 보냈으면 알리지 않는다."""
    now = datetime.now(timezone.utc)

    class MailServer:
        async def call(self, _name, arguments):
            if arguments["subject"] == "응답 없음":
                raise ConnectionError
            return McpReply(arguments["subject"] == "성공", "" if arguments["subject"] == "성공" else "받는 사람 주소가 없습니다.")

    async with db_sessions() as session:
        await seed_org(session)
        user_id = await session.scalar(select(User.id).where(User.login_id == "G1002"))
        session.add_all([ScheduledAction(user_id=user_id, kind="mail", trigger="time", due_at=now - timedelta(minutes=20), status=status,
                                         updated_at=now - timedelta(minutes=20), payload={
            "mailbox_user_id": "G1002", "to": ["a@example.test"], "cc": [], "subject": subject, "body": "본문"})
            for subject, status in (("성공", "scheduled"), ("거절", "scheduled"), ("응답 없음", "scheduled"), ("중단", "sending"))])
        await session.commit()

    await close_interrupted_actions(db_sessions)
    while await dispatch_scheduled_action_once(MailServer(), sessions=db_sessions):
        pass
    await close_interrupted_actions(db_sessions)  # 다시 확인해도 한 번만 알린다
    async with db_sessions() as session:
        states = {row.payload["subject"]: row.status for row in await session.scalars(select(ScheduledAction))}
        told = {row.title: row for row in await session.scalars(select(Notification).where(Notification.user_id == user_id))}
    assert states == {"성공": "sent", "거절": "failed", "응답 없음": "unknown", "중단": "unknown"}
    assert set(told) == {"예약한 메일을 보내지 못했어요 · 거절", "예약한 메일이 나갔는지 확인할 수 없어요 · 응답 없음",
                         "예약한 메일이 나갔는지 확인할 수 없어요 · 중단"}
    assert "이유: 받는 사람 주소가 없습니다." in told["예약한 메일을 보내지 못했어요 · 거절"].body
    assert all("thread_id" not in row.payload for row in told.values())  # 대화로 넘어가지 않고 이유를 보인다
