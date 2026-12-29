from unittest.mock import AsyncMock
from uuid import uuid4

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update

from app.ingest_worker import Job, now, run_job
from app.main import app
from app.routers.auth import current_user
from app.routers.screen_roles import enforce_screen
from db.engine import get_session
from db.models import MAX_GRADE, Dept, DocVersion, IngestJob, User, UserRole
from knowledge.retrieval import search_chunks
from tests.conftest import needs_db
from tests.test_attachments import FakeEmbedder, FakeParser, parsed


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


@needs_db
async def test_library_upload_retry_download_and_search(db_sessions, monkeypatch):
    monkeypatch.setattr("knowledge.ingestion.chunkers.tokens.count", lambda value: len(value) // 2)
    async with db_sessions() as session:
        dept = Dept(name="문서 적재 시험")
        session.add(dept)
        await session.flush()
        admin = User(login_id=f"test-{uuid4().hex}", name="시험 관리자", dept_id=dept.id, security_grade=MAX_GRADE)
        session.add(admin)
        await session.flush()
        session.add(UserRole(role="admin", user_id=admin.id))
        await session.commit()

    async def database():
        async with db_sessions() as session:
            yield session

    async def ingest(doc_id, parser):
        # Claim only this test's job, without consuming other pending documents.
        async with db_sessions() as session:
            row, filename = (await session.execute(select(IngestJob, DocVersion.file_name)
                             .join(DocVersion, DocVersion.id == IngestJob.doc_version_id)
                             .where(DocVersion.doc_id == doc_id))).one()
            assert row.status == "queued"
            row.status, row.heartbeat_at = "running", now()
            row.attempts += 1
            job = Job(row.id, row.doc_version_id, row.attempts, filename)
            await session.commit()
        await run_job(db_sessions, job, parser, FakeEmbedder())

    monkeypatch.setitem(app.dependency_overrides, current_user, lambda: admin)
    monkeypatch.setitem(app.dependency_overrides, get_session, database)
    prefix = "/api/admin/knowledge/documents"
    original = b"%PDF-1.4 test"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        upload = await client.post(prefix, files={"file": ("sample.pdf", original)},
                                   data={"scope": "company", "category": "내규", "security_grade": "2"})
        assert upload.status_code == 202
        doc_id = upload.json()["id"]
        path = f"{prefix}/{doc_id}"
        await ingest(doc_id, FakeParser(parsed("partial", [3])))
        partial = (await client.get(path)).json()
        assert partial["status"] == "partial" and partial["parsing"]["missing_pages"] == [3]
        assert (await client.post(f"{path}/retry")).status_code == 202
        await ingest(doc_id, FakeParser(parsed()))
        ready = (await client.get(path)).json()
        assert ready["status"] == "ready" and ready["hidden_passages"] == 0
        async with db_sessions() as session:  # 한 조각에서 두 문장이 걸려도 숨긴 조각은 하나
            await session.execute(update(DocVersion).where(DocVersion.doc_id == doc_id).values(
                safeguard={"checked": 2, "unchecked": 0, "flagged": [{"chunk_index": 0}, {"chunk_index": 0}]}))
            await session.commit()
        assert (await client.get(path)).json()["hidden_passages"] == 1
        assert (await client.get(f"{path}/files/original")).content == original
        assert (await client.get(f"{path}/files/parsed")).status_code == 200
        async with db_sessions() as session:
            hits = await search_chunks(session, FakeEmbedder().embed_query("한도"), dept_id=dept.id,
                                       security_grade=MAX_GRADE, doc_ids=[doc_id])
            assert hits and hits[0]["doc_id"] == doc_id
        assert (await client.patch(path, json={"enabled": False})).status_code == 200
        async with db_sessions() as session:
            hits = await search_chunks(session, FakeEmbedder().embed_query("한도"), dept_id=dept.id,
                                       security_grade=MAX_GRADE, doc_ids=[doc_id])
            assert hits == []
