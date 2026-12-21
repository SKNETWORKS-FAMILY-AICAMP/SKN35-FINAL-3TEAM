"""진행 단계(답이 나오기까지의 흐름): 도는 중 step 이벤트 (Runner on_update → StepTracker) · 지난 대화 다시 만들기 · 승인 대기."""

from __future__ import annotations

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agents.deep.builder import AgentSpec, SubAgentSpec
from app.services.run_steps import StepLabels, StepTracker, describe, steps_from_messages
from app.services.runs import Runner, run_usage
from core.run_context import RunContext
from permission.contracts import Decision
from tests.fakes import call_tool, make_tools, scripted
from tests.test_deep_agent_flow import PRINCIPAL, build

CTX = RunContext(principal=PRINCIPAL, session_id="s1", agent_id="a1")
SUB = SubAgentSpec(name="doc-researcher", description="문서 조사", system_prompt="조사", tools=("search_doc",), model_id="sub")
LABELS = StepLabels(make_tools([]), {"doc-researcher": "문서 조사"})


def models():
    return {
        None: scripted(
            call_tool("search_doc", {"query": "인병휴가"}, "c1"),
            call_tool("task", {"description": "휴가 규정 찾아 줘", "subagent_type": "doc-researcher"}, "k1"),
            AIMessage(content="끝"),
        ),
        "sub": scripted(call_tool("search_doc", {"query": "휴가 일수"}, "s1"), AIMessage(content="조사 끝")),
    }


async def test_streaming_run_publishes_steps_and_keeps_outcome():
    spec = AgentSpec(name="main", system_prompt="t", tools=("search_doc",), subagents=(SUB,))
    agent, *_ = build(spec, models(), {"search_doc": Decision.ALLOW}, [])
    published: list[dict] = []
    tracker = StepTracker(published.append, LABELS)

    outcome = await Runner(None).start(agent, thread_id="t1", ctx=CTX, inputs={"messages": [("user", "q")]},
                                       on_update=tracker.feed)
    tracker.finish(outcome.status)

    assert (outcome.status, outcome.reply) == ("completed", "끝")  # 결과는 끝까지 돌린 것과 같다
    models_ = [s["id"] for s in published if s["kind"] == "model" and s["id"] != "done"]
    m1, m2, m3 = dict.fromkeys(models_)  # 맨 위 모델 호출 3번 (서브에이전트 안 모델은 단계로 세지 않는다)
    assert [(s["id"], s["stage"], s["status"]) for s in published] == [
        (m1, "plan", "running"), (m1, "plan", "done"), ("c1", "search", "running"), ("c1", "search", "done"),
        (m2, "answer", "running"), (m2, "plan", "done"),  # 도구 결과 뒤라 답으로 열었다가, 또 도구를 불러 계획으로 고침
        ("k1", "subagent", "running"),
        ("s1", "subagent", "running"), ("s1", "subagent", "done"),  # 서브에이전트 안의 도구는 서브에이전트 칸에 머문다
        ("k1", "subagent", "done"),
        (m3, "answer", "running"), (m3, "answer", "done"),
        ("done", "done", "done"),
    ]
    by_id = {s["id"]: s for s in published}
    assert by_id["c1"] == {"id": "c1", "kind": "tool", "stage": "search", "label": "문서 검색", "detail": "인병휴가",
                           "status": "done"}
    assert by_id["k1"]["kind"] == "subagent" and by_id["k1"]["label"] == "문서 조사"
    assert by_id["k1"]["detail"] == "휴가 규정 찾아 줘"
    assert by_id["s1"]["detail"] == "서브에이전트 안 · 휴가 일수" and by_id["s1"]["nested"]
    assert (by_id[m1]["label"], by_id[m3]["label"], by_id["done"]["label"]) == ("계획 세우기", "답 작성", "완료")


async def test_without_on_update_runs_as_before():
    spec = AgentSpec(name="main", system_prompt="t", tools=("search_doc",), subagents=(SUB,))
    agent, *_ = build(spec, models(), {"search_doc": Decision.ALLOW}, [])
    outcome = await Runner(None).start(agent, thread_id="t2", ctx=CTX, inputs={"messages": [("user", "q")]})
    assert (outcome.status, outcome.reply) == ("completed", "끝")


async def test_history_rebuilds_steps_for_the_answer():
    spec = AgentSpec(name="main", system_prompt="t", tools=("search_doc",), subagents=(SUB,))
    agent, *_ = build(spec, models(), {"search_doc": Decision.ALLOW}, [])
    outcome = await Runner(None).start(agent, thread_id="t3", ctx=CTX, inputs={"messages": [("user", "q")]})
    turn = outcome.state["messages"][1:]  # 사람 말 뒤 ~ 마지막 답
    steps = steps_from_messages(turn, LABELS)
    assert [(s["kind"], s["stage"], s["status"]) for s in steps] == [
        ("model", "plan", "done"), ("tool", "search", "done"), ("model", "plan", "done"),
        ("subagent", "subagent", "done"), ("model", "answer", "done"), ("model", "done", "done")]


def test_history_keeps_place_for_stopped_answer():
    """멈추거나 실패해 답이 없으면, 끝난 실행일 때만 그때까지의 단계와 함께 답 자리를 남긴다."""
    from langchain_core.messages import HumanMessage, ToolMessage

    from app.services.live_runs import UNFINISHED_TEXT, history_out

    messages = [HumanMessage("휴가 규정 알려 줘"), call_tool("search_doc", {"query": "휴가"}, "s1"),
                ToolMessage("[]", tool_call_id="s1", name="search_doc")]
    assert [m["role"] for m in history_out(messages, None, "c", LABELS)] == ["user"]  # 도는 중이면 그대로
    *_, last = history_out(messages, None, "c", LABELS, closed=True)
    assert last["role"] == "assistant" and last["content"] == UNFINISHED_TEXT
    assert [s["stage"] for s in last["steps"]][:2] == ["plan", "search"]
    answered = [*messages, AIMessage(content="연차는 15일입니다.")]
    assert [m["role"] for m in history_out(answered, None, "c", LABELS, closed=True)] == ["user", "assistant"]


async def test_tool_waiting_for_approval_is_marked_waiting():
    class Store:
        async def open(self, ticket):
            return 7

    spec = AgentSpec(name="main", system_prompt="t", tools=("send_mail",))
    m = {None: scripted(call_tool("send_mail", {"to": "kim"}, "m1"), AIMessage(content="보냈어요"))}
    agent, *_ = build(spec, m, {"send_mail": Decision.ASK}, [])
    published: list[dict] = []
    tracker = StepTracker(published.append, LABELS)

    outcome = await Runner(Store()).start(agent, thread_id="t4", ctx=CTX, inputs={"messages": [("user", "q")]},
                                          on_update=tracker.feed)
    tracker.finish(outcome.status)

    assert outcome.status == "waiting" and outcome.approvals == (7,)
    mail = [(s["stage"], s["label"], s["status"]) for s in published if s["id"] == "m1"]
    assert mail == [("tool", "메일 보내기", "running"), ("approval", "메일 보내기", "waiting")]  # 쓰기 도구 → 승인 대기
    assert not any(s["id"] == "done" for s in published)  # 아직 끝나지 않았다


def test_describe_labels_and_details():
    long = "가" * 100
    assert describe({"id": "x", "name": "write_todos", "args": {"todos": [
        {"content": "규정 찾기", "status": "in_progress"}, {"content": "답 쓰기", "status": "pending"}]}}, LABELS) == \
        {"id": "x", "kind": "todo", "stage": "plan", "label": "할 일 정리", "detail": "규정 찾기", "status": "running"}
    assert describe({"id": "y", "name": "task", "args": {"subagent_type": "general-purpose"}}, LABELS)["label"] == "범용 도우미"
    assert describe({"id": "z", "name": "unknown_tool", "args": {}}, LABELS) == \
        {"id": "z", "kind": "tool", "stage": "tool", "label": "unknown_tool", "status": "running"}
    assert len(describe({"id": "w", "name": "search_doc", "args": {"query": long}}, LABELS)["detail"]) == 60


def test_failing_publish_does_not_break_tracking():
    tracker = StepTracker(lambda step: None, LABELS)
    tracker.feed((), "updates", {"model": None})  # 갱신 없는 노드
    tracker.feed((), "updates", "not a mapping")
    tracker.feed(("sub",), "tasks", {"id": "x", "name": "model", "input": {}})  # 서브에이전트 안 모델은 세지 않는다
    assert tracker.steps == {}


def test_run_usage_counts_delegations_of_this_request_only():
    def task(sub: str, call_id: str) -> dict:
        return {"name": "task", "args": {"subagent_type": sub, "description": "조사"}, "id": call_id}
    messages = [
        HumanMessage("지난 질문"), AIMessage("", tool_calls=[task("calculator", "old")]), ToolMessage("끝", tool_call_id="old"),
        AIMessage("지난 답"),
        HumanMessage("이번 질문"),
        AIMessage("", tool_calls=[task("doc-researcher", "a"), {"name": "search_doc", "args": {"query": "x"}, "id": "b"}]),
        ToolMessage("근거", tool_call_id="a"), ToolMessage("결과", tool_call_id="b"),
        AIMessage("", tool_calls=[task("doc-researcher", "c"), task("calculator", "d")]),
        AIMessage("답"),
    ]
    assert run_usage({"messages": messages}) == {"subagents": ["doc-researcher", "doc-researcher", "calculator"]}
    assert run_usage({"messages": [HumanMessage("안녕"), AIMessage("네")]}) == {"subagents": []}
    assert run_usage({}) == {"subagents": []}
