from unittest.mock import AsyncMock

from httpx import ASGITransport, AsyncClient

from app.main import app
from app.routers.auth import current_user
from app.routers.screen_roles import enforce_screen
from db.engine import get_session
from db.models import User


async def test_administrator_knowledge_endpoints_check_role(monkeypatch):
    session = AsyncMock()
    session.get.return_value = None

    async def database():
        yield session

    monkeypatch.setitem(app.dependency_overrides, current_user, lambda: User(id=1))
    monkeypatch.setitem(app.dependency_overrides, get_session, database)
    monkeypatch.setitem(app.dependency_overrides, enforce_screen, lambda: None)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/admin/knowledge/documents")
        assert response.status_code == 403
        response = await client.post("/api/admin/knowledge/documents/1/retry")
        assert response.status_code == 403
    session.execute.assert_not_awaited()


def test_admin_registration_uses_multipart_upload():
    schema = app.openapi()["paths"]["/api/admin/knowledge/documents"]["post"]
    assert "multipart/form-data" in schema["requestBody"]["content"]
    assert "202" in schema["responses"]
