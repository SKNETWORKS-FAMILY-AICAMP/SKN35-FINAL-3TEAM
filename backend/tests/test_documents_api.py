from io import BytesIO

from docx import Document
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.routers.auth import current_user
from app.routers.documents import get_store
from app.routers.screen_roles import enforce_screen
from app.services.documents import DocumentStore
from db.models import User


async def test_generated_documents_are_only_accessible_to_their_owner(tmp_path, monkeypatch):
    store = DocumentStore(tmp_path / "documents.sqlite3")
    document = {"title": "시장 보고서", "blocks": [{"type": "paragraph", "text": "금리 검토"}]}
    own = await store.save("E1001", document, form_id="market-daily-brief", has_customer_info=True)
    other = await store.save("E1002", document, form_id="market-daily-brief", has_customer_info=False)
    monkeypatch.setitem(app.dependency_overrides, current_user, lambda: User(id=1, login_id="E1001"))
    monkeypatch.setitem(app.dependency_overrides, enforce_screen, lambda: None)
    monkeypatch.setitem(app.dependency_overrides, get_store, lambda: store)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        listing = await client.get("/api/documents", params={"q": "보고서", "kind": "form", "limit": 1})
        assert listing.status_code == 200
        assert listing.json()["total"] == 1
        assert listing.json()["items"][0]["document_id"] == own["document_id"]
        assert listing.json()["items"][0]["has_customer_info"] is True
        foreign = f"/api/documents/{other['document_id']}"
        assert (await client.get(foreign)).status_code == 404
        assert (await client.get(f"{foreign}/download?format=docx")).status_code == 404
        assert (await client.delete(foreign)).status_code == 404
        path = f"/api/documents/{own['document_id']}"
        assert (await client.get(path)).json()["document"] == document
        download = await client.get(f"{path}/download?format=docx")
        assert download.status_code == 200
        assert download.headers["cache-control"] == "no-store"
        assert Document(BytesIO(download.content)).paragraphs[1].text == "금리 검토"
        assert (await client.delete(path)).status_code == 204
        assert (await client.get(path)).status_code == 404
