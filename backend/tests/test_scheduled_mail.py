from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from core.tools.scheduled_mail import (ScheduleMailArgs, ScheduleMailTool, _scheduled_time,
                                       dispatch_due_once)
from permission.contracts import Principal, ToolCall


def test_schedule_mail_accepts_iso_time_and_uses_seoul_for_naive_values():
    now = datetime(2026, 12, 17, tzinfo=timezone.utc)
    args = ScheduleMailArgs.model_validate({"to": ["a@example.com"], "subject": "보고서", "body": "본문",
                                            "send_at": "2026-12-18T09:00:00"})
    assert _scheduled_time(args.send_at, now) == datetime(2026, 12, 18, 0, tzinfo=timezone.utc)


def test_schedule_mail_rejects_too_soon_and_over_one_year():
    now = datetime(2026, 12, 17, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="최소 1분"):
        _scheduled_time(now + timedelta(seconds=30), now)
    with pytest.raises(ValueError, match="1년 이내"):
        _scheduled_time(now + timedelta(days=366), now)


class _ScheduleSession:
    def __init__(self):
        self.user = SimpleNamespace(id=73)
        self.added = None
        self.committed = False

    async def scalar(self, _query):
        return self.user

    def add(self, row):
        self.added = row

    async def flush(self):
        self.added.id = uuid4()
        self.added.status = "scheduled"

    async def commit(self):
        self.committed = True


@pytest.mark.asyncio
async def test_schedule_tool_persists_for_authenticated_user_and_is_send_effect():
    session = _ScheduleSession()

    @asynccontextmanager
    async def sessions():
        yield session

    tool = ScheduleMailTool(user_map={}, sessions=sessions)
    assert tool.spec.effect == "send"
    call = ToolCall("c1", tool.spec.name, {
        "to": ["a@example.com"], "subject": "확인", "body": "내용",
        "send_at": "2026-12-18T09:00:00+09:00",
    }, Principal("employee"), "session")
    result = await tool.run(call)
    assert result.ok and session.committed
    assert session.added.user_id == 73
    assert session.added.mailbox_user_id == "employee"
    assert session.added.status == "scheduled"
    assert session.added.to_addrs == ["a@example.com"]


@pytest.mark.asyncio
async def test_dispatch_claims_once_and_marks_unknown_when_mcp_response_is_lost():
    row = SimpleNamespace(id=uuid4(), user_id=73, mailbox_user_id="employee", to_addrs=["a@example.com"],
                          cc_addrs=[], subject="제목", body="본문", status="scheduled", updated_at=None,
                          result=None, sent_at=None)
    user = SimpleNamespace(is_active=True)
    calls = 0

    class Session:
        async def scalar(self, _query):
            nonlocal calls
            calls += 1
            return row if calls == 1 and row.status == "scheduled" else None

        async def get(self, model, _id, **_kwargs):
            return user if model.__name__ == "User" else row

        async def commit(self):
            pass

    @asynccontextmanager
    async def sessions():
        yield Session()

    class Server:
        calls = 0

        async def call(self, name, arguments):
            self.calls += 1
            raise TimeoutError("response lost")

    server = Server()
    assert await dispatch_due_once(server, sessions=sessions)
    assert server.calls == 1
    assert row.status == "unknown"
    assert await dispatch_due_once(server, sessions=sessions) is False
    assert server.calls == 1
