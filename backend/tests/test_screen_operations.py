import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

from httpx import ASGITransport, AsyncClient

from app.main import app
from app.routers.auth import current_user
from app.routers.runs import live_runs
from app.services.live_runs import ThreadEvents
from app.services.workflow_triggers import next_schedule
from db.engine import get_session
from db.models import User


def test_seoul_schedule_rolls_forward_after_the_current_occurrence():
    monday_at_nine = datetime(2026, 12, 14, tzinfo=timezone.utc)
    weekly = next_schedule({"time": "09:00", "weekdays": [0]}, monday_at_nine)
    assert weekly.astimezone(timezone.utc) == datetime(2026, 12, 21, tzinfo=timezone.utc)
    february = next_schedule({"time": "09:00", "last_day_of_month": True},
                             datetime(2028, 2, 1, tzinfo=timezone.utc))
    assert february.astimezone(timezone.utc) == datetime(2028, 2, 29, tzinfo=timezone.utc)


async def test_screen_permission_denies_requests_before_the_endpoint_queries_data(monkeypatch):
    session = AsyncMock()
    session.scalars.return_value = iter([{"workflows": "none"}])

    async def database():
        yield session

    monkeypatch.setitem(app.dependency_overrides, get_session, database)
    monkeypatch.setitem(app.dependency_overrides, current_user, lambda: User(id=10))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/workflows")
    assert response.status_code == 403
    session.execute.assert_not_awaited()


async def test_workflow_events_reject_unauthenticated_requests_before_lookup(monkeypatch):
    session = AsyncMock()

    async def database():
        yield session

    monkeypatch.setenv("ARGUS_MAIL_EVENT_TOKEN", "token-for-test")
    monkeypatch.setitem(app.dependency_overrides, get_session, database)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/integrations/workflows/8e9c2ca5-348f-4bdf-ac67-3866fce261d0/mail/events",
                                     json={"event_id": "1", "source": "inbox"})
    assert response.status_code == 401
    session.get.assert_not_awaited()


async def test_waiting_for_an_answer_does_not_hold_a_database_connection(monkeypatch):
    """답을 기다리는 화면은 몇 분씩 열려 있다. 그동안 DB 연결을 쥐고 있으면 대화 15개에 연결이 모두 막힌다 (12-24 재현)."""
    class Session:
        holding = False

        async def scalar(self, *_):
            self.holding = True  # 조회하면 연결을 잡고, 닫을 때까지 놓지 않는다
            return 1

        async def close(self):
            self.holding = False

    session, while_streaming = Session(), []

    async def database():
        yield session

    async def receive():
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.body" and message.get("body"):
            while_streaming.append(session.holding)
            gone.set()

    gone = asyncio.Event()
    monkeypatch.setitem(app.dependency_overrides, get_session, database)
    monkeypatch.setitem(app.dependency_overrides, current_user, lambda: User(id=10))
    monkeypatch.setitem(app.dependency_overrides, live_runs,
                        lambda: SimpleNamespace(events=ThreadEvents(), test_owner=lambda _: None))
    path = "/api/threads/8e9c2ca5-348f-4bdf-ac67-3866fce261d0/events"
    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1", "method": "GET",
             "path": path, "raw_path": path.encode(), "root_path": "", "scheme": "http", "query_string": b"", "headers": [],
             "client": ("test", 1), "server": ("test", 80)}
    await asyncio.wait_for(app(scope, receive, send), 10)
    assert while_streaming == [False]
