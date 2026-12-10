import hashlib
import json
import sqlite3
from contextlib import closing

import httpx
import pytest

from contracts.permission import Principal, ToolCall
from main import create_app
from permission import create_checker
from permission.approval import FutureApprovalHandler
from permission.audit import JsonlAuditLogger
from permission.policy import load_policy
from services.container import AppServices
from services.uploads import UploadStore
from services.users import UserDirectory
from tests.fakes import ScriptedLLM
from tests.knowledge.ingestion.parsers.test_pipeline import _hwpx
from tools.parse_doc import ParseDocTool
from tools.registry import SimpleToolRegistry

KIM = Principal("kim", ("member",), {"dept_id": 10, "security_grade": 2})
PARK = Principal("park", ("member",), {"dept_id": 20, "security_grade": 2})
HEADERS = {"X-User-Id": "kim"}


@pytest.fixture
def setup(tmp_path):
    uploads = UploadStore(tmp_path / "uploads")
    tool = ParseDocTool(uploads.directory, uploads=uploads)
    rules, default = load_policy("config/permissions.yaml")
    svc = AppServices(
        llm=ScriptedLLM([]), tools=SimpleToolRegistry([tool]),
        checker=create_checker(rules=rules, default=default),
        approvals=FutureApprovalHandler(1), audit=JsonlAuditLogger(tmp_path / "audit.jsonl"),
        users=UserDirectory({"kim": KIM, "park": PARK}), uploads=uploads,
    )
    app = create_app(build=lambda: svc)
    app.state.services = svc
    return app, svc, tool


async def test_upload_chat_parse_and_followup(setup):
    app, svc, _ = setup
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        upload = await client.post("/api/uploads", headers=HEADERS, files={"file": ("업무지침.hwpx", _hwpx())})
        assert upload.status_code == 201
        metadata = upload.json()
        assert metadata["filename"] == "업무지침.hwpx" and metadata["file_id"] != metadata["filename"]
        svc.llm = ScriptedLLM([
            {"tool_calls": [{"id": "parse-1", "name": "parse_doc", "arguments": {"file_id": metadata["file_id"]}}]},
            {"content": "개인정보 처리 기준과 표를 읽었습니다."},
            {"content": "앞서 첨부하신 문서입니다."},
        ])
        agent = (await client.post("/api/agents", headers=HEADERS, json={
            "name": "파서", "system_prompt": "첨부를 읽으세요.", "tools": ["parse_doc"],
        })).json()
        response = await client.post("/api/chat/messages", headers=HEADERS, json={
            "agent_id": agent["agent_id"], "file_ids": [metadata["file_id"]],
        })
        assert response.status_code == 200, response.text
        body = response.json()
        parsed = json.loads(body["tool_events"][0]["result"])
        assert parsed["filename"] == "업무지침.hwpx" and "제1장 총칙" in parsed["text"]
        assert body["sources"][0]["title"] == "업무지침.hwpx"
        first_messages = svc.llm.calls[0][0]
        assert metadata["file_id"] in first_messages[-1].content
        assert "parse_doc" in first_messages[0].content
        followup = await client.post("/api/chat/messages", headers=HEADERS, json={
            "session_id": body["session_id"], "content": "이 문서 제목은?",
        })
        assert followup.status_code == 200
        assert any(metadata["file_id"] in message.content for message in svc.llm.calls[-1][0])


async def test_other_users_file_is_denied_by_chat_and_tool(setup):
    app, svc, tool = setup
    item = svc.uploads.create("kim", "규정.hwpx", _hwpx())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/chat/messages", headers={"X-User-Id": "park"}, json={
            "content": "읽어줘", "file_ids": [item["file_id"]],
        })
        assert response.status_code == 404
    result = await tool.run(ToolCall("c1", "parse_doc", {"file_id": item["file_id"]}, PARK, "s1"))
    assert not result.ok
    assert svc.llm.calls == []


async def test_agent_without_parser_rejects_attachment(setup):
    app, svc, _ = setup
    item = svc.uploads.create("kim", "규정.hwpx", _hwpx())
    agent = await svc.agents.create(KIM, name="일반", system_prompt="일반 응답", tools=())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/chat/messages", headers=HEADERS, json={
            "agent_id": agent.agent_id, "file_ids": [item["file_id"]],
        })
        assert response.status_code == 409
    assert svc.llm.calls == []


@pytest.mark.parametrize("filename,data,status", [("bad.exe", b"x", 422), ("empty.pdf", b"", 422), ("big.pdf", b"x" * (20*1024*1024+1), 413)])
async def test_upload_limits(setup, filename, data, status):
    app, _, _ = setup
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        result = await client.post("/api/uploads", headers=HEADERS, files={"file": (filename, data)})
        assert result.status_code == status


async def test_upload_requires_user_and_chat_validates_lists(setup):
    app, _, _ = setup
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post("/api/uploads", files={"file": ("a.pdf", b"x")})).status_code == 401
        for body in ({}, {"file_ids": ["a", "a"]}, {"file_ids": [str(n) for n in range(6)]}):
            assert (await client.post("/api/chat/messages", headers=HEADERS, json=body)).status_code == 422


def test_same_filenames_do_not_collide_and_ownership_survives_restart(tmp_path):
    store = UploadStore(tmp_path)
    first = store.create("kim", "규정.hwpx", _hwpx())
    second = store.create("park", "규정.hwpx", _hwpx())
    assert first["file_id"] != second["file_id"]
    reopened = UploadStore(tmp_path)
    assert reopened.get_owned(first["file_id"], "kim")["filename"] == "규정.hwpx"
    assert reopened.get_owned(first["file_id"], "park") is None


async def test_existing_unregistered_files_cannot_bypass_ownership(setup):
    _, svc, tool = setup
    svc.uploads.directory.mkdir(parents=True, exist_ok=True)
    (svc.uploads.directory / "shared.hwpx").write_bytes(_hwpx())
    result = await tool.run(ToolCall("c1", "parse_doc", {"file_id": "shared.hwpx"}, KIM, "s1"))
    assert not result.ok


# ── 같은 파일은 하나만 저장, 연결이 0개가 되면 실제 파일 삭제 (12/06) ──

DAY = 86400


def _files(store: UploadStore) -> list:
    return sorted(p.name for p in (store.directory / "files").glob("*") if p.is_file())


def _row(store: UploadStore, file_id: str) -> dict:
    with closing(sqlite3.connect(store.directory / "uploads.sqlite3")) as connection:
        connection.row_factory = sqlite3.Row
        return dict(connection.execute("SELECT * FROM uploads WHERE file_id=?", (file_id,)).fetchone())


def test_same_content_is_stored_once_and_deleted_after_last_link(tmp_path):
    store = UploadStore(tmp_path)
    data = _hwpx()
    a = store.create("kim", "규정.hwpx", data)
    b = store.create("park", "규정 사본.hwpx", data)
    assert a["file_id"] != b["file_id"]
    assert _files(store) == [hashlib.sha256(data).hexdigest() + ".hwpx"]   # 실제 파일은 하나
    _, path = store.locate(b["file_id"], "park")
    UploadStore.parsed_path(path).parent.mkdir()
    UploadStore.parsed_path(path).write_text("{}", encoding="utf-8")

    assert store.release([a["file_id"]], "kim") == {"released": 1, "files_deleted": 0}   # B 가 아직 씀
    assert store.get_owned(a["file_id"], "kim") is None
    assert store.get_owned(b["file_id"], "park")["filename"] == "규정 사본.hwpx"
    assert path.is_file()

    assert store.release([b["file_id"]], "park") == {"released": 1, "files_deleted": 1}  # 마지막 연결
    assert not path.exists() and not UploadStore.parsed_path(path).exists()
    row = _row(store, a["file_id"])   # 기록 줄은 남는다 (누가·이름·sha256·삭제 시각)
    assert row["owner"] == "kim" and row["sha256"] == hashlib.sha256(data).hexdigest() and row["deleted_at"]


def test_release_only_touches_my_links(tmp_path):
    store = UploadStore(tmp_path)
    a = store.create("kim", "규정.hwpx", _hwpx())
    assert store.release([a["file_id"]], "park") == {"released": 0, "files_deleted": 0}
    assert store.get_owned(a["file_id"], "kim") is not None


def test_unused_links_expire_after_30_days(tmp_path):
    store = UploadStore(tmp_path)
    data = _hwpx()
    a = store.create("kim", "규정.hwpx", data, now=0)
    b = store.create("park", "규정.hwpx", data, now=0)
    store.touch(a["file_id"], "kim", now=20 * DAY)          # kim 은 20일째에 답에 썼다
    assert store.expire(now=31 * DAY) == {"released": 1, "files_deleted": 0}   # park 만 만료, 파일은 kim 이 씀
    assert store.get_owned(b["file_id"], "park") is None and store.get_owned(a["file_id"], "kim") is not None
    assert store.expire(now=51 * DAY) == {"released": 1, "files_deleted": 1}
    assert _files(store) == []


def test_old_uploads_keep_working_and_are_cleaned_the_same_way(tmp_path):
    with closing(sqlite3.connect(tmp_path / "uploads.sqlite3")) as connection, connection:   # 예전 표 (4칸)
        connection.execute("CREATE TABLE uploads (file_id TEXT PRIMARY KEY, owner TEXT NOT NULL,"
                           " filename TEXT NOT NULL, size_bytes INTEGER NOT NULL)")
        connection.execute("INSERT INTO uploads VALUES ('old1.hwpx', 'kim', '예전.hwpx', 3)")
    (tmp_path / "old1.hwpx").write_bytes(b"old")
    (tmp_path / "parsed").mkdir()
    (tmp_path / "parsed" / "old1.hwpx.json").write_text("{}", encoding="utf-8")
    store = UploadStore(tmp_path)
    assert store.get_owned("old1.hwpx", "kim")["filename"] == "예전.hwpx"
    assert store.release(["old1.hwpx"], "kim") == {"released": 1, "files_deleted": 1}
    assert not (tmp_path / "old1.hwpx").exists() and not (tmp_path / "parsed" / "old1.hwpx.json").exists()


async def test_parse_doc_shares_parsed_copy_and_counts_as_use(setup):
    _, svc, tool = setup
    data = _hwpx()
    a = svc.uploads.create("kim", "규정.hwpx", data, now=0)
    b = svc.uploads.create("park", "규정.hwpx", data, now=0)
    first = json.loads((await tool.run(ToolCall("c1", "parse_doc", {"file_id": a["file_id"]}, KIM, "s1"))).content)
    second = json.loads((await tool.run(ToolCall("c2", "parse_doc", {"file_id": b["file_id"]}, PARK, "s2"))).content)
    assert first["file_id"] == a["file_id"] and second["file_id"] == b["file_id"]   # 실제 파일 이름은 안 보인다
    assert not first["cached"] and second["cached"]                                  # 파싱본을 같이 쓴다
    assert _row(svc.uploads, a["file_id"])["last_used_at"] > 0                       # 읽은 것 = 쓴 것


async def test_deleting_a_session_releases_its_attachments(setup):
    app, svc, _ = setup
    data = _hwpx()
    other = svc.uploads.create("park", "규정.hwpx", data)        # 같은 파일을 park 도 올려 둠
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        mine = (await client.post("/api/uploads", headers=HEADERS, files={"file": ("규정.hwpx", data)})).json()
        svc.llm = ScriptedLLM([{"content": "받았습니다."}] * 3)
        agent = (await client.post("/api/agents", headers=HEADERS, json={
            "name": "파서", "system_prompt": "첨부를 읽으세요.", "tools": ["parse_doc"],
        })).json()
        chat = (await client.post("/api/chat/messages", headers=HEADERS, json={
            "agent_id": agent["agent_id"], "content": "보관만 해 줘", "file_ids": [mine["file_id"]],
        })).json()
        assert (await client.delete(f"/api/chat/sessions/{chat['session_id']}", headers=HEADERS)).status_code == 204
    assert svc.uploads.get_owned(mine["file_id"], "kim") is None
    assert svc.uploads.get_owned(other["file_id"], "park") is not None   # park 연결은 그대로 → 파일도 남음
    svc.uploads.release([other["file_id"]], "park")
    assert _files(svc.uploads) == []


def _parsed(store: UploadStore, data: bytes, ext: str = ".hwpx") -> dict:
    original = store.directory / "files" / (hashlib.sha256(data).hexdigest() + ext)
    return json.loads(UploadStore.parsed_path(original).read_text(encoding="utf-8"))


async def test_original_is_dropped_after_parse_and_parsed_copy_answers(setup):
    _, svc, tool = setup
    data = _hwpx()
    a = svc.uploads.create("kim", "규정.hwpx", data)
    first = await tool.run(ToolCall("c1", "parse_doc", {"file_id": a["file_id"]}, KIM, "s1"))
    assert first.ok and _files(svc.uploads) == []                         # 원본은 지웠다
    assert "docling_doc" not in _parsed(svc.uploads, data)                 # 파싱본에 Docling 내부 구조 없음
    assert svc.uploads.get_owned(a["file_id"], "kim") is not None          # 파싱본이 있으니 계속 내 첨부
    again = json.loads((await tool.run(ToolCall("c2", "parse_doc", {"file_id": a["file_id"]}, KIM, "s1"))).content)
    assert again["cached"] and "제1장 총칙" in again["text"]
    assert svc.uploads.release([a["file_id"]], "kim") == {"released": 1, "files_deleted": 1}   # 파싱본도 지운다
    assert list((svc.uploads.directory / "files" / "parsed").glob("*.json")) == []


async def test_new_parser_uses_old_copy_until_the_same_file_comes_back(setup, monkeypatch):
    _, svc, tool = setup
    data = _hwpx()
    a = svc.uploads.create("kim", "규정.hwpx", data)
    assert (await tool.run(ToolCall("c1", "parse_doc", {"file_id": a["file_id"]}, KIM, "s1"))).ok
    old = _parsed(svc.uploads, data)["parser_version"]
    monkeypatch.setattr("tools.parse_doc.PARSER_VERSION", "9.9.9")           # 파서가 업데이트됐다
    monkeypatch.setattr("knowledge.ingestion.parsers.pipeline.PARSER_VERSION", "9.9.9")

    stale = await tool.run(ToolCall("c2", "parse_doc", {"file_id": a["file_id"]}, KIM, "s1"))
    assert stale.ok and _parsed(svc.uploads, data)["parser_version"] == old   # 원본이 없어 옛 파싱본으로 답한다

    b = svc.uploads.create("park", "규정.hwpx", data)                        # 같은 파일을 다시 올림 → 원본이 생김
    assert len(_files(svc.uploads)) == 1
    fresh = json.loads((await tool.run(ToolCall("c3", "parse_doc", {"file_id": b["file_id"]}, PARK, "s2"))).content)
    assert not fresh["cached"] and _parsed(svc.uploads, data)["parser_version"] == "9.9.9"
    assert _files(svc.uploads) == []                                          # 새 파싱본이 생겼으니 원본은 다시 지움


async def test_same_file_uploaded_again_is_not_parsed_again(setup):
    _, svc, tool = setup
    data = _hwpx()
    a = svc.uploads.create("kim", "규정.hwpx", data)
    assert (await tool.run(ToolCall("c1", "parse_doc", {"file_id": a["file_id"]}, KIM, "s1"))).ok
    b = svc.uploads.create("park", "규정.hwpx", data)                        # 원본이 다시 생기지만
    second = json.loads((await tool.run(ToolCall("c2", "parse_doc", {"file_id": b["file_id"]}, PARK, "s2"))).content)
    assert second["cached"] and _files(svc.uploads) == []                     # 파싱본이 최신이면 그대로 쓴다


async def test_keep_original_option(tmp_path):
    uploads = UploadStore(tmp_path / "uploads")
    tool = ParseDocTool(uploads.directory, uploads=uploads, keep_original=True)
    a = uploads.create("kim", "규정.hwpx", _hwpx())
    assert (await tool.run(ToolCall("c1", "parse_doc", {"file_id": a["file_id"]}, KIM, "s1"))).ok
    assert len(_files(uploads)) == 1


def test_link_without_original_or_parsed_copy_is_gone(tmp_path):
    store = UploadStore(tmp_path)
    a = store.create("kim", "규정.hwpx", _hwpx())
    _, path = store.locate(a["file_id"], "kim")
    assert store.discard_original(path) is False and path.is_file()          # 파싱본이 없으면 원본을 안 지운다
    path.unlink()
    assert store.get_owned(a["file_id"], "kim") is None
