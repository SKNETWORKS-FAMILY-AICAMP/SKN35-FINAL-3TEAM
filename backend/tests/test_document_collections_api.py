from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from httpx import ASGITransport, AsyncClient

from app.main import app
from app.routers.auth import current_user
from app.routers.documents import get_store
from app.routers.screen_roles import enforce_screen
from app.services.documents import DocumentStore
from db.engine import get_session
from db.models import User


async def test_collection_rejects_foreign_documents_and_filters_removed_documents(tmp_path, monkeypatch):
    store = DocumentStore(tmp_path / "documents.sqlite3")
    own = await store.save("owner", {"title": "내 문서"}, form_id="form", has_customer_info=False)
    foreign = await store.save("other", {"title": "다른 문서"}, form_id="form", has_customer_info=False)
    key = f"generated:{own['document_id']}"
    foreign_key = f"generated:{foreign['document_id']}"
    rows = []
    session = AsyncMock()

    def add(row):
        row.id = uuid4()
        rows.append(row)

    session.add = Mock(side_effect=add)
    session.scalars.side_effect = lambda _: iter(rows)

    async def database():
        yield session

    monkeypatch.setitem(app.dependency_overrides, get_session, database)
    monkeypatch.setitem(app.dependency_overrides, current_user, lambda: User(id=1, login_id="owner"))
    monkeypatch.setitem(app.dependency_overrides, enforce_screen, lambda: None)
    monkeypatch.setitem(app.dependency_overrides, get_store, lambda: store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        path = "/api/me/collections"
        assert (await client.post(path, json={"name": "업무", "item_keys": [foreign_key]})).status_code == 422
        response = await client.post(path, json={"name": "업무", "item_keys": [key, key]})
        assert response.status_code == 201 and response.json()["item_keys"] == [key]
        await store.delete("owner", own["document_id"])
        assert (await client.get(path)).json()[0]["item_keys"] == []
        session.scalar.return_value = None
        assert (await client.delete(f"{path}/{uuid4()}")).status_code == 404
        session.delete.assert_not_awaited()
