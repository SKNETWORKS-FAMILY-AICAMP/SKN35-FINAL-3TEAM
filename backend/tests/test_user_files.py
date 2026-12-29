"""직원별 폴더를 쓰는 외부 MCP(엑셀 등): 경로 고정, 결과에서 사번 폴더 숨기기, 내 문서 저장·내려받기."""

from dataclasses import replace

import pytest
from httpx import ASGITransport, AsyncClient
from langchain.agents.middleware import ModelResponse
from langchain.messages import AIMessage

from app.main import app
from app.routers.auth import current_user
from app.routers.documents import get_store
from app.routers.screen_roles import enforce_screen
from app.services.documents import DocumentStore
from app.services.mcp_servers import EXTRA_DOMAIN
from core.config import load_yaml
from core.middleware.tool_order import ToolOrderMiddleware
from core.tools.contracts import ToolResult, ToolSpec
from core.tools.mcp_client import McpReply
from core.tools.registry import same_turn_tools, tool_registry
from core.tools.user_files import (
    SaveFileTool,
    UserFolder,
    split_cells,
    squeezed_cell,
    target_range,
    typed,
    user_folders,
    wrap_user_folder,
)
from db.models import User
from permission.contracts import Principal, ToolCall

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def folder(root):
    return UserFolder("excel", root, ("path", "csv_path"), ("directory",), {".xlsx": XLSX})


def call(name, arguments, user="J1003"):
    return ToolCall("c1", name, arguments, Principal(user_id=user), "s1")


class Echo:
    """MCP 도구 대신: 받은 인자를 그대로 돌려준다."""

    def __init__(self, name, properties):
        self.spec = ToolSpec(name, "", {"type": "object", "properties": {p: {"type": "string"} for p in properties}})
        self.seen = None

    async def run(self, c):
        self.seen = c.arguments
        return ToolResult(c.call_id, True, f'{{"path": "{c.arguments.get("path")}"}}', data={c.arguments.get("path"): 1})


def test_paths_stay_in_the_employee_folder(tmp_path):
    f = folder(tmp_path)
    assert f.inside("J1003", "보고서.xlsx") == "J1003/보고서.xlsx"
    assert f.inside("J1003", "J1003/보고서.xlsx") == "J1003/보고서.xlsx"  # 결과 경로를 그대로 다시 넘겨도 한 번만
    assert f.inside("J1003", "") == "J1003"
    for bad in ("../J2000/a.xlsx", "/etc/passwd", "C:\\a.xlsx", "a/../../b.xlsx"):
        with pytest.raises(ValueError):
            f.inside("J1003", bad)


async def test_wrapped_tool_gets_own_folder_and_hides_it(tmp_path):
    folders = {"excel": folder(tmp_path)}
    write = Echo("excel__write_range", ["path", "sheet"])
    listing = Echo("excel__list_workbooks", ["directory"])
    other = Echo("fetch__fetch", ["url"])
    assert wrap_user_folder(other, folders) is other

    result = await wrap_user_folder(write, folders).run(call("excel__write_range", {"path": "a.xlsx", "sheet": "S"}))
    assert write.seen == {"path": "J1003/a.xlsx", "sheet": "S"}  # 폴더 인자는 받지 않는 도구에 넣지 않는다
    assert result.content == '{"path": "a.xlsx"}' and result.data == {"a.xlsx": 1}
    assert (tmp_path / "J1003").is_dir()

    await wrap_user_folder(listing, folders).run(call("excel__list_workbooks", {}))
    assert listing.seen == {"directory": "J1003"}  # 목록은 비워도 내 폴더만

    refused = await wrap_user_folder(write, folders).run(call("excel__write_range", {"path": "../J2000/a.xlsx"}))
    assert not refused.ok and write.seen == {"path": "J1003/a.xlsx", "sheet": "S"}  # 막힌 호출은 서버에 가지 않는다


def test_folder_comes_from_env_relative_to_repo(tmp_path, monkeypatch):
    config = {"excel": {"dir_env": "TEST_EXCEL_DIR", "path_args": ["path"], "file_types": {".xlsx": XLSX}}}
    monkeypatch.delenv("TEST_EXCEL_DIR", raising=False)
    assert user_folders(config, base=tmp_path) == {}
    monkeypatch.setenv("TEST_EXCEL_DIR", "data/excel")
    assert user_folders(config, base=tmp_path)["excel"].root == tmp_path / "data/excel"


async def test_saved_file_downloads_as_is_only_for_its_owner(tmp_path, monkeypatch):
    store = DocumentStore(tmp_path / "documents.sqlite3")
    save = SaveFileTool({"excel": folder(tmp_path / "excel")}, store, max_bytes=1024)
    assert save.spec.domain != EXTRA_DOMAIN  # 외부 MCP 영역 도구는 서버가 뜰 때 DB 기준으로 다시 만들며 빠진다
    (tmp_path / "excel" / "J1003").mkdir(parents=True)
    (tmp_path / "excel" / "J1003" / "표.xlsx").write_bytes(b"PK-xlsx")
    (tmp_path / "excel" / "J2000").mkdir()
    (tmp_path / "excel" / "J2000" / "남.xlsx").write_bytes(b"PK-other")
    (tmp_path / "excel" / "J1003" / "메모.txt").write_text("x")

    assert not (await save.run(call("save_file_to_documents", {"source": "excel", "path": "../J2000/남.xlsx"}))).ok
    assert not (await save.run(call("save_file_to_documents", {"source": "excel", "path": "남.xlsx"}))).ok  # 내 폴더엔 없다
    assert not (await save.run(call("save_file_to_documents", {"source": "excel", "path": "메모.txt"}))).ok
    racing = ToolCall("c2", "save_file_to_documents", {"source": "excel", "path": "표.xlsx"}, Principal(user_id="J1003"),
                      "s1", context={"turn_tools": ["excel__format_range"]})
    refused = await save.run(racing)  # 같은 차례의 서식이 저장 뒤에 끝날 수 있다 → 다음 차례에 다시
    assert not refused.ok and "excel__format_range" in refused.content
    saved = await save.run(call("save_file_to_documents", {"source": "excel", "path": "표.xlsx", "title": "월말 표"}))
    assert saved.ok and saved.data["file_name"] == "표.xlsx"  # 채팅 카드가 원본 받기 버튼을 고른다
    document_id = saved.data["document_id"]

    monkeypatch.setitem(app.dependency_overrides, enforce_screen, lambda: None)
    monkeypatch.setitem(app.dependency_overrides, get_store, lambda: store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        monkeypatch.setitem(app.dependency_overrides, current_user, lambda: User(id=1, login_id="J1003"))
        listing = (await client.get("/api/documents")).json()["items"]
        assert [(d["kind"], d["title"]) for d in listing] == [("file", "월말 표")]
        download = await client.get(f"/api/documents/{document_id}/download")
        assert download.status_code == 200 and download.content == b"PK-xlsx"
        assert download.headers["content-type"] == XLSX
        assert "filename*=UTF-8''%EC%9B%94%EB%A7%90%20%ED%91%9C.xlsx" in download.headers["content-disposition"]
        monkeypatch.setitem(app.dependency_overrides, current_user, lambda: User(id=2, login_id="J2000"))
        assert (await client.get(f"/api/documents/{document_id}/download")).status_code == 404


def test_same_turn_tools_are_the_other_calls_of_that_answer():
    answer = AIMessage("", tool_calls=[{"name": "excel__format_range", "args": {}, "id": "a"},
                                       {"name": "save_file_to_documents", "args": {}, "id": "b"}])
    state = {"messages": [AIMessage("", tool_calls=[{"name": "excel__write_range", "args": {}, "id": "z"}]), answer]}
    assert same_turn_tools(state, "b") == ["excel__format_range"]
    assert same_turn_tools(state, "z") == []
    assert same_turn_tools({}, "b") == []


def test_numbers_written_as_text_become_numbers():
    """글자로 적은 숫자는 합계·차트에서 빠진다. 엑셀에 직접 칠 때처럼 숫자로 넣고, 번호·수식·날짜는 그대로 둔다."""
    rows = [["여신", "30", "1,250,000", "-3.5", "0", 7], ["007", "110123456789", "12,000,000,000", "=SUM(B2:B3)", "2026-01-31", None],
            ["12%", "3개", "1,20", "", True, "010-1234-5678"]]
    assert typed(rows, 12) == ([["여신", 30, 1250000, -3.5, 0, 7],
                                ["007", "110123456789", 12000000000, "=SUM(B2:B3)", "2026-01-31", None],
                                ["12%", "3개", "1,20", "", True, "010-1234-5678"]], 5)


@pytest.mark.parametrize(("row", "found"), [
    (["여신", "30, 28", None], "30, 28"), (["여신", "30, 28"], "30, 28"), (["여신", "30, 28", "28"], "30, 28"),
    (["여신", "1,250, 30", 30], "1,250, 30"), (["여신", "30, 28", "25, 25"], "30, 28"),
    (["여신", "30, 28", "수신", "25, 25"], "30, 28"),
    (["여신", "1,250", None], None),  # 쉼표 찍은 숫자 하나
    (["여신", 30, "1, 3"], None), (["여신", "1, 3", "확인"], None), (["가, 나", None, None], None),
])
def test_values_squeezed_into_one_cell_are_found(row, found):
    assert squeezed_cell([["부서", "대상", "이수"], row]) == found


HEAD = ["부서", "대상", "이수"]


@pytest.mark.parametrize(("rows", "split"), [
    ([HEAD, ["여신", "30, 28", "28"], ["감사", "8, 8", 8]], [HEAD, ["여신", "30", "28"], ["감사", "8", 8]]),
    ([HEAD, ["여신", "1,250, 30", 30], ["감사", "8,7", "7"], ["합계", "=SUM(B2:B3)", None]],
     [HEAD, ["여신", "1,250", 30], ["감사", "8", "7"], ["합계", "=SUM(B2:B3)", None]]),
    ([["직원", "참석 회차", "비고"], ["김하나", "1, 3", ""], ["박두리", "2, 5", ""]], None),  # 원래 한 칸에 두 개를 적는 표
    ([["직원", "참석 회차", "횟수"], ["김하나", "1, 2", 2], ["박두리", "3", 1]], None),  # 우연히 같은 값
    ([["직원", "참석 회차", "횟수"], ["김하나", "1, 2", 2]], None),  # 한 줄로는 모른다
    ([HEAD, ["여신", "30, 28", "25"], ["수신", "25, 25", "25"]], None),  # 다른 줄 값이 섞였다
    ([HEAD, ["여신", "30, 28", "25, 25"], ["외환", "12, 10", "8, 8"]], None),
])
def test_squeezed_numbers_are_split_only_when_repeated_in_the_next_cell(rows, split):
    before = [list(row) for row in rows]
    assert split_cells(rows) == split and rows == before


async def test_write_range_sends_numbers_and_returns_squeezed_values(tmp_path):
    folders = {"excel": replace(folder(tmp_path), cells=load_yaml("tools.yaml")["user_folders"]["excel"]["cells"])}
    echo = Echo("excel__write_range", ["path", "rows"])
    write = wrap_user_folder(echo, folders)
    result = await write.run(call("excel__write_range", {"path": "표.xlsx", "rows": [["대상", "이수"], ["30", 28]]}))
    assert result.ok and echo.seen["rows"] == [["대상", "이수"], [30, 28]] and "숫자 1개" in result.content  # 바꾼 것을 알린다
    split = await write.run(call("excel__write_range", {"path": "표.xlsx", "rows": [HEAD, ["여신", "25, 24", "24"], ["감사", "8, 7", "7"]]}))
    assert split.ok and echo.seen["rows"] == [HEAD, ["여신", 25, 24], ["감사", 8, 7]] and "'25, 24'" in split.content  # 나눈 것도 알린다
    refused = await write.run(call("excel__write_range", {"path": "표.xlsx", "rows": [HEAD, ["여신", "9, 8", None]]}))
    assert not refused.ok and "9, 8" in refused.content and echo.seen["rows"][1] == ["여신", 25, 24]  # 서버에 가지 않는다


async def test_table_sent_again_unchanged_is_written_as_is(tmp_path):
    """원래 한 칸에 '1, 3' 을 적는 표도 있다. 한 번 되묻고, 그대로 다시 보내면 그대로 쓴다."""
    folders = {"excel": replace(folder(tmp_path), cells=load_yaml("tools.yaml")["user_folders"]["excel"]["cells"])}
    echo = Echo("excel__write_range", ["path", "rows"])
    write = wrap_user_folder(echo, folders)
    lists = [["직원", "참석 회차", "비고"], ["김하나", "1, 3", None], ["박두리", "2, 5", None]]
    again = [["직원", "참석 회차", "비고"], ["김하나", "1, 3", ""], ["박두리", "2, 5", ""]]
    asked = await write.run(call("excel__write_range", {"path": "표.xlsx", "rows": lists}))
    assert not asked.ok and "'1, 3'" in asked.content and echo.seen is None
    other = await write.run(replace(call("excel__write_range", {"path": "표.xlsx", "rows": lists}), session_id="다른 대화"))
    assert not other.ok and echo.seen is None  # 다른 대화에서 온 같은 표는 따로 묻는다
    assert (await write.run(call("excel__write_range", {"path": "표.xlsx", "rows": again}))).ok and echo.seen["rows"] == again
    assert not (await write.run(call("excel__write_range", {"path": "표.xlsx", "rows": lists}))).ok  # 다음 표는 다시 묻는다


async def test_folder_tools_run_in_order(tmp_path):
    """한 답에서 함께 부른 도구는 동시에 돈다: 파일 만들기는 먼저 끝내고, 문서함 저장은 쓰기가 끝난 다음 차례로 미룬다."""
    folders = {"excel": replace(folder(tmp_path), alone=tuple(load_yaml("tools.yaml")["user_folders"]["excel"]["alone"]))}
    names = ("excel__create_workbook", "excel__write_range", "excel__format_range", "fetch__fetch")
    tools = tool_registry([*(wrap_user_folder(Echo(n, ["path"]), folders) for n in names), SaveFileTool(folders, None, 1)])
    guard = ToolOrderMiddleware(tools)

    async def kept(*called):
        calls = [{"name": name, "args": {}, "id": str(i)} for i, name in enumerate(called)]

        async def model(_):
            return ModelResponse(result=[AIMessage("만들게요", tool_calls=calls, additional_kwargs={"tool_calls": ["원본"]})])

        message = (await guard.awrap_model_call(None, model)).result[0]
        assert message.text == "만들게요"
        assert len(message.tool_calls) == len(calls) or not message.additional_kwargs  # 뺀 호출이 원본에 남지 않는다
        return [c["name"].split("__")[-1] for c in message.tool_calls]

    create, write, style, fetch = names
    assert await kept(create, write, style) == ["create_workbook"]
    assert await kept(write, style) == ["write_range", "format_range"]  # 이미 있는 파일에는 함께 써도 된다
    assert await kept(write, style, "save_file_to_documents") == ["write_range", "format_range"]
    assert await kept(write, create, style) == ["write_range"]
    assert await kept("save_file_to_documents") == ["save_file_to_documents"]
    assert await kept(create, fetch, write, "unknown") == ["create_workbook", "fetch", "unknown"]  # 상관없는 도구는 그대로


@pytest.mark.parametrize(("args", "area"), [
    ({"at": "B2", "rows": [[1, 2], [3]]}, "B2:C3"),
    ({"at": "D1", "range": "A1:B3"}, "D1:E3"),
    ({"at": "D1", "range": "A1:B3", "transpose": True}, "D1:F2"),
    ({"axis": "rows", "start": 3, "count": 2}, "3:4"),
    ({"axis": "columns", "start": 27}, "AA:AA"),
    ({"range": "A1:B2"}, "A1:B2"),
    ({}, None),  # 시트 지우기: 시트 전체
])
def test_target_range_is_where_values_change(args, area):
    assert target_range(args) == area


async def test_preview_reads_current_values_from_own_folder_only(tmp_path):
    seen = []

    class Server:
        reply = McpReply(True, "", {"range": "B2:C2", "values": [["가", 1000]], "next_range": "B3:C9"}, 0)

        async def call(self, name, arguments):
            seen.append((name, arguments))
            return self.reply

    how = load_yaml("tools.yaml")["user_folders"]["excel"]["preview"]
    folders = {"excel": replace(folder(tmp_path), preview=how)}
    write, other = Echo("excel__write_range", ["path"]), Echo("excel__format_range", ["path"])
    write.server = other.server = Server()
    args = {"path": "a.xlsx", "sheet": "S", "at": "B2", "rows": [["나", 2000]]}

    shown = await wrap_user_folder(write, folders).approval_preview(call("excel__write_range", args))
    assert seen == [("read_range", {"path": "J1003/a.xlsx", "sheet": "S", "range": "B2:C2", "max_cells": how["max_cells"]})]
    assert shown == {"title": how["title"], "items": {"S B2:C2": [["가", 1000]]}, "note": how["more_text"]}
    assert write.seen is None  # 미리보기는 쓰지 않는다

    Server.reply = McpReply(True, "", {"range": "B2:C2", "values": []}, 0)
    empty = await wrap_user_folder(write, folders).approval_preview(call("excel__write_range", args))
    assert empty["items"] == {} and empty["note"] == how["empty_text"]

    Server.reply = McpReply(True, "", {"range": "B2:C2", "values": [], "uncalculated": {"B2": "외부 참조"}}, 0)
    formula = await wrap_user_folder(write, folders).approval_preview(call("excel__write_range", args))
    assert formula["note"] == how["formula_text"]  # 수식이 있는 칸을 비었다고 하지 않는다

    assert await wrap_user_folder(other, folders).approval_preview(call("excel__format_range", args)) is None  # 값이 안 바뀐다
    with pytest.raises(ValueError):
        await wrap_user_folder(write, folders).approval_preview(call("excel__write_range", {**args, "path": "../J2000/a.xlsx"}))
    assert len(seen) == 3
