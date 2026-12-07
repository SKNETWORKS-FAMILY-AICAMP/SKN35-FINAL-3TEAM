"""Drive MCP 서버(가상 Drive)와 하네스 도구."""

import json
from dataclasses import replace
from pathlib import Path

import pytest
from mcp import Client
from starlette.testclient import TestClient

from contracts.harness import Message
from contracts.permission import Decision, Principal, ToolCall
from drive_mcp.client import FileNotAvailable, GoogleDriveClient, Item, quote
from drive_mcp.config import Settings
from drive_mcp.google_auth import AccountNotConnected, DriveAuthError, load_credentials, token_path
from drive_mcp.server import build_http_app, build_server, build_service
from drive_mcp.service import DriveService, clean_query
from permission import create_checker
from permission.policy import load_policy
from services.chat import sources
from tools.drive import DriveMCPConnection, DriveTool, build_drive_tools

ROOT = Path(__file__).resolve().parents[1]
FAKE = Settings(adapter="fake")


def make_tool(name, service=None):
    server = build_server(service or build_service(FAKE))
    connection = DriveMCPConnection("http://127.0.0.1:8003/mcp", client_factory=lambda: Client(server))
    return DriveTool(name, connection)


async def run(name, user_id, arguments, service=None):
    principal = Principal(user_id, ("member",), {"dept_id": 10, "security_grade": 2})
    return await make_tool(name, service).run(ToolCall("c1", name, arguments, principal, "session"))


@pytest.mark.parametrize("user_id,expected", [
    ("E1001", {"01_공통", "02_영업", "04_개발"}),
    ("E1002", {"01_공통", "03_인사"}),
    ("E2001", {"01_공통"}),
    ("E9999", set()),
])
async def test_each_user_sees_only_shared_folders(user_id, expected):
    result = await run("list_drive_files", user_id, {})
    assert result.ok, result.content
    assert {item["name"] for item in result.data["files"]} == expected


async def test_search_and_read_follow_the_login_user():
    found = await run("search_drive", "E1002", {"query": "인사"})
    assert [item["file_id"] for item in found.data["files"]] == ["doc-hr"]
    read = await run("read_drive_file", "E1002", {"file_id": "doc-hr"})
    assert read.ok and "인사 평가" in json.loads(read.content)["text"]

    assert (await run("search_drive", "E2001", {"query": "인사"})).data["files"] == []
    denied = await run("read_drive_file", "E2001", {"file_id": "doc-hr"})
    assert not denied.ok and "권한" in denied.content and "인사 평가" not in denied.content
    listed = await run("list_drive_files", "E2001", {"folder_id": "fold-hr"})
    assert listed.data["files"] == []


async def test_requester_id_cannot_be_supplied_by_the_model():
    result = await run("read_drive_file", "E2001", {"file_id": "doc-hr", "requester_id": "E1002"})
    assert not result.ok and "인사 평가" not in result.content
    for name in ("search_drive", "list_drive_files", "read_drive_file"):
        assert "requester_id" not in make_tool(name).spec.parameters["properties"]
        assert make_tool(name).spec.effect == "read"


async def test_read_limits_and_unsupported_types():
    short = replace(FAKE, max_read_chars=3)
    result = await run("read_drive_file", "E2001", {"file_id": "doc-common"}, build_service(short))
    assert result.data["truncated"] and len(result.data["text"]) == 3

    class Client_:
        def __init__(self, item):
            self.item = item

        def get(self, file_id):
            return self.item

        def read_bytes(self, item):
            raise AssertionError("내려받으면 안 된다")

    for item in (Item("x", "a.pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
                 Item("x", "big.txt", "text/plain", size=FAKE.max_file_bytes + 1),
                 Item("x", "folder", "application/vnd.google-apps.folder")):
        service = DriveService(lambda _, item=item: Client_(item), FAKE)
        assert not (await run("read_drive_file", "E1001", {"file_id": "x"}, service)).ok


async def test_bad_file_id_is_rejected():
    assert not (await run("read_drive_file", "E1001", {"file_id": "../token"})).ok
    assert not (await run("list_drive_files", "E1001", {"folder_id": "a' or '1"})).ok


async def test_read_result_is_listed_as_a_source():
    result = await run("read_drive_file", "E2001", {"file_id": "doc-common"})
    found = sources([Message("tool", result.content)], answer="근거: Drive 파일 읽기 결과")
    assert [(s.title, s.location, s.opened, s.partial) for s in found] == [("공통_안내", "Google Drive", True, False)]
    listed = await run("search_drive", "E2001", {"query": "공통"})
    assert sources([Message("tool", listed.content)]) == []  # 검색만으로는 읽은 문서가 아니다


def test_generic_words_are_removed_from_the_query():
    assert clean_query("연결시험 문서") == "연결시험"
    assert clean_query("영업 자료 파일") == "영업"
    assert clean_query("문서") == "문서"  # 일반 단어뿐이면 그대로
    assert clean_query("  ") == ""


async def test_search_drops_generic_words():
    found = await run("search_drive", "E2001", {"query": "공통 문서"})
    assert [item["file_id"] for item in found.data["files"]] == ["doc-common"]


def test_name_matches_come_first(monkeypatch):
    client = GoogleDriveClient(lambda: None)
    named, others = [Item("doc", "연결시험", "text/plain")], [Item(i, i, "text/plain") for i in ("ppt", "doc", "md")]
    monkeypatch.setattr(client, "_list", lambda q, limit, **_: others if "fullText" in q else named)
    assert [item.id for item in client.search("연결시험", 10)] == ["doc", "ppt", "md"]
    assert [item.id for item in client.search("연결시험", 2)] == ["doc", "ppt"]


def test_query_text_cannot_break_out_of_the_search_string():
    assert quote("a' or trashed = true \\") == "a\\' or trashed = true \\\\"


def test_google_queries_and_error_mapping(monkeypatch):
    from googleapiclient.errors import HttpError

    calls = []

    class Request:
        def __init__(self, result):
            self.result = result

        def execute(self):
            if isinstance(self.result, Exception):
                raise self.result
            return self.result

    class Files:
        def list(self, **kwargs):
            calls.append(kwargs)
            return Request({"files": [{"id": "1", "name": "n", "mimeType": "text/plain", "size": "5"}]})

        def get(self, **kwargs):
            response = type("R", (), {"status": 404, "reason": "Not Found"})()
            return Request(HttpError(response, b"{}"))

    client = GoogleDriveClient(lambda: None)
    monkeypatch.setattr(client, "_files", lambda: Files())
    assert client.list_children(None, 5)[0].size == 5
    assert calls[-1]["q"].startswith("sharedWithMe")
    client.search("o'k", 5)
    assert "o\\'k" in calls[-1]["q"] and calls[-1]["corpora"] == "allDrives"
    assert calls[-1]["supportsAllDrives"] and calls[-1]["includeItemsFromAllDrives"]
    with pytest.raises(FileNotAvailable):
        client.get("1")


def test_missing_token_and_path_traversal(tmp_path):
    settings = Settings(tokens_dir=tmp_path)
    with pytest.raises(AccountNotConnected):
        load_credentials(settings, "E1001")
    with pytest.raises(DriveAuthError):
        token_path(settings, "../E1001")


def test_real_mode_requires_token_and_fake_http_checks_it():
    with pytest.raises(ValueError):
        build_http_app(build_service(Settings(adapter="google")))
    app = build_http_app(build_service(FAKE), token="test-token")
    with TestClient(app, base_url="http://127.0.0.1:8003") as http:
        assert http.get("/health").json()["adapter"] == "fake"
        assert http.post("/mcp", json={}).status_code == 401


def test_tools_are_off_by_default(monkeypatch):
    monkeypatch.delenv("GDRIVE_MCP_URL", raising=False)
    assert build_drive_tools() == []
    monkeypatch.setenv("GDRIVE_MCP_URL", "http://127.0.0.1:8003/mcp")
    assert [tool.spec.name for tool in build_drive_tools()] == ["search_drive", "list_drive_files", "read_drive_file"]


async def test_policy_allows_the_three_read_tools():
    rules, default = load_policy(ROOT / "config/permissions.yaml")
    checker = create_checker(rules=rules, default=default)
    principal = Principal("E2001", ("member",), {"dept_id": 10, "security_grade": 1})
    for name in ("search_drive", "list_drive_files", "read_drive_file"):
        decision = await checker.check(ToolCall("c", name, {}, principal, "session"))
        assert decision.decision == Decision.ALLOW


# ---------------------------------------------------------------- 올린 파일(PDF·DOCX 등)을 사내 파서로 읽기
PDF = "application/pdf"


class OriginalClient:
    """올린 파일 하나만 있는 Drive. read_bytes 는 원본 바이트를 준다."""

    def __init__(self, item, data=b"%PDF-fake"):
        self.item, self.data = item, data

    def get(self, file_id):
        if file_id != self.item.id:
            raise FileNotAvailable("파일을 찾을 수 없거나 접근 권한이 없습니다.")
        return self.item

    def read_bytes(self, item):
        return self.data


class FakeParsed:
    def __init__(self, status="ok", reason=""):
        self.status, self.reason = status, reason

    def to_dict(self, include_docling=False):
        rows = "\n".join(f"| {i} | 업무 {i:02d} |" for i in range(1, 81))
        table = "| 번호 | 할 일 |\n| --- | --- |\n" + rows
        return {"status": "ok", "pages": 3, "markdown": table,
                "elements": [{"type": "table", "page": 1, "table": {"markdown": table}}]}


def original_tool(item, parse, data=b"%PDF-fake", settings=FAKE):
    service = DriveService(lambda _: OriginalClient(item, data), settings)
    connection = DriveMCPConnection("http://127.0.0.1:8003/mcp", client_factory=lambda: Client(build_server(service)))
    return DriveTool("read_drive_file", connection, parse)


async def read_original(tool, arguments):
    principal = Principal("E1001", ("member",), {"dept_id": 10, "security_grade": 2})
    return await tool.run(ToolCall("c1", "read_drive_file", arguments, principal, "session"))


async def test_uploaded_file_is_read_with_the_company_parser():
    seen = []

    def parse(data, name):
        seen.append((data, name))
        return FakeParsed()

    item = Item("pdf1", "회의록.pdf", PDF, size=9, link="https://drive.google.com/file/d/pdf1/view")
    result = await read_original(original_tool(item, parse), {"file_id": "pdf1"})
    assert result.ok, result.content
    assert seen == [(b"%PDF-fake", "회의록.pdf")]  # 원본 바이트를 파일 이름과 함께 파서에 넘긴다
    data = json.loads(result.content)
    assert "| 번호 | 할 일 |" in data["text"]  # 표는 마크다운 표로
    assert data["title"] == "회의록.pdf" and data["location"] == "Google Drive" and data["read_by"] == "사내 파서"
    assert data["link"].startswith("https://drive.google.com/")
    assert "content_base64" not in result.content  # 원본 바이트는 LLM 에게 가지 않는다
    found = sources([Message("tool", result.content)])
    assert [(s.title, s.location, s.opened) for s in found] == [("회의록.pdf", "Google Drive", True)]


async def test_uploaded_file_can_be_read_in_parts_by_query():
    item = Item("pdf1", "회의록.pdf", PDF, size=9)
    tool = original_tool(item, lambda data, name: FakeParsed())
    result = await read_original(tool, {"file_id": "pdf1", "query": "업무 63"})
    assert result.ok and "업무 63" in json.loads(result.content)["text"]
    assert "query" in tool.spec.parameters["properties"] and "offset" in tool.spec.parameters["properties"]


async def test_without_parser_or_on_parse_failure_the_reason_is_returned():
    item = Item("pdf1", "회의록.pdf", PDF, size=9)
    no_parser = await read_original(original_tool(item, None), {"file_id": "pdf1"})
    assert not no_parser.ok and "읽을 수 없는 형식" in no_parser.content
    failed = await read_original(original_tool(item, lambda d, n: FakeParsed("rejected", "암호 문서")), {"file_id": "pdf1"})
    assert not failed.ok and "암호 문서" in failed.content


async def test_download_limits():
    big = Item("pdf1", "큰파일.pdf", PDF, size=FAKE.max_download_bytes + 1)
    result = await read_original(original_tool(big, lambda d, n: FakeParsed()), {"file_id": "pdf1"})
    assert not result.ok and "너무 커서" in result.content
    google_doc = Item("g1", "문서", "application/vnd.google-apps.document")
    service = DriveService(lambda _: OriginalClient(google_doc), FAKE)
    with pytest.raises(Exception, match="read_drive_file"):
        await service.download("E1001", "g1")
    folder = Item("f1", "폴더", "application/vnd.google-apps.folder")
    with pytest.raises(Exception, match="폴더"):
        await DriveService(lambda _: OriginalClient(folder), FAKE).download("E1001", "f1")


def test_download_tool_is_not_given_to_the_model():
    assert {tool.spec.name for tool in [make_tool(n) for n in ("search_drive", "list_drive_files", "read_drive_file")]} \
        == {"search_drive", "list_drive_files", "read_drive_file"}
    from tools.drive import DRIVE_TOOLS
    assert "download_drive_file" not in DRIVE_TOOLS
