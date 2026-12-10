"""진행 이벤트 (harness/progress.py) 와 스트리밍 엔드포인트 POST /api/chat/messages/stream."""

from __future__ import annotations

import asyncio
import json

import pytest

from contracts.permission import Decision
from harness import create_harness
from harness.grounding import DEFAULT_RULES
from tests.fakes import FakeRegistry, FixedApprover, MemoryAudit, ScriptedChecker, ScriptedLLM
from tests.api.test_api import KIM as KIM_HEADERS, make, tool_call
from tests.harness.test_planner import KIM, LOANS, plan_reply, tool


@pytest.fixture(autouse=True)
def answer_log(tmp_path, monkeypatch):
    monkeypatch.setenv("ANSWER_CHECK_LOG_PATH", str(tmp_path / "answer_checks.jsonl"))


def recorder():
    events: list[dict] = []

    async def on_event(event):
        events.append(event)

    return events, on_event


def trail(events):
    """(kind, status) 순서. 화면 그래프가 지나간 길을 그리는 데 쓰는 것과 같다."""
    return [(e["kind"], e["status"]) for e in events]


def planned(script, tools, on_event, checker=None, approver=None):
    return create_harness(llm=ScriptedLLM(script), tools=FakeRegistry(tools), checker=checker or ScriptedChecker({}),
                          approver=approver or FixedApprover(True), audit=MemoryAudit(), max_turns=6,
                          lookup_rules=DEFAULT_RULES, planner=True, on_event=on_event)


async def test_planned_run_reports_plan_tools_answer_check_and_done_in_order():
    events, on_event = recorder()
    runner = planned([
        plan_reply("loans_maturing", "fill_document"),
        {"tool_calls": [{"id": "l1", "name": "loans_maturing", "arguments": {"days": 30}}]},
        {"tool_calls": [{"id": "f1", "name": "fill_document", "arguments": {"form_id": "maturity-report"}}]},
        {"content": "30일 이내 만기 대출 6건으로 정리표를 만들었습니다."},
    ], [tool("loans_maturing", LOANS), tool("fill_document", '{"created": true}', "write")], on_event)
    result = await runner.run("30일 이내 만기 대출 정리표 만들어줘", KIM, "s")

    assert result.stop_reason == "completed"
    assert trail(events) == [
        ("plan", "running"), ("plan", "done"),
        ("search", "running"), ("search", "done"),  # 조회 단계 준비 (인자 정하기)
        ("search", "running"), ("search", "done"),  # 조회 툴 실행
        ("tool", "running"), ("tool", "done"),  # 등록 단계 준비
        ("tool", "running"), ("tool", "done"),  # 등록 툴 실행
        ("answer", "running"), ("answer", "done"),
        ("check", "running"), ("check", "done"),
        ("done", "done"),
    ]
    assert all(e["type"] == "step" and e["id"] for e in events)
    assert events[1]["detail"].count("→") == 1  # 계획 요약은 툴 화면 이름만


async def test_approval_wait_is_its_own_step_and_rejection_ends_denied():
    events, on_event = recorder()
    runner = planned([
        plan_reply("loans_maturing", "fill_document"),
        {"tool_calls": [{"id": "l1", "name": "loans_maturing", "arguments": {"days": 30}}]},
        {"tool_calls": [{"id": "f1", "name": "fill_document", "arguments": {"form_id": "maturity-report"}}]},
    ], [tool("loans_maturing", LOANS), tool("fill_document", "", "write")], on_event,
        checker=ScriptedChecker({"fill_document": Decision.ASK}), approver=FixedApprover(False))
    result = await runner.run("만기 대출 정리표 만들어줘", KIM, "s")

    assert result.stop_reason == "denied"
    assert trail(events)[-5:] == [("tool", "running"), ("approval", "waiting"), ("approval", "denied"),
                                  ("tool", "denied"), ("done", "denied")]
    assert events[-3]["detail"] == "반려됨"


async def test_events_never_carry_tool_arguments_or_customer_text():
    events, on_event = recorder()
    secret = "홍길동-010-1234-5678"
    runner = planned([
        plan_reply("loans_maturing"),
        {"tool_calls": [{"id": "l1", "name": "loans_maturing", "arguments": {"days": 30, "memo": secret}}]},
        {"content": "만기 대출은 6건입니다."},
    ], [tool("loans_maturing", LOANS)], on_event)
    await runner.run(f"{secret} 고객 만기 알려줘", KIM, "s")

    text = json.dumps(events, ensure_ascii=False)
    assert secret not in text and "홍*동" not in text and "memo" not in text
    assert {k for e in events for k in e} == {"type", "id", "kind", "label", "status", "detail"}


async def test_without_callback_the_run_is_unchanged():
    runner = planned([plan_reply("loans_maturing"),
                      {"tool_calls": [{"id": "l1", "name": "loans_maturing", "arguments": {"days": 30}}]},
                      {"content": "만기 대출은 6건입니다."}], [tool("loans_maturing", LOANS)], None)
    assert not runner.progress.enabled
    assert (await runner.run("만기 대출 몇 건이야?", KIM, "s")).stop_reason == "completed"


async def test_broken_callback_does_not_stop_the_run():
    async def broken(event):
        raise RuntimeError("화면 연결 끊김")

    runner = planned([plan_reply("loans_maturing"),
                      {"tool_calls": [{"id": "l1", "name": "loans_maturing", "arguments": {"days": 30}}]},
                      {"content": "만기 대출은 6건입니다."}], [tool("loans_maturing", LOANS)], broken)
    assert (await runner.run("만기 대출 몇 건이야?", KIM, "s")).stop_reason == "completed"


# ── 스트리밍 엔드포인트 ──────────────────────────────────────

async def read_stream(response) -> list[dict]:
    events = []
    async for line in response.aiter_lines():
        if line.startswith("data: "):
            events.append(json.loads(line[6:]))
    return events


async def test_stream_sends_start_steps_and_the_same_result_as_post(tmp_path):
    client, _ = make([tool_call("a1", "add", a=1, b=2), {"content": "3입니다."}], tmp_path)
    async with client.stream("POST", "/api/chat/messages/stream", json={"content": "1 더하기 2"},
                             headers=KIM_HEADERS) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        events = await read_stream(response)

    assert events[0]["type"] == "start" and events[0]["session_id"]
    result = events[-1]
    assert result["type"] == "result" and result["message"] == "3입니다."
    assert result["session_id"] == events[0]["session_id"] and result["tool_events"][0]["display_name"] == "합계 계산"
    steps = [e for e in events if e["type"] == "step"]
    assert trail(steps) == [("search", "running"), ("search", "done"), ("done", "done")]
    assert steps[0]["label"] == "합계 계산"


async def test_stream_includes_approval_wait_before_the_result(tmp_path):
    # httpx 테스트 전송은 응답을 다 모은 뒤 돌려주므로, 중간 도착은 브라우저에서 확인하고 여기서는 순서만 본다
    client, _ = make([tool_call("m1", "send_email", to="a@b.c"), {"content": "끝"}], tmp_path)

    async def chat():
        async with client.stream("POST", "/api/chat/messages/stream", json={"content": "메일 보내"},
                                 headers=KIM_HEADERS) as response:
            return await read_stream(response)

    task = asyncio.create_task(chat())
    for _ in range(200):  # 승인 대기에 들어갈 때까지
        if (await client.get("/api/approvals", headers=KIM_HEADERS)).json():
            break
        await asyncio.sleep(0.01)
    assert (await client.post("/api/approvals/m1", json={"approved": True}, headers=KIM_HEADERS)).status_code == 204
    events = await task

    assert events[-1]["type"] == "result" and events[-1]["stop_reason"] == "completed"
    steps = [e for e in events if e["type"] == "step"]
    assert trail(steps) == [("tool", "running"), ("approval", "waiting"), ("approval", "done"),
                            ("tool", "running"), ("tool", "done"), ("done", "done")]
    assert "a@b.c" not in json.dumps(steps)


async def test_stream_checks_session_owner_before_opening(tmp_path):
    client, _ = make([{"content": "hi"}], tmp_path)
    sid = (await client.post("/api/chat/messages", json={"content": "x"}, headers=KIM_HEADERS)).json()["session_id"]
    r = await client.post("/api/chat/messages/stream", json={"content": "x", "session_id": sid},
                          headers={"X-User-Id": "park"})
    assert r.status_code == 404
    assert (await client.post("/api/chat/messages/stream", json={"content": "x"})).status_code == 401


async def test_stream_reports_llm_outage_as_error_event(tmp_path):
    from openai import APIConnectionError
    import httpx

    client, svc = make([], tmp_path)

    async def down(messages, tools):
        raise APIConnectionError(request=httpx.Request("POST", "http://llm"))

    svc.llm.chat = down
    async with client.stream("POST", "/api/chat/messages/stream", json={"content": "x"},
                             headers=KIM_HEADERS) as response:
        events = await read_stream(response)
    assert events[-1] == {"type": "error", "status": 502, "message": "LLM 서버 응답이 없습니다. 잠시 후 다시 시도해 주세요."}
