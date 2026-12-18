from httpx import ASGITransport, AsyncClient
from starlette.requests import Request
from types import SimpleNamespace

from app.main import app
from app.routers.auth import current_user
from app.routers.screen_roles import enforce_screen
from app.services.inbox import InboxStore
from db.models import User


async def test_inbox_distinguishes_legacy_ids_and_hides_other_users_alerts(tmp_path, monkeypatch):
    primary = InboxStore(tmp_path / "primary.sqlite3")
    legacy = InboxStore(tmp_path / "legacy.sqlite3")
    await primary.add("other", "notice_result", "다른 직원 알림", "", False, {})
    alert = await legacy.add("owner", "agent_reminder", "에이전트 결과", "완료", False,
                             {"counts": {"total": 2}, "thread_id": "chat-session-123"})
    key = f"local:{alert['alert_id']}"
    monkeypatch.setattr(app.state, "inbox", primary, raising=False)
    monkeypatch.setattr(app.state, "legacy_inbox", legacy, raising=False)
    monkeypatch.setitem(app.dependency_overrides, current_user, lambda: User(id=1, login_id="owner"))
    monkeypatch.setitem(app.dependency_overrides, enforce_screen, lambda: None)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        path = "/api/inbox"
        assert (await client.get(f"{path}/unread-count")).json() == {"unread": 1}
        item = (await client.get(path)).json()[0]
        assert item["alert_id"] == key
        assert item["counts"] == {"total": 2}
        assert item["payload"]["thread_id"] == "chat-session-123"
        assert (await client.get(f"{path}/{alert['alert_id']}")).status_code == 404
        assert (await client.get(f"{path}/{key}")).json()["summary"] == "완료"
        assert (await client.get(f"{path}/unread-count")).json() == {"unread": 0}
        assert (await client.delete(f"{path}/{key}")).status_code == 204
        assert (await client.get(path)).json() == []


async def test_read_only_inbox_user_can_consume_alert(monkeypatch):
    decisions = []

    async def record_screen_check(session, user_id, screen, writes):
        decisions.append((screen, writes))

    monkeypatch.setattr("app.routers.screen_roles.check_screen", record_screen_check)
    request = Request({"type": "http", "method": "DELETE", "path": "/api/inbox/1", "headers": [], "query_string": b""})
    request.scope["route"] = SimpleNamespace(path="/api/inbox/{alert_id}")
    await enforce_screen(request, SimpleNamespace(id=1), object())
    assert decisions == [("inbox", False)]
