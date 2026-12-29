"""문서로 저장(save_document): 자유 형식의 글이 문서함에 들어가고 DOCX 로 받을 수 있는지."""

from io import BytesIO

from docx import Document
from langchain.messages import HumanMessage, ToolMessage

from app.services.document_render import render_docx
from app.services.documents import DocumentStore
from core.tools.registry import earlier_tools
from core.tools.save_document import SaveDocumentTool, text_blocks, wrong_totals
from permission.contracts import Principal, ToolCall

BODY = """# 11월 민원 요약

모두 **32건**이에요.
지난달보다 늘었어요.

## 유형별
| 유형 | 건수 |
|---|---:|
| 창구 | 12 |
| 앱 |
- 대기 시간
- 이체 오류
"""


def test_text_becomes_document_blocks():
    assert text_blocks(BODY, "11월 민원 요약") == [  # 본문 첫 줄에 또 적은 제목은 뺀다
        {"type": "paragraph", "text": "모두 32건이에요.\n지난달보다 늘었어요."},
        {"type": "heading", "level": 2, "text": "유형별"},
        {"type": "table", "columns": ["유형", "건수"], "rows": [["창구", "12"], ["앱", ""]]},
        {"type": "list", "items": ["대기 시간", "이체 오류"]},
    ]
    assert text_blocks("- 하나\n\n- 둘\n값 | 뜻") == [
        {"type": "list", "items": ["하나"]}, {"type": "list", "items": ["둘"]}, {"type": "paragraph", "text": "값 | 뜻"}]
    # 모델이 제목 줄 밑의 |---|---| 를 빼먹어도 표다
    assert text_blocks("| 유형 | 건수 |\n| 창구 | 12 |\n\n| 한 줄뿐 | 글 |\n가 | 나") == [
        {"type": "table", "columns": ["유형", "건수"], "rows": [["창구", "12"]]}, {"type": "paragraph", "text": "| 한 줄뿐 | 글 |\n가 | 나"}]


async def test_saved_text_goes_to_the_owners_documents(tmp_path):
    store = DocumentStore(tmp_path / "documents.sqlite3")
    tool = SaveDocumentTool(store, 1000)

    async def save(**args):
        return await tool.run(ToolCall("c", "save_document", args, Principal("E1001"), "s"))

    made = await save(title="11월 민원 요약", body=BODY)
    assert made.ok and made.data["document_title"] == "11월 민원 요약"
    record = await store.get("E1001", made.data["document_id"])
    assert (record["kind"], record["has_customer_info"]) == ("document", False)
    assert await store.get("E1002", made.data["document_id"]) is None
    document = Document(BytesIO(render_docx(record["document"])))
    assert document.paragraphs[0].text == "11월 민원 요약" and document.tables[0].cell(1, 1).text == "12"

    private = await save(title="연락 기록", body="고객 연락처는 010-1234-5678 이에요.")
    assert (await store.get("E1001", private.data["document_id"]))["has_customer_info"] is True
    for wrong in ({"title": "제목만"}, {"title": "빈 글", "body": "  "}, {"title": "긴 글", "body": "가" * 1001}):
        assert not (await save(**wrong)).ok
    assert len(await store.list("E1001")) == 2


async def test_text_is_not_saved_in_place_of_a_file_just_made(tmp_path):
    store = DocumentStore(tmp_path / "documents.sqlite3")
    tool = SaveDocumentTool(store, 1000, lambda name: name == "excel__create_workbook")

    async def save(*before: str):
        return await tool.run(ToolCall("c", "save_document", {"title": "품목", "body": "의자 1500"}, Principal("G1002", {}), "s",
                                       context={"earlier_tools": list(before)}))

    asked = await save("excel__create_workbook", "excel__read_range")
    assert not asked.ok and "save_file_to_documents" in asked.content and await store.list("G1002") == []
    assert (await save("excel__create_workbook", "save_document")).ok  # 되물은 뒤 다시 부르면 저장한다
    assert (await save("excel__create_workbook", "save_file_to_documents")).ok  # 파일을 저장했으면 묻지 않는다
    assert (await save("excel__read_range")).ok  # 있던 파일을 읽고 요약한 글


def test_tools_called_before_the_last_question_are_left_out():
    done = [ToolMessage("ok", tool_call_id=str(i), name=name) for i, name in enumerate(("excel__create_workbook", "excel__read_range"))]
    assert earlier_tools({"messages": [HumanMessage("엑셀 만들어"), done[0], HumanMessage("읽어 줘"), done[1]]}) == ["excel__read_range"]
    assert earlier_tools({"messages": []}) == []


def test_wrong_totals_are_found_only_where_numbers_should_add_up():
    def wrong(*lines: str):
        head, *rows = lines
        return wrong_totals(text_blocks("\n".join([head, "|" + "-|" * head.count(" "), *rows])))

    assert wrong("구분 | 대수 | 정상", "PC | 420 | 398", "프린터 | 86대 | 81", "합계 | 506 | 608") == [
        "'정상'의 합계는 479인데 608(으)로 적혀 있습니다"]
    assert wrong("지점 | 10월 | 11월 | 합계", "강남 | 120 | 135 | 255", "종로 | 98 | 101 | 299") == [
        "'종로'의 합계는 199인데 299(으)로 적혀 있습니다"]
    assert not wrong("계좌 | 금액 | 평균", "가 | 1,300 | 10", "나 | 200 | 20", "합계 | 1,500 | 15")
    assert not wrong("점 | 억 | 비율 | 비고", "가 | 1.3 | 40% | 신규", "나 | 2.3 | 60% | ", "합계 | 3.7 | 100% | ")  # 반올림
    assert not wrong("점 | 값", "가 | 1", "소계 | 1", "나 | 2", "합계 | 3")


async def test_wrong_total_is_sent_back_once_then_saved_with_a_warning(tmp_path):
    store = DocumentStore(tmp_path / "documents.sqlite3")
    body = "| 구분 | 대수 |\n|---|---|\n| PC | 398 |\n| 프린터 | 81 |\n| 합계 | 608 |"

    async def save(*before: str):
        return await SaveDocumentTool(store, 1000).run(
            ToolCall("c", "save_document", {"title": "점검", "body": body}, Principal("G1002"), "s", context={"earlier_tools": list(before)}))

    asked = await save()
    assert not asked.ok and "479" in asked.content and await store.list("G1002") == []
    saved = await save("save_document")  # 직원이 준 값일 수도 있어 막지는 않는다
    assert saved.ok and "479" in saved.content
