"""채팅 그래프에 첨부 읽기 도구를 붙이는 규칙 (agent_execution.with_attachment_reader)."""

from app.services.agent_execution import with_attachment_reader
from core.tools.attachment import ATTACHMENT_SPEC
from core.tools.table_query import TABLE_QUERY_SPEC

READER = ATTACHMENT_SPEC.name
TABLE = TABLE_QUERY_SPEC.name


def test_adds_reader_when_agent_lacks_it():
    spec = {"name": "규정 안내", "tools": ["search_doc", "get_doc_chunk"]}
    out = with_attachment_reader(spec, {"search_doc": 1, "get_doc_chunk": 1, READER: 1})
    assert out["tools"] == ["search_doc", "get_doc_chunk", READER]
    assert spec["tools"] == ["search_doc", "get_doc_chunk"]  # 저장된 spec 은 그대로


def test_keeps_spec_when_reader_already_chosen():
    spec = {"tools": [READER, "search_doc"]}
    assert with_attachment_reader(spec, {READER: 1, "search_doc": 1}) is spec


def test_keeps_spec_when_server_has_no_reader():
    spec = {"tools": ["search_doc"]}
    assert with_attachment_reader(spec, {"search_doc": 1}) is spec


def test_adds_table_query_next_to_reader():
    tools = {READER: 1, TABLE: 1, "search_doc": 1}
    assert with_attachment_reader({"tools": ["search_doc"]}, tools)["tools"] == ["search_doc", READER, TABLE]
    assert with_attachment_reader({"tools": [READER]}, tools)["tools"] == [READER, TABLE]


def test_agent_without_tools():
    assert with_attachment_reader({"name": "빈 에이전트"}, {READER: 1})["tools"] == [READER]


def test_attachment_listing_tells_agent_how_to_read():
    import json
    from app.services.uploads import ATTACHMENT_MARKER, attachment_context, split_attachment_context

    files = [{"file_id": "7", "filename": "보고서.hwpx"}]
    message = attachment_context("요약해 줘", files)
    assert READER in message.partition(ATTACHMENT_MARKER)[2]  # 읽는 도구 이름은 도구 정의에서 온다
    assert split_attachment_context(message) == ("요약해 줘", files)
    # 안내 줄이 없던 예전 대화도 화면에는 그대로 보인다
    worded = "요약해 줘" + ATTACHMENT_MARKER + "(안내 문구가 달랐던 때)\n" + json.dumps(files, ensure_ascii=False)
    assert split_attachment_context(worded) == ("요약해 줘", files)
    old = "요약해 줘" + ATTACHMENT_MARKER + json.dumps(files, ensure_ascii=False)
    assert split_attachment_context(old) == ("요약해 줘", files)
