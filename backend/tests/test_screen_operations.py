from datetime import datetime, timezone
from unittest.mock import AsyncMock

from httpx import ASGITransport, AsyncClient

from app.main import app
from app.routers.auth import current_user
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
