"""개발자 모드 워크플로 실행기 (harness/workflow_runner.py)."""

from __future__ import annotations

import json

import pytest

from contracts.harness import ToolSpec
from contracts.permission import Principal
from harness import create_harness
from harness.workflow_runner import WorkflowError, WorkflowRunner, check_inputs
from tests.fakes import FakeRegistry, FakeTool, FixedApprover, MemoryAudit, ScriptedChecker, ScriptedLLM

KIM = Principal("E1001", ("member",), {"dept_id": 1, "security_grade": 3})
SEARCH = json.dumps({"matches": [{"title": "여비 규정", "preview": "출장비는 1일 5만원"}]}, ensure_ascii=False)


def node(nid, kind, **data):
    return {"id": nid, "position": {"x": 0, "y": 0}, "data": {"kind": kind, "name": data.pop("name", kind), **data}}


def edge(source, target, handle="out", target_handle="in"):
    return {"source": source, "target": target, "sourceHandle": handle, "targetHandle": target_handle}


def search_tool():
    tool = FakeTool("search_doc", SEARCH, display_name="사내 문서 검색")
    tool.spec = ToolSpec(name="search_doc", description="검색", display_name="사내 문서 검색", effect="read",
                         parameters={"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]})
    return tool


def build(script, tools, *, checker=None, approver=None):
    events: list[dict] = []

    async def on_event(event):
        events.append(event)

    llm, registry, audit = ScriptedLLM(script), FakeRegistry(tools), MemoryAudit()
    approver = approver or FixedApprover(True)
    runner = WorkflowRunner(llm=llm, tools=registry, executor=None, approver=approver, audit=audit,
                            max_turns=4, on_event=on_event)
    runner.executor = create_harness(llm=llm, tools=registry, checker=checker or ScriptedChecker({}),
                                     approver=approver, audit=audit, max_turns=4, on_event=runner.tool_progress)
    return runner, events, llm, audit


def trail(events):
    return [(e["node_id"], e["status"]) for e in events]


async def test_chain_runs_in_order_and_passes_results_forward():
    graph = {"nodes": [node("1", "start", variable="question"), node("3", "rag_search", query="{{question}}"),
                       node("4", "llm", prompt="규정: {{3}}\n질문: {{input}}"), node("2", "end", variable="output")],
             "edges": [edge("1", "3"), edge("3", "4"), edge("4", "2")]}
    runner, events, llm, audit = build([{"content": "출장비는 1일 5만원입니다."}], [search_tool()])

    result = await runner.run(graph, "출장비 얼마야?", KIM)

    assert result.status == "completed" and result.output == "출장비는 1일 5만원입니다."
    assert trail(events) == [("1", "running"), ("1", "done"), ("3", "running"), ("3", "done"),
                             ("4", "running"), ("4", "done"), ("2", "running"), ("2", "done")]
    prompt = llm.calls[0][0][-1].content  # 검색 결과와 시작 입력이 LLM 프롬프트에 들어갔다
    assert "출장비는 1일 5만원" in prompt and "출장비 얼마야?" in prompt
    assert [r.call.tool_name for r in audit.records] == ["search_doc"]  # 도구는 감사 기록을 남긴다
    assert audit.records[0].call.principal == KIM  # 실행한 사람의 권한으로


async def test_condition_takes_one_branch_and_skips_the_other():
    graph = {"nodes": [node("1", "start"), node("3", "condition", operator="contains", compareValue="긴급"),
                       node("4", "llm", name="긴급"), node("5", "llm", name="일반"), node("2", "end")],
             "edges": [edge("1", "3"), edge("3", "4", "true"), edge("3", "5", "false"), edge("4", "2"), edge("5", "2")]}
    runner, events, llm, _ = build([{"content": "일반 처리"}], [])

    result = await runner.run(graph, "평소 문의입니다", KIM)

    assert result.output == "일반 처리"
    assert ("4", "skipped") in trail(events) and len(llm.calls) == 1
    assert next(e for e in events if e["node_id"] == "3" and e["status"] == "done")["branch"] == "false"


@pytest.mark.parametrize("payload, status, branch", [
    ('{"total":7}', "completed", "true"),
    ('{"total":3}', "completed", "false"),
    ('{"total":"7"}', "error", None),
    ('{"items":[]}', "error", None),
    ('{"total":7', "error", None),
])
async def test_output_field_numeric_mapping(payload, status, branch):
    graph = {"nodes": [node("1", "start"), node("3", "condition", expression="{{last.total}}",
                            operator=">=", compareValue="5"), node("2", "end")],
             "edges": [edge("1", "3"), edge("3", "2", "true"), edge("3", "2", "false")]}
    runner, events, llm, _ = build([], [])
    result = await runner.run(graph, payload, KIM)
    assert result.status == status and not llm.calls
    assert next(event for event in events if event["node_id"] == "3" and event["status"] != "running").get("branch") == branch


async def test_tool_argument_mapping_uses_typed_fields_without_a_model_call():
    graph = {"nodes": [node("1", "start"), node("3", "tool", toolName="search_doc",
                            argumentsTemplate='{"query":"{{1.items[0].title}}","limit":"{{last.total}}"}'), node("2", "end")],
             "edges": [edge("1", "3"), edge("3", "2")]}
    tool = search_tool()
    tool.spec.parameters["properties"]["limit"] = {"type": "integer"}
    runner, _, llm, audit = build([], [tool])
    result = await runner.run(graph, '{"items":[{"title":"연차 규정"}],"total":3}', KIM)
    assert result.status == "completed" and not llm.calls
    assert audit.records[0].call.arguments == {"query": "연차 규정", "limit": 3}
    result = await runner.run(graph, '{"items":[{"title":"연차 규정"}],"total":"3"}', KIM)
    assert result.status == "error" and len(audit.records) == 1 and not llm.calls


async def test_router_matches_case_text():
    graph = {"nodes": [node("1", "start"), node("3", "router", case1="금리", case2="환율"),
                       node("4", "end", name="금리 끝"), node("5", "end", name="환율 끝"), node("6", "end", name="기본 끝")],
             "edges": [edge("1", "3"), edge("3", "4", "case_1"), edge("3", "5", "case_2"), edge("3", "6", "default")]}
    runner, events, _, _ = build([], [])

    result = await runner.run(graph, "오늘 환율 알려줘", KIM)

    assert result.status == "completed"
    assert ("5", "done") in trail(events) and ("4", "skipped") in trail(events)


async def test_denied_tool_stops_the_run():
    graph = {"nodes": [node("1", "start"), node("3", "rag_search"), node("2", "end")],
             "edges": [edge("1", "3"), edge("3", "2")]}
    runner, events, _, audit = build([], [search_tool()], checker=ScriptedChecker({"search_doc": "deny"}))

    result = await runner.run(graph, "규정", KIM)

    assert result.status == "denied"
    assert trail(events)[-1] == ("3", "denied") and ("2", "running") not in trail(events)
    assert audit.records[0].executed is False


async def test_rejected_human_approval_follows_rejected_path_or_stops():
    graph = {"nodes": [node("1", "start"), node("3", "human_approval", approvalMessage="보낼까요?"), node("2", "end")],
             "edges": [edge("1", "3"), edge("3", "2", "approved")]}
    approver = FixedApprover(False)
    runner, events, _, audit = build([], [], approver=approver)

    result = await runner.run(graph, "안내문", KIM)

    assert result.status == "denied"
    assert any(e["status"] == "waiting" and e.get("call_id") for e in events)  # 화면이 승인 카드를 띄울 id
    assert audit.records[0].call.tool_name == "workflow_approval" and audit.records[0].approval == "rejected"


async def test_agent_node_only_uses_connected_tools():
    graph = {"nodes": [node("1", "start"), node("3", "agent", systemPrompt="규정 담당"), node("5", "tool", toolName="search_doc"),
                       node("2", "end")],
             "edges": [edge("1", "3"), edge("3", "2"), edge("5", "3", "resource", "tool")]}
    runner, events, llm, _ = build([
        {"tool_calls": [{"id": "c1", "name": "search_doc", "arguments": {"query": "출장비"}}]},
        {"content": "1일 5만원입니다."},
    ], [search_tool(), FakeTool("send_mail")])

    result = await runner.run(graph, "출장비?", KIM)

    assert result.output == "1일 5만원입니다."
    assert [spec.name for spec in llm.calls[0][1]] == ["search_doc"]  # 연결 안 한 메일 도구는 보이지 않는다
    assert "5" not in {e["node_id"] for e in events}  # 에이전트에 붙은 도구는 실행 순서 밖


async def test_graph_without_single_start_is_rejected():
    runner, _, _, _ = build([], [])
    with pytest.raises(WorkflowError):
        await runner.run({"nodes": [node("2", "end")], "edges": []}, "x", KIM)


# ── 실패 처리 (retries · timeoutSec · onError) ─────────────

def flaky(name="lookup", effect="read", fails=1, log=None):
    """처음 fails 번 실패하고 그다음부터 성공하는 도구."""
    log = log if log is not None else []

    class Flaky(FakeTool):
        async def run(self, call):
            log.append(name)
            if len(log) <= fails:
                raise RuntimeError("일시 장애")
            return await super().run(call)

    tool = Flaky(name, "조회 결과")
    tool.spec = ToolSpec(name=name, description="조회", effect=effect)
    return tool, log


def recovering(runner):
    runner.retry_delay = 0
    return runner


async def test_read_tool_is_retried_until_it_succeeds():
    tool, log = flaky(fails=2)
    graph = {"nodes": [node("1", "start"), node("3", "tool", toolName="lookup", retries=2), node("2", "end")],
             "edges": [edge("1", "3"), edge("3", "2")]}
    runner, events, _, _ = build([], [tool])

    result = await recovering(runner).run(graph, "x", KIM)

    assert result.status == "completed" and result.output == "조회 결과" and len(log) == 3
    assert [e["detail"][:12] for e in events if e["node_id"] == "3" and "다시" in (e["detail"] or "")] == [
        "실패해 다시 시도합니다"] * 2


async def test_write_tool_is_never_retried():
    tool, log = flaky("send", effect="write", fails=1)
    graph = {"nodes": [node("1", "start"), node("3", "tool", toolName="send", retries=3), node("2", "end")],
             "edges": [edge("1", "3"), edge("3", "2")]}
    runner, _, _, _ = build([], [tool])

    result = await recovering(runner).run(graph, "x", KIM)

    assert result.status == "error" and log == ["send"]  # 메일이 두 번 나가면 안 된다


async def test_fallback_value_continues_the_run():
    tool, _ = flaky(fails=9)
    graph = {"nodes": [node("1", "start"), node("3", "tool", toolName="lookup", onError="default", fallback="조회 불가"),
                       node("2", "end")], "edges": [edge("1", "3"), edge("3", "2")]}
    runner, events, _, _ = build([], [tool])

    result = await runner.run(graph, "x", KIM)

    assert result.status == "completed" and result.output == "조회 불가"
    failed = next(e for e in events if e["node_id"] == "3" and e["status"] == "error")
    assert "대체값" in failed["detail"]


async def test_error_branch_takes_failure_path_only():
    tool, _ = flaky(fails=9)
    graph = {"nodes": [node("1", "start"), node("3", "tool", toolName="lookup", onError="branch"),
                       node("4", "end", name="정상"), node("5", "end", name="실패")],
             "edges": [edge("1", "3"), edge("3", "4"), edge("3", "5", "error")]}
    runner, events, _, _ = build([], [tool])

    result = await runner.run(graph, "x", KIM)

    assert result.status == "completed" and "일시 장애" in result.output
    assert ("4", "skipped") in trail(events) and ("5", "done") in trail(events)


async def test_success_does_not_follow_error_path():
    tool, _ = flaky(fails=0)
    graph = {"nodes": [node("1", "start"), node("3", "tool", toolName="lookup", onError="branch"),
                       node("4", "end", name="정상"), node("5", "end", name="실패")],
             "edges": [edge("1", "3"), edge("3", "4"), edge("3", "5", "error")]}
    runner, events, _, _ = build([], [tool])

    assert (await runner.run(graph, "x", KIM)).output == "조회 결과"
    assert ("5", "skipped") in trail(events)


async def test_permission_denial_is_not_recovered():
    graph = {"nodes": [node("1", "start"), node("3", "rag_search", retries=3, onError="default", fallback="몰래 계속"),
                       node("2", "end")], "edges": [edge("1", "3"), edge("3", "2")]}
    runner, _, _, _ = build([], [search_tool()], checker=ScriptedChecker({"search_doc": "deny"}))

    result = await recovering(runner).run(graph, "규정", KIM)

    assert result.status == "denied"  # 권한 거부는 대체값으로 넘어가지 않는다


async def test_slow_node_times_out():
    import asyncio

    class SlowLLM(ScriptedLLM):
        async def chat(self, messages, tools):
            await asyncio.sleep(5)

    graph = {"nodes": [node("1", "start"), node("3", "llm", timeoutSec=0.05, onError="default", fallback="늦음"),
                       node("2", "end")], "edges": [edge("1", "3"), edge("3", "2")]}
    runner, events, _, _ = build([], [])
    runner.llm = SlowLLM([])

    result = await runner.run(graph, "x", KIM)

    assert result.output == "늦음"
    assert "초 안에 끝나지 않았습니다" in next(e for e in events if e["status"] == "error")["detail"]


def test_api_schema_checks_failure_settings():
    from pydantic import ValidationError

    from routers.workflows import WorkflowGraph

    def graph(data, edges):
        return {"nodes": [node("1", "start"), node("3", "llm", **data), node("4", "end"), node("5", "end")],
                "edges": edges}
    ok = graph({"onError": "branch", "retries": 2}, [edge("1", "3"), edge("3", "4"), edge("3", "5", "error")])
    assert WorkflowGraph.model_validate(ok).nodes[1].data.retries == 2
    for bad in (graph({}, [edge("1", "3"), edge("3", "5", "error")]),  # 실패 경로는 onError=branch 일 때만
                graph({"retries": 9}, []),
                {"nodes": [node("1", "start", retries=1)], "edges": []}):  # 시작 노드에는 실패 처리 없음
        with pytest.raises(ValidationError):
            WorkflowGraph.model_validate(bad)


# ── 입력 항목 (시작 노드 inputs) ────────────────────────────

FIELDS = [{"name": "customer_id", "label": "고객번호", "type": "text", "required": True},
          {"name": "base_date", "label": "기준일", "type": "date", "required": True},
          {"name": "product", "label": "상품", "type": "select", "options": ["예금", "대출"]},
          {"name": "amount", "label": "금액", "type": "number"}]


def input_graph(prompt="{{input.customer_id}} / {{base_date}} / {{last}}"):
    return {"nodes": [node("1", "start", inputs=FIELDS), node("3", "llm", prompt=prompt), node("2", "end")],
            "edges": [edge("1", "3"), edge("3", "2")]}


async def test_input_fields_fill_templates_and_start_summary():
    runner, _, llm, _ = build([{"content": "보고서"}], [])

    result = await runner.run(input_graph(), "", KIM, inputs={"customer_id": "C-7", "base_date": "2026-12-31"})

    assert result.status == "completed"
    prompt = llm.calls[0][0][-1].content
    assert prompt.startswith("C-7 / 2026-12-31 / ")  # {{input.x}} 와 {{x}} 둘 다
    assert "고객번호: C-7" in prompt and "기준일: 2026-12-31" in prompt  # 자유 입력이 없으면 항목 요약이 {{last}}


@pytest.mark.parametrize("inputs, message", [
    ({"base_date": "2026-12-31"}, "고객번호"),
    ({"customer_id": "C", "base_date": "12/31"}, "YYYY-MM-DD"),
    ({"customer_id": "C", "base_date": "2026-12-31", "product": "펀드"}, "선택지"),
    ({"customer_id": "C", "base_date": "2026-12-31", "amount": "많이"}, "숫자"),
])
async def test_bad_inputs_are_rejected_before_anything_runs(inputs, message):
    runner, events, llm, _ = build([], [])
    with pytest.raises(WorkflowError, match=message):
        await runner.run(input_graph(), "", KIM, inputs=inputs)
    assert events == [] and llm.calls == []


def test_check_inputs_normalizes_values():
    assert check_inputs(input_graph(), {"customer_id": " C-1 ", "base_date": "2026-01-02", "amount": 3}) == {
        "customer_id": "C-1", "base_date": "2026-01-02", "product": "", "amount": "3"}


def test_api_schema_rejects_bad_input_definitions():
    from pydantic import ValidationError

    from routers.workflows import WorkflowGraph

    ok = {"nodes": [node("1", "start", inputs=FIELDS), node("2", "end")], "edges": [edge("1", "2")]}
    assert WorkflowGraph.model_validate(ok).nodes[0].data.inputs[1].type == "date"
    for fields in ([{"name": "1bad"}], [{"name": "a"}, {"name": "a"}], [{"name": "p", "type": "select"}]):
        bad = {"nodes": [node("1", "start", inputs=fields), node("2", "end")], "edges": [edge("1", "2")]}
        with pytest.raises(ValidationError):
            WorkflowGraph.model_validate(bad)
    with pytest.raises(ValidationError):  # 입력 항목은 시작 노드에만
        WorkflowGraph.model_validate({"nodes": [node("1", "start"), node("2", "end", inputs=FIELDS)], "edges": []})


# ── 실행 API (POST /api/workflows/run, SSE) ─────────────────

def api_client(script, tools, checker=None):
    import httpx
    from fastapi import FastAPI

    from permission.approval import FutureApprovalHandler
    from routers import workflows
    from routers.deps import current_user, get_services
    from services.container import AppServices

    svc = AppServices(llm=ScriptedLLM(script), tools=FakeRegistry(tools), checker=checker or ScriptedChecker({}),
                      approvals=FutureApprovalHandler(5.0), audit=MemoryAudit(), users=None)
    app = FastAPI()
    app.include_router(workflows.router)
    app.dependency_overrides[current_user] = lambda: KIM
    app.dependency_overrides[workflows.workflow_owner] = lambda: 1
    app.dependency_overrides[get_services] = lambda: svc
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def read_events(response) -> list[dict]:
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


async def test_draft_run_streams_start_steps_and_result():
    graph = {"nodes": [node("1", "start"), node("3", "llm", prompt="요약: {{input}}"), node("2", "end")],
             "edges": [edge("1", "3"), edge("3", "2")]}
    async with api_client([{"content": "요약 결과"}], []) as client:
        response = await client.post("/api/workflows/run", json={"graph": graph, "input": "긴 글"})
    events = await read_events(response)

    assert response.headers["content-type"].startswith("text/event-stream")
    assert events[0]["type"] == "start" and events[-1] == {
        "type": "result", "run_id": events[0]["run_id"], "status": "completed", "output": "요약 결과", "detail": ""}
    assert [e["node_id"] for e in events if e["type"] == "step" and e["status"] == "done"] == ["1", "3", "2"]


async def test_draft_run_passes_inputs():
    async with api_client([{"content": "ok"}], []) as client:
        response = await client.post("/api/workflows/run", json={
            "graph": input_graph(), "inputs": {"customer_id": "C-9", "base_date": "2026-12-01"}})
        missing = await client.post("/api/workflows/run", json={"graph": input_graph(), "inputs": {}})
    assert (await read_events(response))[-1]["status"] == "completed"
    last = (await read_events(missing))[-1]
    assert last["type"] == "error" and last["status"] == 422 and "고객번호" in last["message"]


async def test_draft_run_reports_unrunnable_graph_as_error_event():
    graph = {"nodes": [node("1", "start")], "edges": []}
    async with api_client([], []) as client:
        response = await client.post("/api/workflows/run", json={"graph": graph, "input": "x"})
    events = await read_events(response)

    assert events[-1]["type"] == "error" and events[-1]["status"] == 422


# ── 채팅 연결 (services/workflow_runs.py) ──────────────────



async def test_publish_makes_one_personal_agent_per_workflow(tmp_path):
    from services.workflow_runs import WORKFLOW_PROMPT, publish_agent
    from tests.api.test_api import make

    _, svc = make([], tmp_path)
    owner = Principal("kim", ("member",), {"dept_id": 1})
    graph = {"nodes": [node("1", "start"), node("3", "tool", toolName="add"), node("4", "tool", toolName="gone"),
                       node("2", "end")], "edges": []}

    first = await publish_agent(svc, owner, "wf-1", "덧셈 흐름", graph)
    again = await publish_agent(svc, owner, "wf-1", "덧셈 흐름 v2", graph)

    assert first.workflow_id == "wf-1" and first.scope == "personal" and first.system_prompt == WORKFLOW_PROMPT
    assert first.tools == ("add",)  # 등록되지 않은 도구는 빼고
    assert again.agent_id == first.agent_id and again.name == "덧셈 흐름 v2"  # 새로 만들지 않고 이름만 맞춘다
    assert len([a for a in await svc.agents.visible_to(owner) if a.workflow_id == "wf-1"]) == 1


async def test_chat_with_workflow_agent_runs_the_workflow(tmp_path, monkeypatch):
    from services import workflow_runs
    from services.workflow_runs import publish_agent
    from tests.api.test_api import KIM as KIM_HEADERS, make

    graph = {"nodes": [node("1", "start"), node("3", "tool", toolName="add"),
                       node("4", "llm", prompt="결과 {{3}} 를 한 문장으로"), node("2", "end")],
             "edges": [edge("1", "3"), edge("3", "4"), edge("4", "2")]}
    client, svc = make([tool_call_reply("add", a=3, b=4), {"content": "합은 7입니다."}], tmp_path)
    owner = Principal("kim", ("member",), {"dept_id": 1})
    agent = await publish_agent(svc, owner, "wf-1", "덧셈 흐름", graph)

    async def fake_release(workflow_id):
        return (1, graph) if workflow_id == "wf-1" else None
    monkeypatch.setattr(workflow_runs, "load_release", fake_release)

    r = await client.post("/api/chat/messages", json={"content": "3 더하기 4", "agent_id": agent.agent_id},
                          headers=KIM_HEADERS)
    body = r.json()

    assert r.status_code == 200, r.text
    assert body["message"] == "합은 7입니다." and body["stop_reason"] == "completed"
    history = (await client.get(f"/api/chat/sessions/{body['session_id']}/messages", headers=KIM_HEADERS)).json()
    assert [m["content"] for m in history] == ["3 더하기 4", "합은 7입니다."]  # 대화 기록에 남는다


async def test_chat_reports_deleted_workflow(tmp_path, monkeypatch):
    from services import workflow_runs
    from services.workflow_runs import GONE, publish_agent
    from tests.api.test_api import KIM as KIM_HEADERS, make

    client, svc = make([], tmp_path)
    agent = await publish_agent(svc, Principal("kim", ("member",), {"dept_id": 1}), "wf-x", "사라진 흐름", {"nodes": []})

    async def no_release(workflow_id):
        return None
    monkeypatch.setattr(workflow_runs, "load_release", no_release)

    r = await client.post("/api/chat/messages", json={"content": "실행", "agent_id": agent.agent_id}, headers=KIM_HEADERS)
    assert r.json()["message"] == GONE


async def test_chat_asks_for_missing_inputs_then_runs_with_earlier_message(tmp_path, monkeypatch):
    from services import workflow_runs
    from services.workflow_runs import publish_agent
    from tests.api.test_api import KIM as KIM_HEADERS, make

    graph = input_graph("{{input.customer_id}} {{input.base_date}}")
    client, svc = make([tool_call_reply("fill_inputs", customer_id="C-3", base_date=""),
                        tool_call_reply("fill_inputs", customer_id="C-3", base_date="2026-12-31"),
                        {"content": "C-3 만기 보고서"}], tmp_path)
    agent = await publish_agent(svc, Principal("kim", ("member",), {"dept_id": 1}), "wf-1", "만기 보고서", graph)

    async def fake_release(workflow_id):
        return 1, graph
    monkeypatch.setattr(workflow_runs, "load_release", fake_release)

    first = (await client.post("/api/chat/messages", json={"content": "C-3 고객 보고서", "agent_id": agent.agent_id},
                               headers=KIM_HEADERS)).json()
    assert "기준일" in first["message"] and "고객번호" not in first["message"]  # 빠진 것만 되묻는다
    second = (await client.post("/api/chat/messages", json={
        "content": "기준일은 2026-12-31", "agent_id": agent.agent_id, "session_id": first["session_id"]},
        headers=KIM_HEADERS)).json()
    assert second["message"] == "C-3 만기 보고서"
    prompt = svc.llm.calls[1][0][-1].content
    assert "[이전] C-3 고객 보고서" in prompt  # 두 번째 추출은 직전 질문도 본다
    assert svc.llm.calls[2][0][-1].content == "C-3 2026-12-31"


def tool_call_reply(name, **args):
    return {"tool_calls": [{"id": "a1", "name": name, "arguments": args}]}


# ── 결재선 역할 (조회·작성·검증·실행) ─────────────────────────

from pathlib import Path as _Path

from harness.workflow_runner import role_problem
from permission import create_checker
from permission.policy import load_policy

POLICY = _Path(__file__).parents[2] / "config/permissions.yaml"
NOTICE = "send_maturity_notice"


def policy_checker():
    rules, default = load_policy(POLICY)
    return create_checker(rules=rules, default=default)


def effect_tool(name, effect, output="ok"):
    tool = FakeTool(name, output)
    tool.spec = ToolSpec(name=name, description=name, display_name=name, effect=effect,
                         parameters={"type": "object", "properties": {}})
    return tool


def graded_search(doc_id="D3"):
    return effect_tool("search_doc", "read", json.dumps({"matches": [{"doc_id": doc_id, "preview": "내부 기준"}]}))


def team(*roles):
    """시작 → 역할 에이전트들 → 종료. 마지막 역할에 발송 도구, 그 앞 역할들에 문서 검색을 붙인다."""
    nodes, edges = [node("1", "start")], []
    previous = "1"
    for index, role in enumerate(roles):
        nid = str(10 + index)
        nodes.append(node(nid, "agent", role=role, name=role))
        edges.append(edge(previous, nid))
        previous = nid
    nodes += [node("2", "end"), node("8", "tool", toolName="search_doc"), node("9", "tool", toolName=NOTICE)]
    edges.append(edge(previous, "2"))
    edges += [edge("8", str(10 + i), "resource", "tool") for i in range(len(roles) - 1)]
    edges.append(edge("9", str(10 + len(roles) - 1), "resource", "tool"))
    return {"nodes": nodes, "edges": edges}


def team_runner(script, tools, *, grades=None):
    runner, events, llm, audit = build(script, tools, checker=policy_checker())

    async def doc_grades(ids):
        return {i: (grades or {}).get(i, 1) for i in ids}

    runner.executor = create_harness(llm=llm, tools=runner.tools, checker=policy_checker(), approver=runner.approver,
                                     audit=audit, max_turns=4, on_event=runner.tool_progress, doc_grades=doc_grades)
    return runner, events, audit


SEND = {"tool_calls": [{"id": "s1", "name": NOTICE, "arguments": {}}]}
SEARCH_CALL = {"tool_calls": [{"id": "q1", "name": "search_doc", "arguments": {}}]}


async def test_lookup_role_cannot_send():
    runner, _, audit = team_runner([SEND, {"content": "못 보냈습니다"}], [graded_search(), effect_tool(NOTICE, "send")])
    result = await runner.run(team("lookup"), "안내 보내", KIM)
    assert audit.records[0].result.rule_id == "role-effect" and audit.records[0].executed is False
    assert audit.records[0].call.context["agent"]["role"] == "lookup"  # 위임 체인: 어느 역할이 불렀는지
    assert result.status == "denied" and "역할" in result.detail  # 권한 거부는 실행을 멈추고 이유를 보인다


async def test_executor_without_checker_sends_after_approval():
    """검증 역할은 선택이다 (2026-12-09). 없으면 실행 역할이 상급자 승인을 거쳐 보낸다."""
    runner, _, audit = team_runner([{"content": "초안"}, SEND, {"content": "보냈습니다"}],
                                   [graded_search(), effect_tool(NOTICE, "send")])
    result = await runner.run(team("maker", "executor"), "안내 보내", KIM)
    record = audit.records[-1]
    assert result.status == "completed"
    assert (record.call.tool_name, record.result.rule_id, record.executed) == (NOTICE, "maturity-notice-confirm", True)
    assert record.call.context["envelope"]["held"] is False


async def test_checked_team_sends_after_approval():
    runner, _, audit = team_runner([{"content": "통과"}, SEND, {"content": "보냈습니다"}],
                                   [graded_search(), effect_tool(NOTICE, "send")])
    result = await runner.run(team("checker", "executor"), "안내 보내", KIM)
    record = audit.records[-1]
    assert result.status == "completed"
    assert (record.call.tool_name, record.result.rule_id, record.executed) == (NOTICE, "maturity-notice-confirm", True)
    assert record.call.context["envelope"]["held"] is False
    assert record.call.context["recipient"] == {"external": True, "clearance": 1}


async def test_internal_document_blocks_customer_send():
    script = [SEARCH_CALL, {"content": "통과"}, SEND, {"content": "끝"}]
    runner, _, audit = team_runner(script, [graded_search("D3"), effect_tool(NOTICE, "send")], grades={"D3": 3})
    await runner.run(team("checker", "executor"), "안내 보내", KIM)
    sent = [r for r in audit.records if r.call.tool_name == NOTICE]
    assert sent[0].result.rule_id == "label-external" and sent[0].executed is False
    assert sent[0].call.context["envelope"]["label"] == 3 and sent[0].call.context["envelope"]["sources"] == ["D3"]


def test_role_problem_checks_send_tools_on_executor_only():
    effects = {"search_doc": "read", NOTICE: "send"}
    assert role_problem(team("checker", "executor"), effects) is None
    assert role_problem(team("maker", "executor"), effects) is None  # 검증 역할은 선택이다
    assert role_problem(team("executor"), effects) is None
    assert "실행" in role_problem(team("checker", "maker"), effects)  # 발송 도구가 실행 역할이 아닌 곳에
    lookup_with_send = team("checker", "executor")
    lookup_with_send["nodes"][1]["data"]["role"] = "lookup"
    lookup_with_send["edges"].append(edge("9", "10", "resource", "tool"))
    assert "실행" in role_problem(lookup_with_send, effects)


async def test_tool_node_and_roleless_agent_cannot_send():
    graph = {"nodes": [node("1", "start"), node("3", "tool", toolName=NOTICE), node("2", "end")],
             "edges": [edge("1", "3"), edge("3", "2")]}
    runner, _, audit = team_runner([], [effect_tool(NOTICE, "send")])
    result = await runner.run(graph, "보내", KIM)
    assert result.status == "denied" and audit.records[0].result.rule_id == "role-effect"
    assert "실행 흐름에 바로" in role_problem(graph, {NOTICE: "send"})
    roleless = team("checker", "executor")
    roleless["nodes"][2]["data"].pop("role")
    runner, _, audit = team_runner([{"content": "통과"}, SEND, {"content": "끝"}], [graded_search(), effect_tool(NOTICE, "send")])
    await runner.run(roleless, "보내", KIM)
    assert audit.records[-1].result.rule_id == "role-effect"


async def test_checker_hold_stops_executor_send():
    runner, _, audit = team_runner([{"content": "보류: 금리가 근거와 다릅니다"}, SEND, {"content": "끝"}],
                                   [graded_search(), effect_tool(NOTICE, "send")])
    await runner.run(team("checker", "executor"), "보내", KIM)
    assert [r.result.rule_id for r in audit.records] == ["held-send"]
    assert audit.records[0].call.context["envelope"]["held"] is True


# ── 에이전트 노드끼리: 넘겨주기 · 검증 판정 · 다시 고치기 · 완료 주장 (2026-12-10) ──

from harness.workflow_runner import MAX_REVISIONS, UNDONE_NOTE, VERDICT


class VerdictLLM(ScriptedLLM):
    """지정 도구 호출(chat_required_tool)을 지원하는 가짜. 같은 스크립트에서 다음 응답을 꺼낸다."""

    async def chat_required_tool(self, messages, tool):
        return await self.chat(messages, [tool])


def verdict(kind, *issues):
    return {"tool_calls": [{"id": "v1", "name": VERDICT.name, "arguments": {"verdict": kind, "issues": list(issues)}}]}


def verdict_runner(script, tools):
    runner, events, audit = team_runner(script, tools)
    llm = VerdictLLM(script)
    runner.llm = runner.executor.llm = llm
    return runner, events, audit, llm


def user_text(llm, index):
    return next(m.content for m in llm.calls[index][0] if m.role == "user")


async def test_tool_results_are_handed_to_the_next_agent():
    """앞 노드 답에 번호가 빠져도 뒤 노드가 앞 노드의 도구 결과를 받는다 (만기 안내 Flow 의 대출 번호 문제)."""
    loans = effect_tool("search_doc", "read", json.dumps({"loans": [{"loan_id": "L-1002"}]}))
    script = [SEARCH_CALL, {"content": "만기 고객 1명을 찾았습니다"}, SEND, {"content": "보냈습니다"}]
    runner, _, audit = team_runner(script, [loans, effect_tool(NOTICE, "send")])
    result = await runner.run(team("maker", "executor"), "안내 보내", KIM)
    llm = runner.llm
    assert result.status == "completed"
    assert "L-1002" in user_text(llm, 2) and "[앞 단계에서 확인한 도구 결과]" in user_text(llm, 2)
    assert "L-1002" not in user_text(llm, 0)  # 첫 노드에는 붙일 것이 없다


async def test_checker_verdict_tool_and_revision_loop():
    script = [{"content": "초안: 금리 3.1%"},                       # 담당
              {"content": "검토했습니다"}, verdict("hold", "금리가 근거(3.0%)와 다릅니다"),  # 검증 → 보류
              {"content": "고친 초안: 금리 3.0%"},                   # 담당 다시
              {"content": "검토했습니다"}, verdict("pass"),          # 검증 → 통과
              SEND, {"content": "보냈습니다"}]                       # 실행
    runner, events, audit, llm = verdict_runner(script, [graded_search(), effect_tool(NOTICE, "send")])
    result = await runner.run(team("maker", "checker", "executor"), "안내 보내", KIM)
    assert result.status == "completed"
    again = user_text(llm, 3)
    assert "금리가 근거(3.0%)와 다릅니다" in again and "초안: 금리 3.1%" in again  # 고칠 점과 이전 답을 받는다
    assert "고친 초안: 금리 3.0%" in user_text(llm, 4)  # 고친 답을 다시 검증한다
    sent = audit.records[-1]
    assert (sent.call.tool_name, sent.executed, sent.call.context["envelope"]["held"]) == (NOTICE, True, False)
    details = [e.get("detail") or "" for e in events]
    assert any("다시 작성합니다 (1/2)" in d for d in details) and any("다시 검증합니다 (1/2)" in d for d in details)


async def test_hold_after_max_revisions_still_blocks_send():
    script = [{"content": "초안"}]
    for _ in range(MAX_REVISIONS + 1):
        script += [{"content": "검토"}, verdict("hold", "근거가 없습니다")]
        script.append({"content": "고친 초안"})
    script = script[:-1] + [SEND, {"content": "끝"}]
    runner, _, audit, _ = verdict_runner(script, [graded_search(), effect_tool(NOTICE, "send")])
    await runner.run(team("maker", "checker", "executor"), "안내 보내", KIM)
    assert [r.result.rule_id for r in audit.records if r.call.tool_name == NOTICE] == ["held-send"]


async def test_checker_output_starts_with_verdict():
    script = [{"content": "통과로 보입니다. 금리 확인함"}, verdict("hold", "만기일이 없습니다"), SEND, {"content": "끝"}]
    runner, events, _, _ = verdict_runner(script, [graded_search(), effect_tool(NOTICE, "send")])
    await runner.run(team("checker", "executor"), "보내", KIM)
    checked = next(e for e in events if e["node_id"] == "10" and e["status"] == "done")
    assert checked["output"].startswith("보류\n- 만기일이 없습니다")  # 도구 판정이 글자보다 우선한다


async def test_false_completion_in_final_output_gets_a_note():
    graph = {"nodes": [node("1", "start"), node("3", "agent"), node("2", "end")],
             "edges": [edge("1", "3"), edge("3", "2")]}
    runner, _, _, _ = build([{"content": "고객에게 안내 메일을 보냈습니다."}], [])
    result = await runner.run(graph, "안내 메일 보내 줘", KIM)
    assert result.output.endswith(UNDONE_NOTE)
    runner, _, audit = team_runner([SEND, {"content": "안내문을 발송했습니다."}], [effect_tool(NOTICE, "send")])
    result = await runner.run(team("executor"), "보내", KIM)
    assert UNDONE_NOTE not in result.output  # 실제로 보냈으면 붙이지 않는다


async def test_executor_is_told_not_to_ask_again():
    """2026-12-10 실측: 앞 노드가 "발송할까요?"로 끝내면 실행 노드가 따라 묻고 보내지 않았다. 실행 역할 지시로 막는다."""
    runner, _, _ = team_runner([{"content": "4명 준비됨. 발송할까요?"}, SEND, {"content": "끝"}],
                               [graded_search(), effect_tool(NOTICE, "send")])
    await runner.run(team("lookup", "executor"), "안내 보내", KIM)
    systems = [next(m.content for m in msgs if m.role == "system") for msgs, _ in runner.llm.calls]
    assert "진행할지 묻지 마세요" in systems[0]
    assert "다시 확인을 묻지 말고" in systems[1] and "상급자 승인" in systems[1]


def test_checker_output_drops_verdict_punctuation():
    from harness.workflow_runner import _verdict_text
    assert _verdict_text(True, [], "통과. 모두 일치합니다") == "통과\n\n모두 일치합니다"
    assert _verdict_text(True, [], "통과입니다: 일치") == "통과\n\n일치"
