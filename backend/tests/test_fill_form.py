"""회사 양식을 대화로 채우기: 빈칸만 바뀌는지, 지어낸 값이 걸러지는지, 확인·모름이 문서에 어떻게 적히는지, 본인만 여는지."""

import base64
import json
from datetime import date
from io import BytesIO
from types import SimpleNamespace

import pytest
from docx import Document
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from openpyxl import Workbook

from app.main import app
from app.routers.auth import current_user
from app.routers.documents import get_form_fills
from app.routers.screen_roles import enforce_screen
from app.services.documents import DocumentStore
from app.services.file_forms import fill_file, load_file_forms, open_form
from app.services.form_dialogue import known_numbers, right_weekday, to_ask
from app.services.form_fills import UNKNOWN_TEXT, FormFills
from core.config import DEFAULT_CONFIG_DIR, config_path
from core.middleware.tool_reply import ToolReplyMiddleware
from core.tools.fill_form import FillFormTool
from core.tools.registry import earlier_words
from db.models import User
from permission.contracts import Principal, ToolCall
from tests.fakes import call_tool, scripted

TODAY = date(2026, 12, 23)
SETTINGS = {"timeout_seconds": 90, "questions_at_once": 3, "extra_rows": 2, "earlier_messages": 5, "message_chars": 3000,
            "record_prompt": "{today} {title} {blanks} {filled}", "question_prompt": "묻는다"}


def write_form(folder, name, fields, build, rows=None):
    build(folder / name)
    (folder / f"{name}.json").write_text(json.dumps(
        {"id": name.split(".")[0], "title": "출장 보고서", "file": name, "fields": fields, "rows": rows or {}},
        ensure_ascii=False), encoding="utf-8")


def trip_docx(path):
    doc = Document()
    doc.add_paragraph("출장지 :        (확인)")
    doc.add_paragraph("작성일 : 2026년   월   일")
    table = doc.add_table(rows=3, cols=2)
    table.cell(0, 0).text = "내용"
    table.cell(1, 0).text, table.cell(2, 0).text = "동행", "동행"
    doc.save(path)


TRIP = [
    {"name": "출장지", "hint": "다녀온 곳", "at": {"paragraph": 0}, "find": ":( +)\\(", "pad": True},
    {"name": "작성일", "hint": "예: 2026년 0월 0일", "at": {"paragraph": 1}, "find": "(2026년 *월 *일)"},
    {"name": "내용", "hint": "한 일", "at": {"cell": [0, 0, 1]}, "max_chars": 200},
    {"name": "동행1.성명", "hint": "이름", "at": {"cell": [0, 1, 1]}},
    {"name": "동행2.성명", "hint": "이름", "at": {"cell": [0, 2, 1]}},
]


@pytest.fixture
def forms(tmp_path):
    write_form(tmp_path, "trip.docx", TRIP, trip_docx, {"동행": {"hint": "같이 간 사람", "columns": {"성명": "이름"}, "count": 2}})
    return load_file_forms(tmp_path)


def record(*cells, blank=(), unknown=(), right=()):
    return call_tool("record", {"적을 칸": [dict(zip(("칸", "말", "값", "짐작"), cell, strict=False)) for cell in cells],
                                "비울 칸": list(blank), "모르는 칸": list(unknown), "맞다고 한 칸": list(right)}, "r")


def questions(*texts):
    return call_tool("ask", {str(number): text for number, text in enumerate(texts, 1)}, "q")


def fills(tmp_path, forms, *replies):
    model = scripted(*replies)
    return FormFills(DocumentStore(tmp_path / "documents.sqlite3"), forms, SETTINGS, lambda: model, lambda: TODAY)


async def saved_text(service, document_id, owner="H1002"):
    record_ = await service.documents.get(owner, document_id)
    doc = Document(BytesIO(base64.b64decode(record_["file"]["base64"])))
    return [p.text for p in doc.paragraphs], [row.cells[1].text for row in doc.tables[0].rows]


def test_every_profile_form_fills_only_its_blanks():
    """은행 프로필의 양식 전부: 자리를 찾고, 넣은 글이 그 칸에 들어간다."""
    found = load_file_forms(DEFAULT_CONFIG_DIR / "profiles" / "bank" / "file_forms")
    assert found
    for form in found.values():
        values = {blank.name: blank.choices[0] if blank.choices else f"값{number}" for number, blank in enumerate(form.blanks)}
        source = open_form(form, fill_file(form, values))
        for blank in form.blanks:
            assert ("☑" if blank.choices else values[blank.name]) in source.text(blank.at), (form.form_id, blank.name)
        assert to_ask(form, {})


def test_wrong_place_is_refused_when_loading(tmp_path):
    write_form(tmp_path, "trip.docx", [TRIP[0] | {"at": {"paragraph": 1}}], trip_docx)
    with pytest.raises(ValueError, match="출장지"):
        load_file_forms(tmp_path)


def test_sheet_values_keep_numbers_and_never_become_formulas(tmp_path):
    def build(path):
        book = Workbook()
        book.active.title = "표"
        book.active["A1"] = "____년 점검"
        book.save(path)

    write_form(tmp_path, "sheet.xlsx", [
        {"name": "해", "hint": "연도", "at": {"sheet": "표", "cell": "A1"}, "find": "^(____)"},
        {"name": "수", "hint": "개수", "at": {"sheet": "표", "cell": "B1"}},
        {"name": "비고", "hint": "덧붙일 말", "at": {"sheet": "표", "cell": "C1"}, "optional": True}], build)
    form = load_file_forms(tmp_path)["sheet"]
    sheet = open_form(form, fill_file(form, {"해": "2026", "수": "7", "비고": "=1+1"})).book["표"]
    assert (sheet["A1"].value, sheet["B1"].value) == ("2026년 점검", 7)
    assert (sheet["C1"].value, sheet["C1"].data_type) == ("=1+1", "s")


def test_dates_and_numbers_follow_the_calendar():
    assert right_weekday("2026. 12. 14.(화)") == "2026. 12. 14.(월)"
    assert {"21", "14", "3"} <= known_numbers(["그저께 오후 2시에 셋이 갔어"], TODAY)


async def test_fills_what_was_said_and_asks_the_rest(tmp_path, forms):
    service = fills(
        tmp_path, forms,
        record(("출장지", "출장지는 부산", "부산"), ("작성일", "출장지는 부산", "2026년 12월 22일"),
               ("동행1.성명", "정하율이랑 같이", "하율"), ("동행2.성명", "김철수와 함께", "김철수")),
        questions("출장에서 무슨 일을 하셨나요?"))
    report = await service.say("H1002", "s1", "trip", "출장지는 부산이야. 정하율이랑 같이")
    cells, view = report.fill["cells"], report.view
    assert cells["출장지"]["status"] == "filled"
    assert "동행2.성명" not in cells  # 하지 않은 말을 근거로 댄 값은 버린다
    assert {check["name"] for check in view["checks"]} == {"작성일", "동행1.성명"}  # 말하지 않은 날짜, 잘린 이름
    assert view["questions"] == [{"cells": ["내용"], "text": "출장에서 무슨 일을 하셨나요?"}]
    paragraphs, table = await saved_text(service, view["document_id"])
    assert paragraphs[0].split() == ["출장지", ":", "부산", "(확인)"]
    assert paragraphs[1] == f"작성일 : {UNKNOWN_TEXT}"  # 확인받기 전 값은 문서에 적지 않는다
    assert table == ["", UNKNOWN_TEXT, ""]

    view = await service.answer("H1002", view["document_id"], ["작성일"], "right")
    view = await service.answer("H1002", view["document_id"], ["동행1.성명"], "wrong")
    view = await service.answer("H1002", view["document_id"], ["내용"], "unknown")
    assert not view["checks"]
    paragraphs, table = await saved_text(service, view["document_id"])
    assert paragraphs[1] == "작성일 : 2026년 12월 22일"
    assert table == [UNKNOWN_TEXT, "", ""]
    assert len(await service.documents.list("H1002")) == 1  # 문서는 하나만 만들고 고쳐 쓴다


async def test_named_unknown_clears_a_value_but_rest_unknown_does_not(tmp_path, forms):
    service = fills(tmp_path, forms,
                    record(("출장지", "부산 갔어", "부산"), ("작성일", "그저께 다녀왔어", "2026년 12월 21일")), questions("무엇을?", "누구와?"),
                    record(unknown=["출장지", "작성일"]), questions("무엇을?", "누구와?"))
    await service.say("H1002", "s1", "trip", "부산 갔어. 그저께 다녀왔어")
    report = await service.say("H1002", "s1", "trip", "작성일은 잘 모르겠어")
    assert report.fill["cells"]["작성일"] == {"value": "", "heard": "작성일은 잘 모르겠어", "status": "unknown", "why": []}
    assert report.fill["cells"]["출장지"]["value"] == "부산"


async def test_too_many_people_and_repeated_call(tmp_path, forms):
    people = ("가온", "나래", "다솜")
    service = fills(tmp_path, forms,
                    record(*((f"동행{n}.성명", "가온, 나래, 다솜이 같이", name) for n, name in enumerate(people, 1))),
                    questions("어디로?", "언제?", "무엇을?"))
    first = await service.say("H1002", "s1", "trip", "가온, 나래, 다솜이 같이 갔어")
    assert first.view["overflow"] == ["다솜"]
    again = await service.say("H1002", "s1", "trip", "가온, 나래, 다솜이 같이 갔어")  # 모델을 또 부르면 가짜 모델이 끝나 실패한다
    assert again.fill["document_id"] == first.fill["document_id"]


async def test_earlier_words_are_read_once_and_checked(tmp_path, forms):
    service = fills(tmp_path, forms, record(("출장지", "부산 다녀왔어", "부산")), questions("언제?", "무엇을?", "누구와?"))
    report = await service.say("H1002", "s1", "trip", "그걸로 출장 보고서 써 줘", earlier=["부산 다녀왔어"])
    assert [check["name"] for check in report.view["checks"]] == ["출장지"]  # 양식을 부르기 전에 한 말에서 나온 값
    assert [text for who, text in report.fill["talk"] if who == "직원"] == ["부산 다녀왔어", "그걸로 출장 보고서 써 줘"]

    talk = [HumanMessage("부산 다녀왔어"), AIMessage("수고하셨어요"), HumanMessage("보고서 써 줘")]
    assert earlier_words({"messages": talk}, "보고서 써 줘") == ["부산 다녀왔어"]
    assert earlier_words({"messages": [HumanMessage("부산 출장 보고서를 작성하라")]}, "보고서 써 줘") == []  # 서브에이전트에게 준 지시


async def test_tool_reads_the_employees_own_words(tmp_path, forms):
    service = fills(tmp_path, forms, record(("출장지", "부산", "부산")), questions("언제?", "무엇을?", "누구와?"),
                    record(("작성일", "작성일은 오늘", "2026년 12월 23일")), questions("무엇을?", "누구와?"))
    tool = FillFormTool(service)

    def call(form_id, **context):
        return ToolCall("c1", "fill_form", {"form_id": form_id}, Principal("H1002"), session_id="s1", run_id="r1", context=context)

    assert not (await tool.run(call("leave", question="휴가 신청서"))).ok
    assert not (await tool.run(call("trip"))).ok  # 워크플로처럼 직원의 말이 없는 실행
    result = await tool.run(call("trip", question="부산"))
    assert result.ok and result.data["fillable_form"] and result.data["file_name"] == "출장 보고서.docx"
    assert "맞는지 확인할 값 1개와 여쭤볼 것 3개를 봐 주세요" in result.content
    # 실행 번호는 대화 내내 같다 (live_runs). 그래도 다음 말은 새로 읽는다
    again = await tool.run(call("trip", question="작성일은 오늘", earlier=["부산"]))
    assert "지금까지 2칸" in again.content


async def test_only_the_owner_opens_the_form_and_words_are_escaped(tmp_path, forms, monkeypatch):
    service = fills(tmp_path, forms, record(("출장지", "<b>부산</b>", "<b>부산</b>")), questions("언제?", "무엇을?", "누구와?"))
    report = await service.say("E1001", "s1", "trip", "<b>부산</b>")
    path = f"/api/documents/{report.fill['document_id']}/form"
    monkeypatch.setitem(app.dependency_overrides, enforce_screen, lambda: None)
    monkeypatch.setitem(app.dependency_overrides, get_form_fills, lambda: service)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        monkeypatch.setitem(app.dependency_overrides, current_user, lambda: User(id=2, login_id="E1002"))
        assert (await client.get(path)).status_code == 404
        assert (await client.post(path, json={"cells": ["작성일"], "answer": "blank"})).status_code == 404
        monkeypatch.setitem(app.dependency_overrides, current_user, lambda: User(id=1, login_id="E1001"))
        state = (await client.get(path)).json()
        assert "&lt;b&gt;부산&lt;/b&gt;" in state["html"] and "<b>" not in state["html"]
        done = await client.post(path, json={"cells": ["작성일"], "answer": "blank"})
        assert done.status_code == 200 and "작성일" not in str(done.json()["questions"])
        assert (await client.post(path, json={"cells": ["작성일"], "answer": "maybe"})).status_code == 422


async def test_dates_and_people_from_the_story_are_confirmed(tmp_path, forms):
    """있었던 일 속 날짜를 '작성일'에 옮기면 확인받는다. 그 칸을 짚어 말한 값은 바로 적는다 (문단이 있는 양식)."""
    story = ("내용", "어제 부산에서 계약을 맺었어", "12월 22일 부산에서 계약을 맺었다")
    service = fills(tmp_path, forms,
                    record(story, ("작성일", "어제", "2026년 12월 22일")), questions("어디로?", "누구와?"),
                    record(story, ("작성일", "작성일은 어제", "2026년 12월 22일")), questions("어디로?", "누구와?"))
    moved = await service.say("H1002", "s1", "trip", "어제 부산에서 계약을 맺었어. 보고서 써 줘")
    assert moved.fill["cells"]["작성일"]["why"] == ["not_named"]
    named = await service.say("H1002", "s2", "trip", "어제 부산에서 계약을 맺었어. 작성일은 어제로 해 줘")
    assert named.fill["cells"]["작성일"]["status"] == "filled"


async def test_a_form_with_another_name_is_opened_only_when_asked_again(tmp_path, forms):
    service = fills(tmp_path, forms, record(("출장지", "부산", "부산")), questions("언제?", "무엇을?", "누구와?"),
                    record(("작성일", "작성일은 오늘", "2026년 12월 23일")), questions("무엇을?", "누구와?"))

    async def call(name, said, *before, earlier=()):
        return await FillFormTool(service).run(ToolCall(
            "c1", "fill_form", {"document_name": name, "form_id": "trip"}, Principal("H1002"), session_id="s1",
            context={"question": said, "earlier": list(earlier), "earlier_tools": list(before)}))

    refused = await call("2026년 4분기 전산 점검 보고서", "부산")
    assert not refused.ok and "전산 점검" in refused.content and await service.documents.list("H1002") == []
    assert (await call("부산 다녀온 보고서", "부산", "fill_form")).ok  # 같은 문서를 다르게 불렀다
    assert "지금까지 2칸" in (await call("그 보고서 작성일", "작성일은 오늘", earlier=["부산"])).content  # 채우는 중이면 묻지 않는다


def test_signature_line_keeps_its_length(monkeypatch):
    """탭으로 띄운 서명 줄: 이름을 넣은 만큼 뒤의 탭·빈칸을 줄인다. 긴 부서명은 다음 빈자리까지 줄인다."""
    monkeypatch.setenv("CONFIG_PROFILE", "bank")
    form = load_file_forms(config_path("file_forms"))["vault-inspection-result"]

    def line(**values):
        opened = open_form(form, fill_file(form, {f"반원1.{name}": value for name, value in values.items()}))
        return opened.text({"paragraph": 13})

    assert line(소속="감사부", 직="과장", 성명="박서연") == "   반원 : 소속 감사부 \t   직 과장 \t  성명 박서연 \t   (인)"
    assert line(소속="디지털 및 IT 부서", 직="과장", 성명="박서연").count("\t") == 0
    assert line(성명="박서연").startswith("   반원 : 소속\t\t\t   직\t \t  성명 박서연 \t")


async def test_tool_text_becomes_the_answer_without_the_model():
    """답할 글을 정해 준 툴 하나만 불렀으면 모델을 거치지 않는다. 실패했거나 다른 툴과 함께 불렀으면 모델이 답한다."""
    guard = ToolReplyMiddleware(["fill_form", "other"])

    async def model(request):
        return "모델의 답"

    async def answer(names, **result):
        calls = [{"name": name, "args": {}, "id": name} for name in names]
        results = [ToolMessage(**({"content": "초안을 적었어요", "name": name, "tool_call_id": name, "artifact": {"answer": True}} | result))
                   for name in names]
        reply = await guard.awrap_model_call(SimpleNamespace(messages=[HumanMessage("써 줘"), AIMessage("", tool_calls=calls), *results]), model)
        return reply if isinstance(reply, str) else reply.text

    assert await answer(["fill_form"]) == "초안을 적었어요"
    assert await answer(["fill_form"], status="error") == "모델의 답"
    assert await answer(["fill_form"], artifact=None) == "모델의 답"
    assert await answer(["other", "fill_form"]) == "모델의 답"
    assert await answer(["outside"]) == "모델의 답"
