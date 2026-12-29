"""워크플로 칸 15종: 편집기 그래프 → 실행. 모델은 가짜, 체크포인터는 메모리."""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from dataclasses import replace

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.prebuilt import ToolRuntime
from langgraph.types import Command

from agents.deep.builder import AgentSpec, build_agent
from agents.workflow import nodes as n
from agents.workflow.compiler import EditorGraph, GraphError, Parts, WorkflowConfig, compile_workflow
from app.services.runs import RunOutcome
from app.services.workflow_drafts import draft_workflow
from app.services.workflow_execution import check_graph
from core.middleware.stack import GuardDeps, load_middleware_config, middleware_factory, tool_middleware
from core.run_context import RunContext
from permission.contracts import Decision, Principal
from tests.fakes import ListAudit, TableChecker, call_tool, make_tools, scripted, test_catalog

CONFIG = WorkflowConfig(recursion_limit=50, max_subworkflow_depth=2, max_loop_items=5, sweep_seconds=1, schedule_seconds=1, mail_seconds=1, mail_overlap_seconds=1,
                        agent_timeout_seconds=30)
CTX = RunContext(principal=Principal(user_id="u1", attributes={"security_grade": 3}), session_id="wf",
                 run_id=str(uuid.uuid4()))


def node(node_id: str, kind: str, **data) -> dict:
    return {"id": node_id, "type": kind, "position": {"x": 0, "y": 0}, "data": {"label": node_id, **data}}


def wf(*nodes: dict, edges: list[tuple], inputs: tuple[str, ...] = ()) -> dict:
    return {"inputs": [{"key": k, "type": "string", "description": ""} for k in inputs],
            "nodes": [node("s", "start"), *nodes],
            "edges": [{"id": f"e{i}", "source": e[0], "target": e[1], **({"branch": e[2]} if len(e) > 2 else {})}
                      for i, e in enumerate(edges)]}


class Env:
    """가짜 툴·권한으로 에이전트와 툴 가드를 만든다."""

    def __init__(self, table: dict[str, Decision] | None = None) -> None:
        self.executed: list[str] = []
        self.tools = make_tools(self.executed)
        self.audit = ListAudit()
        deps = GuardDeps(checker=TableChecker(table or {}, default=Decision.ALLOW), audit=self.audit, tools=self.tools)
        self.config = load_middleware_config()
        self.deps = deps
        self.factory = middleware_factory(self.config, deps, test_catalog())
        self.notified: list[tuple] = []

    def agent(self, *messages: AIMessage, outputs: list[dict] = (), name: str = "a") -> n.PublishedAgent:
        schema = n.output_schema(name, [n.FieldDef.model_validate(f) for f in outputs])
        graph = build_agent(AgentSpec(name=name, system_prompt="", tools=("send_mail",)), tools=self.tools,
                            resolve_model=lambda _: scripted(*messages), middleware=self.factory,
                            response_format=schema)
        return n.PublishedAgent(1, graph)

    def guards(self):
        return tool_middleware(self.config, self.deps, None)

    async def notifier(self, user_ids, title, body, run_id, envelope):
        self.notified.append((tuple(user_ids), title, body))

    def compile(self, raw: dict, **parts):
        parts.setdefault("tool_guards", self.guards)
        parts.setdefault("notifier", self.notifier)
        return compile_workflow(EditorGraph.parse(raw), Parts(**parts), config=CONFIG, checkpointer=InMemorySaver())


async def run(graph, inputs: dict | None = None, *, resume: dict | None = None, thread: str = "t"):
    config = {"configurable": {"thread_id": thread}}
    payload = Command(resume=resume) if resume is not None else {"inputs": inputs or {}}
    await graph.ainvoke(payload, config=config, context=CTX)
    return await graph.aget_state(config)


def answer(text: str) -> AIMessage:
    return AIMessage(content=text)


# ── 모양 검사 ─────────────────────────────────────────────

@pytest.mark.parametrize(("raw", "message"), [
    (wf(node("x", "teleport"), edges=[("s", "x")]), "알 수 없는 칸"),
    (wf(node("c", "condition", rules=[{"attr": "input.a", "op": "eq", "value": 1}]), node("e", "end"),
        edges=[("s", "c"), ("c", "e")]), "갈래"),
    (wf(node("e", "end"), node("x", "end"), edges=[("s", "e")]), "이어지지 않은"),
    (wf(node("a", "agent", agent_id=1, version_no=1, task=""), edges=[("s", "a")]), "a: 설정"),
    ({"nodes": [node("s", "start"), node("t", "start")], "edges": []}, "시작 칸은 하나"),
    (wf(node("values", "end"), edges=[("s", "values")]), "id 로 쓸 수 없는"),
])
def test_parse_rejects_bad_graphs(raw, message):
    with pytest.raises(GraphError, match=message):
        EditorGraph.parse(raw)


def test_note_nodes_and_their_edges_are_ignored():
    graph = EditorGraph.parse(wf(node("e", "end"), node("memo", "note", text="설명"),
                                 edges=[("s", "e"), ("memo", "e")]))
    assert set(graph.nodes) == {"s", "e"} and len(graph.edges) == 1


def test_templates_and_rules():
    state = {"inputs": {"amount": "1500", "names": ["가", "나"]}, "values": {"a": {"score": 7, "info": {"x": 1}}},
             "loop": {"item": {"name": "가"}, "index": 0}}
    assert n.render("{{input.amount}}", state) == "1500"
    assert n.render("{{a.score}}", state) == 7  # 참조 하나면 값 그대로
    assert n.render("점수 {{ a.score }} / {{item.name}} / {{a.info}}", state) == '점수 7 / 가 / {"x": 1}'
    with pytest.raises(ValueError, match="찾을 수 없습니다"):
        n.render("{{b.score}}", state)
    assert n.holds("input.amount", "gt", 1000, state)  # 글자 숫자도 숫자와 비교
    assert not n.holds("input.missing", "eq", 1, state)
    assert n.holds("input.names", "contains", "가", state)
    # 편집기가 글자로 저장한 비교값도 실제 값의 종류에 맞춘다
    state["values"]["b"] = {"ok": True, "no": False, "rate": 3.5}
    assert n.holds("b.ok", "eq", "true", state) and n.holds("b.ok", "eq", True, state)
    assert not n.holds("b.no", "eq", "true", state) and n.holds("b.no", "eq", "false", state)
    assert not n.holds("b.ok", "ne", "true", state) and n.holds("b.ok", "ne", "false", state)
    assert n.holds("b.rate", "eq", "3.50", state) and n.holds("b.rate", "lt", "4", state)
    assert not n.holds("b.rate", "eq", "높음", state) and not n.holds("b.ok", "eq", "", state)
    # '목록에 있음/없음'의 비교값은 쉼표로 나눈 글이다
    state["inputs"]["grade"] = "B"
    assert n.holds("input.grade", "in", "B, C", state) and not n.holds("input.grade", "not_in", "B, C", state)
    assert n.holds("input.grade", "not_in", "A", state) and not n.holds("input.grade", "in", "A", state)
    assert n.holds("a.score", "in", "6, 7", state) and n.holds("a.score", "in", 7, state)
    assert not n.holds("input.missing", "not_in", "A", state)
    assert n.cast("3", "number") == 3 and n.cast("2.5", "number") == 2.5 and n.cast("예", "boolean") is True
    with pytest.raises(n.StepError, match="'250\\*1.1'은\\(는\\) 숫자가 아니라서"):  # 무엇이 잘못됐는지 직원에게 그대로 보인다
        n.cast("250*1.1", "number")


# ── 흐름 ──────────────────────────────────────────────────

async def test_condition_transform_and_end_outputs():
    env = Env()
    raw = wf(node("c", "condition", match="all", rules=[{"attr": "input.amount", "op": "gt", "value": 1000}]),
             node("big", "transform", assignments=[{"key": "level", "value": "높음", "type": "string"},
                                                     {"key": "n", "value": "{{input.amount}}", "type": "number"}]),
             node("small", "transform", assignments=[{"key": "level", "value": "낮음", "type": "string"}]),
             node("e", "end", outputs=[{"key": "level", "value": "{{big.level}}"}, {"key": "n", "value": "{{big.n}}"}]),
             node("e2", "end", outputs=[{"key": "level", "value": "{{small.level}}"}]),
             edges=[("s", "c"), ("c", "big", "true"), ("c", "small", "false"), ("big", "e"), ("small", "e2")],
             inputs=("amount",))
    state = await run(env.compile(raw), {"amount": "1500"})
    assert state.values["result"] == {"level": "높음", "n": 1500}
    assert "small" not in state.values["values"]
    state = await run(env.compile(raw), {"amount": "10"}, thread="t2")
    assert state.values["result"] == {"level": "낮음"}


async def test_switch_picks_first_matching_case_or_default():
    env = Env()
    raw = wf(node("sw", "switch", attr="input.kind", cases=[{"id": "loan", "op": "eq", "value": "대출"},
                                                            {"id": "card", "op": "in", "value": "카드"}]),
             *(node(i, "transform", assignments=[{"key": "v", "value": i}]) for i in ("L", "C", "D")),
             edges=[("s", "sw"), ("sw", "L", "loan"), ("sw", "C", "card"), ("sw", "D", "default")], inputs=("kind",))
    for value, expected in (("대출", "L"), ("예금", "D")):
        state = await run(env.compile(raw), {"kind": value}, thread=value)
        assert {k for k in state.values["values"] if k in "LCD"} == {expected}


async def test_switch_cases_can_compare_different_values():
    env = Env()
    raw = wf(node("sw", "switch", cases=[{"id": "big", "attr": "input.amount", "op": "gte", "value": 1000000},
                                         {"id": "vip", "attr": "input.grade", "op": "eq", "value": "VIP"}]),
             *(node(i, "transform", assignments=[{"key": "v", "value": i}]) for i in ("B", "V", "D")),
             edges=[("s", "sw"), ("sw", "B", "big"), ("sw", "V", "vip"), ("sw", "D", "default")], inputs=("amount", "grade"))
    for inputs, expected in (({"amount": 2000000, "grade": "VIP"}, "B"), ({"amount": 10, "grade": "VIP"}, "V"),
                             ({"amount": 10, "grade": "일반"}, "D")):
        state = await run(env.compile(raw), inputs, thread=expected)
        assert {k for k in state.values["values"] if k in "BVD"} == {expected}
    with pytest.raises(GraphError, match="비교할 값"):
        env.compile(wf(node("sw", "switch", cases=[{"id": "c1", "op": "eq", "value": 1}]), edges=[("s", "sw")]))


async def test_agent_task_template_and_structured_output_flow_to_next_step():
    env = Env()
    first = env.agent(answer("위험도는 8이고 위험합니다."), answer('{"risk": 8.0, "summary": "위험"}'),
                      outputs=[{"key": "risk", "type": "number"}, {"key": "summary", "type": "string"}], name="a1")
    second = env.agent(answer("보고서 완료"))
    raw = wf(node("a1", "agent", agent_id=1, version_no=1, task="{{input.case}} 심사",
                  outputs=[{"key": "risk", "type": "number", "description": ""},
                           {"key": "summary", "type": "string", "description": ""}]),
             node("c", "condition", rules=[{"attr": "a1.risk", "op": "gte", "value": 5}]),
             node("a2", "agent", agent_id=1, version_no=1, task="위험 {{a1.risk}}: {{a1.summary}} 보고"),
             edges=[("s", "a1"), ("a1", "c"), ("c", "a2", "true")], inputs=("case",))
    state = await run(env.compile(raw, agents={"a1": first, "a2": second}), {"case": "K-1"})
    values = state.values["values"]
    assert values["a1"]["risk"] == 8.0 and values["a1"]["summary"] == "위험"
    assert values["a2"]["reply"] == "보고서 완료" and state.values["messages"][-1].text == "보고서 완료"


async def test_approval_branches_and_stop_without_rejected_edge():
    env = Env()
    raw = wf(node("ap", "approval", approver_user_id=None, message="{{input.amount}}원 송금", timeout_hours=2),
             node("ok", "transform", assignments=[{"key": "v", "value": "ok"}]),
             node("no", "transform", assignments=[{"key": "v", "value": "no"}]),
             edges=[("s", "ap"), ("ap", "ok", "approved"), ("ap", "no", "rejected")], inputs=("amount",))
    graph = env.compile(raw, approvers={"ap": "boss"})
    state = await run(graph, {"amount": "500"})
    [pending] = state.interrupts
    assert pending.value["type"] == "workflow_approval" and pending.value["approver"] == "boss"
    assert pending.value["reason"] == "500원 송금" and pending.value["timeout_hours"] == 2
    state = await run(graph, resume={pending.id: {"outcome": "approved"}})
    assert "ok" in state.values["values"] and "no" not in state.values["values"]

    state = await run(graph, {"amount": "1"}, thread="t2")
    state = await run(graph, resume={state.interrupts[0].id: {"outcome": "timeout"}}, thread="t2")
    assert "no" in state.values["values"]  # 기한 지남 = 반려 갈래

    only_ok = wf(node("ap", "approval"), node("ok", "transform", assignments=[{"key": "v", "value": "ok"}]),
                 edges=[("s", "ap"), ("ap", "ok", "approved")])
    graph = env.compile(only_ok)
    state = await run(graph, thread="t3")
    state = await run(graph, resume={state.interrupts[0].id: {"outcome": "rejected"}}, thread="t3")
    assert state.values["stopped"]["node_id"] == "ap" and "ok" not in state.values["values"]


async def test_two_approvals_rejected_together_stop_without_error():
    """동시에 열린 승인이 함께 반려돼도 오류가 아니라 중단으로 끝나고, 먼저 멈춘 자리 하나를 남긴다."""
    env = Env()
    raw = wf(node("a", "approval"), node("b", "approval"), node("ok", "end"),
             edges=[("s", "a"), ("s", "b"), ("a", "ok", "approved"), ("b", "ok", "approved")])
    graph = env.compile(raw)
    state = await run(graph)
    assert len(state.interrupts) == 2
    state = await run(graph, resume={i.id: {"outcome": "rejected"} for i in state.interrupts})
    assert not state.next and "ok" not in state.values["values"]
    assert {state.values["values"][i]["outcome"] for i in ("a", "b")} == {"rejected"}
    assert RunOutcome("completed", state=state.values).ending() == ("cancelled", "승인이 반려되어 실행을 멈췄습니다.", "a")


async def test_approver_grade_is_checked_only_when_the_message_shows_values():
    """설명에 앞 칸의 값이 들어가면 승인자 등급을 먼저 본다. 막히면 묻지 않고 이유와 함께 실패한다."""
    env, seen = Env(), []

    async def check(user_id, run_id, envelope):
        seen.append((user_id, envelope))
        if envelope["label"] == 3:
            raise n.StepError("승인 요청: 등급이 높아 보낼 수 없습니다.")

    async def ask(thread: str, message: str, label: int, approver: int | None = 7):
        raw = wf(node("ap", "approval", approver_user_id=approver, message=message), node("e", "end"),
                 edges=[("s", "ap"), ("ap", "e", "approved")], inputs=("doc",))
        graph = env.compile(raw, approvers={"ap": "boss" if approver else None}, approver_check=check)
        config = {"configurable": {"thread_id": thread}}
        await graph.ainvoke({"inputs": {"doc": "본문"}, "doc_label": label, "doc_sources": ["1"]}, config=config, context=CTX)
        return graph, await graph.aget_state(config), config

    with pytest.raises(n.StepError, match="승인 요청"):
        await ask("high", "검토: {{input.doc}}", 3)
    assert seen == [(7, {"label": 3, "sources": ["1"]})]
    graph, state, config = await ask("ok", "검토: {{input.doc}}", 2)
    assert state.tasks[0].interrupts[0].value["reason"] == "검토: 본문" and len(seen) == 2
    await graph.ainvoke(Command(resume={"outcome": "approved"}), config=config, context=CTX)
    assert len(seen) == 2  # 결정한 뒤 이어 갈 때는 다시 보지 않는다
    for thread, message, approver in (("text", "보고서를 봐 주세요", 7), ("none", "", 7), ("self", "{{input.doc}}", None)):
        assert (await ask(thread, message, 3, approver))[1].tasks[0].interrupts
    assert len(seen) == 2


def lanes(*edges, wait: str = "all") -> dict:
    """일하는 칸 a·b·x·y, 갈래 칸 c(k 가 1 이면 yes), 승인 ap, 선이 모이는 알림 칸 t, 종료 e·e2. 이어진 칸만 넣는다."""
    kinds = {"c": ("switch", {"attr": "input.k", "cases": [{"id": "yes", "op": "eq", "value": "1"}]}), "ap": ("approval", {}),
             "t": ("notify", {"channel": "inbox", "title": "모임", "wait": wait}), "e": ("end", {}), "e2": ("end", {}),
             "p": ("parallel", {}), "m": ("merge", {"wait": wait})}
    work = ("transform", {"assignments": [{"key": "v", "value": "1"}]})
    return wf(*(node(i, kind, **data) for i in sorted({i for e in edges for i in e[:2]} - {"s"}) for kind, data in [kinds.get(i, work)]),
              edges=list(edges), inputs=("k",))


async def order(graph, payload, thread: str = "t") -> list[str]:
    """칸이 끝난 순서 (기다리는 앞자리는 빼고)."""
    config = {"configurable": {"thread_id": thread}}
    return [name async for update in graph.astream(payload, config=config, context=CTX, stream_mode="updates")
            for name in update if "__" not in name]


FORK = [("s", "a"), ("s", "b")]  # 병렬 칸 없이 두 칸으로 바로 잇는다


@pytest.mark.parametrize(("edges", "k", "done"), [
    # 길이가 다른 두 갈래: 긴 쪽까지 기다린 뒤 한 번만 돈다
    ([*FORK, ("b", "x"), ("x", "y"), ("a", "t"), ("y", "t"), ("t", "e")], "", "s a b x y t e"),
    # 예전 병렬·합치기 칸이 있어도 같다
    ([("s", "p"), ("p", "a"), ("p", "b"), ("b", "x"), ("a", "m"), ("x", "m"), ("m", "t"), ("t", "e")], "", "s p a b x m t e"),
    # 고른 갈래만 온다 (바로 이어도, 칸을 거쳐도)
    ([("s", "c"), ("c", "a", "yes"), ("c", "t", "default"), ("a", "t")], "1", "s c a t"),
    ([("s", "c"), ("c", "a", "yes"), ("c", "t", "default"), ("a", "t")], "2", "s c t"),
    # 동시에 도는 한쪽이 다른 곳에서 끝나면 온 갈래만으로 돈다
    ([("s", "c"), ("s", "b"), ("c", "a", "yes"), ("c", "e2", "default"), ("a", "t"), ("b", "t")], "1", "s b c a t"),
    ([("s", "c"), ("s", "b"), ("c", "a", "yes"), ("c", "e2", "default"), ("a", "t"), ("b", "t")], "2", "s b c e2 t"),
    # 모이는 칸 뒤에 또 모이는 칸
    ([*FORK, ("s", "x"), ("a", "m"), ("b", "y"), ("y", "m"), ("m", "t"), ("x", "t")], "", "s a b x y m t"),
])
async def test_step_with_many_lanes_waits_for_the_ones_that_come(edges, k, done):
    env = Env()
    graph = env.compile(lanes(*edges), recipients={"t": [1]})
    assert await order(graph, {"inputs": {"k": k}}) == done.split() and len(env.notified) == 1


async def test_first_lane_goes_on_and_late_ones_stop():
    env = Env()
    graph = env.compile(lanes(*FORK, ("b", "x"), ("a", "t"), ("x", "t"), ("t", "e"), wait="any"), recipients={"t": [1]})
    done = await order(graph, {"inputs": {}})
    assert done.count("t") == done.count("e") == 1 and done.index("t") == done.index("x") + 1 and "x" in done


@pytest.mark.parametrize("wait", ["all", "any"])
async def test_going_back_opens_the_join_again(wait):
    """반려되어 앞으로 돌아가면 갈래가 다시 오고, 모이는 칸도 다시 한 번 돈다."""
    env = Env()
    graph = env.compile(lanes(("s", "y"), ("y", "a"), ("y", "b"), ("b", "x"), ("a", "t"), ("x", "t"), ("t", "ap"),
                              ("ap", "y", "rejected"), ("ap", "e", "approved"), wait=wait), recipients={"t": [1]})
    state = await run(graph, {})
    assert len(env.notified) == 1
    state = await run(graph, resume={state.interrupts[0].id: {"outcome": "rejected"}})
    assert len(env.notified) == 2
    state = await run(graph, resume={state.interrupts[0].id: {"outcome": "approved"}})
    assert not state.interrupts and len(env.notified) == 2 and "e" in state.values["values"]


async def test_join_waits_for_an_approval_and_never_runs_when_it_is_rejected():
    env = Env()
    raw = lanes(("s", "ap"), ("s", "b"), ("ap", "a", "approved"), ("a", "t"), ("b", "t"))
    for outcome, sent in (("rejected", 0), ("approved", 1)):
        env.notified.clear()
        graph = env.compile(raw, recipients={"t": [1]})
        state = await run(graph, {})
        assert not env.notified
        state = await run(graph, resume={state.interrupts[0].id: {"outcome": outcome}})
        assert not state.interrupts and len(env.notified) == sent


async def test_lane_redone_after_rejection_does_not_pass_twice():
    """한 갈래만 되돌아가 다시 할 때: 먼저 온 갈래로 이미 지나간 칸은 다시 돌지 않는다."""
    env = Env()
    graph = env.compile(lanes(("s", "a"), ("s", "x"), ("x", "ap"), ("ap", "x", "rejected"), ("ap", "t", "approved"), ("a", "t"),
                              wait="any"), recipients={"t": [1]})
    state = await run(graph, {})
    for outcome in ("rejected", "approved"):
        state = await run(graph, resume={state.interrupts[0].id: {"outcome": outcome}})
    assert not state.interrupts and len(env.notified) == 1


async def test_agent_step_that_hit_call_limit_fails():
    """에이전트가 모델 호출 한도에 걸려 멈추면 그 안내 문장을 답으로 넘기지 않고 단계를 실패로 남긴다."""
    env = Env()
    limit = env.config.always["model_call_limit"]["run_limit"]
    looping = env.agent(*[call_tool("send_mail", {"to": "a"}, f"c{i}") for i in range(limit + 2)], answer("끝"))
    raw = wf(node("a", "agent", agent_id=1, version_no=1, task="안내", on_error="continue"),
             node("e", "end", outputs=[{"key": "r", "value": "{{a.error}}"}]),
             edges=[("s", "a"), ("a", "e")])
    state = await run(env.compile(raw, agents={"a": looping}))
    value = state.values["values"]["a"]
    assert "reply" not in value and "멈췄어요" in value["error"] and state.values["result"]["r"] == value["error"]


async def test_loop_runs_agent_per_item_in_order_and_keeps_failures():
    env = Env()
    raw = wf(node("L", "loop", items="input.names", agent_id=1, version_no=1, task="{{item}} 안내", concurrency=2,
                  outputs=[], on_error="continue"),
             node("e", "end", outputs=[{"key": "all", "value": "{{L.results}}"}]),
             edges=[("s", "L"), ("L", "e")])
    graph = env.compile(raw, agents={"L": env.agent(answer("완료"), answer("완료"), answer("완료"))})
    state = await run(graph, {"names": ["가", "나", "다"]})
    results = state.values["result"]["all"]
    assert [r["reply"] for r in results] == ["완료"] * 3 and state.values["values"]["L"]["count"] == 3
    # 목록이 아니면 실패 / 너무 길면 실패
    with pytest.raises(ValueError, match="반복할 목록"):
        await run(graph, {"names": "가"}, thread="t2")
    with pytest.raises(ValueError, match="넘습니다"):
        await run(graph, {"names": list("가나다라마바")}, thread="t3")
    empty = await run(graph, {"names": []}, thread="t4")
    assert empty.values["result"] == {"all": []}


async def test_wait_until_given_time():
    env = Env()
    graph = env.compile(wf(node("w", "wait", mode="until", until="{{input.at}}"),
                           edges=[("s", "w")], inputs=("at",)))
    state = await run(graph, {"at": "2027-01-02T09:00:00+09:00"})
    assert state.interrupts[0].value == {"type": "workflow_wait", "node_id": "w", "title": "w",
                                         "due_at": "2027-01-02T09:00:00+09:00"}
    state = await run(graph, resume={state.interrupts[0].id: {"outcome": "timeout"}})
    assert state.values["values"]["w"]["waited_until"].startswith("2027-01-02")


async def test_wait_time_without_zone_is_seoul_time():
    graph = Env().compile(wf(node("w", "wait", mode="until", until="{{input.at}}"), node("e", "end"),
                             edges=[("s", "w"), ("w", "e")], inputs=("at",)))
    for at, due in (("2027-01-02T09:00", "2027-01-02T09:00:00+09:00"), ("2027-01-02T09:00:00+00:00", "2027-01-02T09:00:00+00:00")):
        state = await run(graph, {"at": at}, thread=at)
        assert state.tasks[0].interrupts[0].value["due_at"] == due


async def test_tool_node_goes_through_permission_approval_and_audit():
    env = Env({"send_mail": Decision.ASK, "search_doc": Decision.ALLOW})
    raw = wf(node("q", "tool", tool_id="search_doc", args=[{"key": "query", "value": "{{input.q}}"}]),
             node("m", "tool", tool_id="send_mail", args=[{"key": "to", "value": "x@bank"}]),
             edges=[("s", "q"), ("q", "m")], inputs=("q",))
    graph = env.compile(raw, tools={"q": env.tools["search_doc"], "m": env.tools["send_mail"]})
    state = await run(graph, {"q": "금리"})
    assert state.values["values"]["q"] == {"result": "결과: 금리"}
    [pending] = state.interrupts
    assert pending.value["type"] == "approval" and pending.value["tool"] == "send_mail" and env.executed == ["search_doc"]
    state = await run(graph, resume={pending.id: {"outcome": "approved"}})
    assert env.executed == ["search_doc", "send_mail"] and state.values["values"]["m"]["result"] == "x@bank 에게 보냄"
    assert [(r.call.tool_name, r.executed) for r in env.audit.records] == [("search_doc", True), ("send_mail", True)]


def test_tool_params_reads_the_tool_schema():
    @tool
    def pick(base: str, count: int, tags: list[str], note: str | None = None) -> str:
        """고른다."""
        return base

    assert [(p["name"], p["type"], p["required"]) for p in n.tool_params(pick)] == [
        ("base", "string", True), ("count", "integer", True), ("tags", "array", True), ("note", "string", False)]


async def test_tool_node_converts_typed_args_and_skips_empty_ones():
    seen: list[dict] = []

    @tool
    def pick(base: str, count: int, tags: list[str], note: str | None = None) -> str:
        """고른다."""
        seen.append({"base": base, "count": count, "tags": tags, "note": note})
        return "ok"

    env = Env({"pick": Decision.ALLOW})
    raw = wf(node("p", "tool", tool_id="pick", args=[
        {"key": "base", "value": "123"}, {"key": "count", "value": "{{input.n}}"},
        {"key": "tags", "value": '["a", "b"]'}, {"key": "note", "value": " "}]), edges=[("s", "p")], inputs=("n",))
    await run(env.compile(raw, tools={"p": pick}), {"n": "3"})
    assert seen == [{"base": "123", "count": 3, "tags": ["a", "b"], "note": None}]  # 글 칸은 숫자처럼 보여도 그대로
    assert n._typed("a@bank, b@bank\nc@bank", "array") == ["a@bank", "b@bank", "c@bank"]  # 목록은 쉼표·줄바꿈으로도


async def test_tool_node_hands_platform_tools_their_runtime():
    seen: list[tuple] = []

    @tool
    def whoami(runtime: ToolRuntime) -> str:
        """실행한 사람을 본다."""
        seen.append((runtime.context.principal.user_id, runtime.tool_call_id))
        return "ok"

    env = Env({"whoami": Decision.ALLOW})
    raw = wf(node("w", "tool", tool_id="whoami", args=[]), edges=[("s", "w")])
    await run(env.compile(raw, tools={"w": whoami}))
    assert seen == [(CTX.principal.user_id, "wf-w")]


async def test_denied_tool_fails_or_continues_by_policy():
    env = Env({"send_mail": Decision.DENY})
    stop = wf(node("m", "tool", tool_id="send_mail", args=[{"key": "to", "value": "x"}]), edges=[("s", "m")])
    with pytest.raises(ValueError, match="권한 정책"):
        await run(env.compile(stop, tools={"m": env.tools["send_mail"]}))
    go_on = wf(node("m", "tool", tool_id="send_mail", args=[{"key": "to", "value": "x"}], retry=1, on_error="continue"),
               node("t", "transform", assignments=[{"key": "v", "value": "다음"}]), edges=[("s", "m"), ("m", "t")])
    state = await run(env.compile(go_on, tools={"m": env.tools["send_mail"]}), thread="t2")
    assert "권한 정책" in state.values["values"]["m"]["error"] and state.values["values"]["t"] == {"v": "다음"}
    assert len(env.audit.records) == 3  # 처음 1번 + 두 번째 그래프에서 재시도 포함 2번


async def test_subworkflow_result_and_its_approval_bubble_up():
    env = Env()
    child_raw = wf(node("ap", "approval"),
                   node("e", "end", outputs=[{"key": "echo", "value": "{{input.x}}!"}]),
                   edges=[("s", "ap"), ("ap", "e", "approved")], inputs=("x",))
    child = compile_workflow(EditorGraph.parse(child_raw), Parts(), config=CONFIG, checkpointer=None)
    raw = wf(node("sub", "subworkflow", workflow_id=str(uuid.uuid4()), release_no=1,
                  inputs=[{"key": "x", "value": "{{input.v}}"}]),
             node("e", "end", outputs=[{"key": "got", "value": "{{sub.result.echo}}"}]),
             edges=[("s", "sub"), ("sub", "e")], inputs=("v",))
    graph = env.compile(raw, subworkflows={"sub": child})
    state = await run(graph, {"v": "안녕"})
    [pending] = state.interrupts
    assert pending.value["type"] == "workflow_approval"
    state = await run(graph, resume={pending.id: {"outcome": "approved"}})
    assert state.values["result"] == {"got": "안녕!"}


async def test_subworkflow_that_could_not_deliver_still_returns_its_result():
    """하위 워크플로의 알림이 막히면 결과는 넘기고 뒤 칸도 돌지만, 부른 실행에도 보내지 못한 것으로 남는다."""
    env = Env()

    async def deny(*_):
        raise n.StepError("보낼 수 없습니다.")

    child = compile_workflow(EditorGraph.parse(wf(node("in", "notify", channel="inbox", title="보고"),
                                                  node("e", "end", outputs=[{"key": "echo", "value": "끝"}]), edges=[("s", "in"), ("in", "e")])),
                             Parts(recipients={"in": [7]}, notifier=deny), config=CONFIG, checkpointer=None)
    raw = wf(node("sub", "subworkflow", workflow_id=str(uuid.uuid4()), release_no=1, inputs=[]),
             node("e", "end", outputs=[{"key": "got", "value": "{{sub.result.echo}}"}]), edges=[("s", "sub"), ("sub", "e")])
    state = (await run(env.compile(raw, subworkflows={"sub": child}))).values
    reason = "하위 워크플로에서 보내지 못했습니다 — 보낼 수 없습니다."
    assert state["result"] == {"got": "끝"} and state["undelivered"] == {"sub": reason}
    assert state["values"]["sub"] == {"result": {"echo": "끝"}, "error": reason}
    assert RunOutcome("completed", state=state).ending() == ("failed", reason, "sub")


def test_run_ending():
    """끝까지 돌았어도 반려로 멈췄으면 중단, 보내지 못한 알림이 있으면 실패. 되돌아와 다시 보냈으면 완료."""
    def ending(status="completed", **state):
        return tuple(RunOutcome(status, state=state).ending())

    assert ending() == ending(undelivered={"a": None}) == ("completed", None, None)
    assert ending(undelivered={"a": None, "b": "막힘", "c": "거절", "d": "막힘"}) == ("failed", "막힘 / 거절", "b")
    assert ending("waiting", undelivered={"b": "막힘"}) == ("waiting", None, None)  # 아직 끝나지 않았다
    assert ending(stopped={"node_id": "ap", "reason": "반려"}, undelivered={"b": "막힘"}) == ("cancelled", "반려", "ap")


async def test_notify_inbox_and_mail():
    env = Env({"send_mail": Decision.ASK})
    raw = wf(node("in", "notify", channel="inbox", title="{{input.t}} 완료", message="본문"),
             node("ml", "notify", channel="mail", title="메일 {{input.t}}"),
             edges=[("s", "in"), ("in", "ml")], inputs=("t",))
    graph = env.compile(raw, recipients={"in": [7, 8]}, mail={"ml": (env.tools["send_mail"], ["a@bank"])})
    state = await run(graph, {"t": "보고"})
    assert env.notified == [((7, 8), "보고 완료", "본문")]
    state = await run(graph, resume={state.interrupts[0].id: {"outcome": "rejected"}})
    assert env.executed == [] and "거절" in state.values["values"]["ml"]["error"]  # 반려돼서 안 나감, 실행은 끝까지
    assert len(env.notified) == 1  # 이어 갈 때 알림함 칸은 다시 돌지 않는다
    assert state.values["undelivered"] == {"in": None, "ml": state.values["values"]["ml"]["error"]}


async def test_inbox_notice_carries_document_grade_and_denial_does_not_stop_the_run():
    """읽은 문서의 등급·출처를 알림에 넘기고, 막히면 그 칸에 이유를 남긴 채 끝까지 간다."""
    env, seen = Env(), []

    async def deny(user_ids, title, body, run_id, envelope):
        seen.append(envelope)
        raise n.StepError("알림: 등급이 높아 보낼 수 없습니다.")

    raw = wf(node("in", "notify", channel="inbox", title="보고"),
             node("e", "end", outputs=[{"key": "done", "value": "끝"}]), edges=[("s", "in"), ("in", "e")])
    graph = env.compile(raw, recipients={"in": [7]}, notifier=deny)
    config = {"configurable": {"thread_id": "t"}}
    await graph.ainvoke({"inputs": {}, "doc_label": 2, "doc_sources": ["1"]}, config=config, context=CTX)
    values = (await graph.aget_state(config)).values
    assert seen == [{"label": 2, "sources": ["1"]}]
    assert values["values"]["in"] == {"error": "알림: 등급이 높아 보낼 수 없습니다."} and values["result"] == {"done": "끝"}
    assert values["undelivered"] == {"in": "알림: 등급이 높아 보낼 수 없습니다."}


async def test_progress_reports_each_step_as_it_starts_and_ends():
    from agents.workflow.compiler import loop_ids
    from app.services.run_steps import workflow_progress

    env = Env()
    raw = wf(node("t", "transform", assignments=[{"key": "names", "value": "{{input.names}}"}]),
             node("L", "loop", items="input.names", agent_id=1, version_no=1, task="{{item}}", outputs=[]),
             edges=[("s", "t"), ("t", "L")], inputs=("names",))
    graph = env.compile(raw, agents={"L": env.agent(answer("가 끝"), answer("나 끝"))})
    events: list[dict] = []
    feed = workflow_progress(events.append, loop_ids(graph))
    async for namespace, mode, data in graph.astream({"inputs": {"names": ["가", "나"]}}, config={"configurable": {"thread_id": "p"}},
                                                     context=CTX, stream_mode=["tasks", "updates"], subgraphs=True):
        feed(tuple(namespace), mode, data)
    seen = [(e["node_id"], e["status"]) for e in events]
    assert seen[:4] == [("s", "running"), ("s", "done"), ("t", "running"), ("t", "done")]
    # 반복 칸은 항목을 도는 동안 끝났다고 하지 않고, 결과를 모은 뒤에 한 번 끝난다
    loop = [status for node_id, status in seen if node_id == "L"]
    assert loop[-1] == "done" and loop.count("done") == 1 and set(loop[:-1]) == {"running"}
    assert events[-1]["output"]["count"] == 2


async def test_waiting_for_a_loop_lane_is_not_shown_as_running():
    """한 갈래가 반복 칸이면 항목을 다 돌 때까지 기다리고, 기다리는 동안 다음 칸을 실행 중으로 보이지 않는다."""
    from agents.workflow.compiler import loop_ids
    from app.services.run_steps import workflow_progress

    env = Env()
    raw = wf(node("a", "transform", assignments=[{"key": "v", "value": "1"}]),
             node("L", "loop", items="input.names", agent_id=1, version_no=1, task="{{item}}", outputs=[]),
             node("e", "end", outputs=[{"key": "n", "value": "{{a.v}}-{{L.count}}"}]),
             edges=[("s", "a"), ("s", "L"), ("a", "e"), ("L", "e")], inputs=("names",))
    graph = env.compile(raw, agents={"L": env.agent(answer("가 끝"), answer("나 끝"))})
    events: list[dict] = []
    feed = workflow_progress(events.append, loop_ids(graph))
    async for namespace, mode, data in graph.astream({"inputs": {"names": ["가", "나"]}}, config={"configurable": {"thread_id": "p"}},
                                                     context=CTX, stream_mode=["tasks", "updates"], subgraphs=True):
        feed(tuple(namespace), mode, data)
    seen = [(e["node_id"], e["status"]) for e in events]
    assert seen[-3:] == [("L", "done"), ("e", "running"), ("e", "done")] and events[-1]["output"] == {"n": "1-2"}


async def test_loop_back_edge_reruns_until_condition_passes():
    env = Env()
    raw = wf(node("a", "agent", agent_id=1, version_no=1, task="작성"),
             node("ap", "approval"),
             edges=[("s", "a"), ("a", "ap"), ("ap", "a", "rejected")])
    graph = env.compile(raw, agents={"a": env.agent(answer("초안1"), answer("초안2"))})
    state = await run(graph)
    state = await run(graph, resume={state.interrupts[0].id: {"outcome": "rejected"}})
    assert state.values["values"]["a"]["reply"] == "초안2" and state.interrupts
    state = await run(graph, resume={state.interrupts[0].id: {"outcome": "approved"}})
    assert not state.interrupts and state.values["values"]["ap"]["outcome"] == "approved"


async def test_failed_step_says_why_and_shows_what_the_agent_is_doing():
    """실패 이유는 직원이 읽을 말로, 오래 도는 에이전트는 지금 부르는 도구를 보여 준다. 원래 오류 글은 화면에 가지 않는다."""
    import httpx
    import openai

    from app.services.run_steps import StepLabels, workflow_progress

    env = Env()
    raw = wf(node("a", "agent", agent_id=1, version_no=1, task="안내"), edges=[("s", "a")])

    async def play(agent, config=CONFIG) -> list[dict]:
        graph = compile_workflow(EditorGraph.parse(raw), Parts(agents={"a": agent}, tool_guards=env.guards), config=config,
                                 checkpointer=InMemorySaver())
        events: list[dict] = []
        feed = workflow_progress(events.append, labels=StepLabels(env.tools))
        with contextlib.suppress(Exception):
            async for namespace, mode, data in graph.astream({"inputs": {}}, config={"configurable": {"thread_id": "p"}},
                                                             context=CTX, stream_mode=["tasks", "updates"], subgraphs=True):
                feed(tuple(namespace), mode, data)
        return [e for e in events if e["node_id"] == "a"]

    events = await play(env.agent(call_tool("send_mail", {"to": "a@bank", "body": "본문"}, "c1"), answer("보냈어요")))
    assert [e["activity"] for e in events if "activity" in e] == [f"{StepLabels(env.tools).tool('send_mail')} · a@bank"]
    assert events[-1]["status"] == "done"

    class Broken:
        def __init__(self, act):
            self.act = act

        async def ainvoke(self, *args, **kwargs):
            await self.act()

    async def unreachable():
        raise openai.APIConnectionError(message="비밀", request=httpx.Request("POST", "http://10.0.0.1"))

    failed = (await play(n.PublishedAgent(1, Broken(unreachable))))[-1]
    assert failed["status"] == "failed" and "모델 서버에 연결하지 못했어요" in failed["output"]["error"]
    assert "비밀" not in str(failed)

    failed = (await play(n.PublishedAgent(1, Broken(lambda: asyncio.sleep(5))), replace(CONFIG, agent_timeout_seconds=0.05)))[-1]
    assert "0.05초 안에 끝내지 못해" in failed["output"]["error"]


# ── 실패해도 계속 · 목록 값 · 게시 전 검사 ───────────────────

async def test_steps_after_a_failed_one_run_and_say_so():
    """'실패해도 계속'으로 넘어간 칸의 값을 쓰는 다음 칸이 멈추지 않고, 글에는 앞 단계가 실패했다고 적힌다."""
    env = Env({"send_mail": Decision.DENY})
    raw = wf(node("a", "tool", tool_id="send_mail", args=[{"key": "to", "value": "x"}], on_error="continue"),
             node("v", "transform", assignments=[{"key": "n", "value": "{{a.result.count}}", "type": "number"},
                                                 {"key": "ok", "value": "그대로"}]),
             node("t", "notify", channel="inbox", title="알림", message="조사: {{a.result}} / 개수: {{v.n}} / {{v.ok}}"),
             node("e", "end", outputs=[{"key": "r", "value": "{{a.result}}"}]),
             edges=[("s", "a"), ("a", "v"), ("v", "t"), ("t", "e")])
    state = await run(env.compile(raw, tools={"a": env.tools["send_mail"]}, recipients={"t": [1]}))
    reason = state.values["values"]["a"]["error"]
    [(_, _, body)] = env.notified
    assert body.count(f"(앞 단계 실패: {reason})") == 2 and body.endswith("/ 그대로")
    assert state.values["result"] == {"r": f"(앞 단계 실패: {reason})"}
    assert state.values["values"]["v"] == {"ok": "그대로", "error": reason}  # 숫자 칸에 안내 글을 넣지 않는다
    # 앞 단계가 성공했는데 없는 값을 가리키면 지금처럼 멈춘다
    typo = wf(node("a", "transform", assignments=[{"key": "x", "value": "1"}]),
              node("e", "end", outputs=[{"key": "r", "value": "{{a.y}}"}]), edges=[("s", "a"), ("a", "e")])
    with pytest.raises(ValueError, match="찾을 수 없습니다"):
        await run(env.compile(typo), thread="t2")


async def test_tools_and_loops_after_a_failed_step():
    """실패한 단계의 값이 꼭 필요한 도구는 안내 글로 부르지 않고 그 이유로 실패하고, 반복은 항목 없이 지나간다."""
    called = []

    @tool
    def pick(text: str, memo: str = "") -> str:
        """고른다."""
        called.append((text, memo))
        return "ok"

    env = Env({"send_mail": Decision.DENY, "pick": Decision.ALLOW})
    failing = node("a", "tool", tool_id="send_mail", args=[{"key": "to", "value": "x"}], on_error="continue")
    tools = {"a": env.tools["send_mail"], "p": pick}
    required = wf(failing, node("p", "tool", tool_id="pick", args=[{"key": "text", "value": "{{a.result}}"}]), edges=[("s", "a"), ("a", "p")])
    with pytest.raises(ValueError, match="text.*앞 단계 실패"):
        await run(env.compile(required, tools=tools))
    optional = wf(failing, node("p", "tool", tool_id="pick", args=[{"key": "text", "value": "글"}, {"key": "memo", "value": "{{a.result}}"}]),
                  node("L", "loop", items="a.result", agent_id=1, version_no=1, task="{{item}}"),
                  edges=[("s", "a"), ("a", "p"), ("p", "L")])
    state = await run(env.compile(optional, tools=tools, agents={"L": env.agent()}), thread="t2")
    assert called == [("글", "")]
    assert state.values["values"]["L"] == {"count": 0, "results": [], "error": state.values["values"]["a"]["error"]}


async def test_agent_list_output_feeds_a_loop():
    env = Env()
    fields = [{"key": "names", "type": "list", "description": "거래처"}]
    made = env.agent(answer("거래처는 가, 나입니다."), answer('{"names": ["가", "나"]}'), outputs=fields)
    raw = wf(node("a", "agent", agent_id=1, version_no=1, task="목록", outputs=fields),
             node("L", "loop", items="a.names", agent_id=1, version_no=1, task="{{item}} 안내"),
             edges=[("s", "a"), ("a", "L")])
    state = await run(env.compile(raw, agents={"a": made, "L": env.agent(answer("완료"), answer("완료"))}))
    assert state.values["values"]["a"]["names"] == ["가", "나"] and state.values["values"]["L"]["count"] == 2
    assert n.cast("가, 나\n다", "list") == ["가", "나", "다"] and n.cast('["가"]', "list") == ["가"] and n.cast(["가"], "list") == ["가"]


def test_publishing_rejects_values_that_cannot_work():
    tools = make_tools([])
    ok = [node("a", "agent", agent_id=1, version_no=1, task="{{input.q}}", outputs=[{"key": "k", "type": "string"}]),
          node("m", "tool", tool_id="send_mail", args=[{"key": "to", "value": "{{a.k}} {{a.reply}} {{a.error}}"}]),
          node("w", "wait", mode="until", until="2026-12-30T09:00"),
          node("e", "end", outputs=[{"key": "r", "value": "{{m.result.anything}}"}])]
    edges = [("s", "a"), ("a", "m"), ("m", "w"), ("w", "e")]
    check_graph(wf(*ok, edges=edges, inputs=("q",)), tools)

    def changed(index: int, **data) -> dict:
        return wf(*[{**x, "data": {**x["data"], **data}} if i == index else x for i, x in enumerate(ok)], edges=edges, inputs=("q",))

    for raw, message in [
        (changed(0, task="{{n9.reply}}"), "a: 앞 단계에 없는 값.*n9.reply"),
        (changed(0, task="{{m.result}}"), "a: 앞 단계에 없는 값.*m.result"),  # 뒤 단계의 값
        (changed(0, task="{{input.gone}}"), "a: .*input.gone"),
        (changed(0, task="  "), "a: 시킬 일"),
        (changed(1, args=[{"key": "to", "value": " "}]), "m: .*to"),
        (changed(1, args=[{"key": "to", "value": "{{a.typo}}"}]), "m: .*a.typo"),
        (changed(2, until="내일 아침"), "w: .*시각"),
        (changed(2, until=""), "w: .*시각"),
        (changed(3, outputs=[{"key": "r", "value": "{{item}}"}]), "e: .*item"),
    ]:
        with pytest.raises(GraphError, match=message):
            check_graph(raw, tools)
    check_graph(changed(2, until="{{a.k}}"), tools)


async def test_draft_retries_unusable_values_but_still_returns_the_draft():
    agents = [{"id": 1, "name": "작성", "latest_version_no": 1, "published_spec": {"tools": []}}]

    def reply(task: str) -> AIMessage:
        return answer(json.dumps({"graph": wf(node("n1", "agent", agent_id=1, version_no=1, task=task), node("e", "end"),
                                              edges=[("s", "n1"), ("n1", "e")]), "summary": "요약"}, ensure_ascii=False))

    async def drafted(*tasks: str) -> str:
        graph, _ = await draft_workflow(scripted(*map(reply, tasks)), "안내문", agents, make_tools([]))
        return graph["nodes"][1]["data"]["task"]

    assert await drafted("{{item}} 안내", "안내문을 쓴다") == "안내문을 쓴다"  # 없는 값을 알려 주고 다시 시킨다
    assert await drafted("{{item}} 하나", "{{item}} 둘", "{{item}} 셋") == "{{item}} 셋"  # 끝내 못 고치면 편집기에서 고치게 준다
