"""주민·카드·계좌번호 가리기 (2026-12-03 QA U2: 첨부 신청서 요약에 대표자 주민등록번호가 그대로 나왔다)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from contracts.permission import AuditRecord, Decision, PermissionResult, Principal, ToolCall
from harness import create_harness
from permission.audit import to_dict
from permission.pii import mask_pii, mask_tool_output
from tests.fakes import FakeRegistry, FakeTool, FixedApprover, MemoryAudit, ScriptedChecker, ScriptedLLM

USER = Principal("E1001", ("member",), {"dept_id": 10, "security_grade": 2})


@pytest.mark.parametrize("text, masked", [
    ("대표자 주민등록번호: 900101-1234567", "대표자 주민등록번호: 900101-1******"),
    ("주민번호 9001011234567입니다", "주민번호 900101-1******입니다"),
    ("외국인등록번호 850315-5123456", "외국인등록번호 850315-5******"),
    ("카드 1234-5678-9012-3456 결제", "카드 1234-****-****-3456 결제"),
    ("카드 4111111111111111", "카드 4111********1111"),
    ("입금계좌 010-123456-01-011로 보내", "입금계좌 010-******-**-011로 보내"),
    ("국민 123456-12-123456", "국민 123***-**-***456"),
    ("계좌번호: 12345678901234", "계좌번호: 123********234"),
])
def test_identifiers_are_masked(text, masked):
    assert mask_pii(text) == masked


@pytest.mark.parametrize("text", [
    "연락처 010-1234-5678, 02-123-4567",          # 전화번호
    "사업자등록번호 123-45-67890",                  # 사업자등록번호
    "기준일 2026-11-18, L-1001, 2026-11-18T10:00",  # 날짜·대출번호
    "금액 50,000,000원, 1764720000000",              # 금액·타임스탬프
    "4111111111111112",                              # 룬 검사를 통과하지 않는 붙여 쓴 16자리
    "550e8400-e29b-41d4-a716-446655440000",
])
def test_ordinary_numbers_are_left_alone(text):
    assert mask_pii(text) == text


async def test_tool_results_are_masked_before_the_model_and_history_see_them():
    doc = json.dumps({"text": "신청인: 가상고객B\n대표자 주민등록번호: 900101-1234567\n결제계좌 010-123456-01-011"},
                     ensure_ascii=False)
    llm = ScriptedLLM([
        {"tool_calls": [{"id": "c1", "name": "parse_doc", "arguments": {"file_id": "f"}}]},
        {"content": "신청인은 가상고객B 입니다."},
    ])
    harness = create_harness(llm=llm, tools=FakeRegistry([FakeTool("parse_doc", output=doc)]),
                             checker=ScriptedChecker({}), approver=FixedApprover(True), audit=MemoryAudit(),
                             max_turns=4, check_answers=False)
    result = await harness.run("첨부 요약해 줘", USER, "s")
    seen = "\n".join(m.content for m in llm.calls[1][0])
    assert "1234567" not in seen and "900101-1******" in seen and "010-******-**-011" in seen
    assert all("1234567" not in m.content for m in result.messages)


def test_audit_log_masks_identifiers_in_arguments():
    call = ToolCall("c1", "send_mail", {"body": "주민번호 900101-1234567 확인 바랍니다"}, USER, "s")
    record = AuditRecord(call, PermissionResult(Decision.ALLOW, "ok"), executed=True,
                         timestamp=datetime.now(timezone.utc))
    assert to_dict(record)["arguments"]["body"] == "주민번호 900101-1****** 확인 바랍니다"


# 2026-12-04 평가: 검색 점수의 소수점 뒤 16자리가 카드번호(룬 검사 통과)로 가려져 검색 결과 JSON 이 깨졌다
SCORE = 0.3406370161516381


def test_long_decimal_looks_like_a_card_number_to_the_plain_text_rule():
    raw = json.dumps({"score": SCORE})
    assert mask_pii(raw) != raw   # 이 때문에 툴 결과는 mask_tool_output 으로 가린다


def test_tool_output_json_keeps_numbers_and_masks_strings():
    raw = json.dumps({"matches": [{"chunk_id": "736", "preview": "주민등록번호 900101-1234567 확인", "score": SCORE}]},
                     ensure_ascii=False)
    out = json.loads(mask_tool_output(raw))
    assert out["matches"][0]["score"] == SCORE
    assert out["matches"][0]["chunk_id"] == "736"
    assert out["matches"][0]["preview"] == "주민등록번호 900101-1****** 확인"


def test_tool_output_masks_identifiers_given_as_integers():
    out = json.loads(mask_tool_output(json.dumps({"card": 4111111111111111, "count": 12, "ok": True})))
    assert out == {"card": "4111********1111", "count": 12, "ok": True}


@pytest.mark.parametrize("text", ["주민번호 900101-1234567 입니다", "{주민번호 900101-1234567", "[] 900101-1234567"])
def test_tool_output_that_is_not_json_is_masked_as_text(text):
    assert mask_tool_output(text) == mask_pii(text)


async def test_search_result_scores_survive_masking_in_the_harness():
    payload = json.dumps({"query": "q", "matches": [{"chunk_id": "1", "title": "규정", "preview": "본문",
                                                      "score": SCORE}]}, ensure_ascii=False)
    llm = ScriptedLLM([
        {"tool_calls": [{"id": "c1", "name": "search_doc", "arguments": {"query": "q"}}]},
        {"content": "답"},
    ])
    harness = create_harness(llm=llm, tools=FakeRegistry([FakeTool("search_doc", output=payload)]),
                             checker=ScriptedChecker({}), approver=FixedApprover(True), audit=MemoryAudit(),
                             max_turns=4, check_answers=False)
    result = await harness.run("규정 찾아 줘", USER, "s")
    tool_msg = next(m for m in result.messages if m.role == "tool")
    assert json.loads(tool_msg.content)["matches"][0]["score"] == SCORE
