"""저장한 워크플로(편집기 그래프) → LangGraph StateGraph.

  EditorGraph.parse(graph)  모양 검사만 (DB 없이)
  graph.check_values(tools)  실행하면 꼭 실패할 값 검사. 게시할 때와 초안을 만들 때만 부른다 (이미 게시한 버전은 그대로 돈다)
  compile_workflow(graph, parts, …)  실행 그래프. 에이전트·승인자·툴·하위 워크플로는 서비스가 찾아 parts 로 넘긴다

연결 규칙
- 시작 칸은 하나. 메모 칸과 메모에 닿은 연결은 실행에서 빠진다.
- 승인(approved/rejected)·조건(true/false)·다중 분기(case id/default) 칸에서 나가는 연결은 갈래 이름이 있어야 한다.
  고른 갈래에 이어진 칸이 없으면 그 길은 끝난다.
- 나머지 칸에서 여러 칸으로 이으면 모두 동시에 돈다.
- 선이 둘 이상 들어오는 칸은 올 갈래가 모두 끝나면 한 번 돈다 (wait=any 면 먼저 끝난 갈래로 바로). 갈래 칸이 고르지 않은
  길처럼 오지 않을 갈래는 기다리지 않는다. 병렬·합치기 칸은 예전 워크플로에만 있고 하는 일 없이 지나간다.
- 되돌아가는 연결(반려 → 다시 작성)은 된다. 끝없이 돌지 않게 recursion_limit 으로 막는다.
- 한 갈래가 승인·대기로 멈추면 그 단계가 끝날 때 실행 전체가 멈췄다가, 결정이 오면 함께 이어 간다 (LangGraph interrupt).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable, Mapping, Sequence, Set
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any

from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Send
from pydantic import BaseModel, ValidationError

from agents.workflow import nodes as n
from core.config import load_yaml
from core.run_context import RunContext

RESERVED_IDS = frozenset(n.WorkflowState.__annotations__) | {"input", "item"}


class GraphError(ValueError):
    """실행할 수 없는 그래프. 화면에 그대로 보여 줄 문장."""


@dataclass(frozen=True)
class WorkflowConfig:
    recursion_limit: int
    max_subworkflow_depth: int
    max_loop_items: int
    sweep_seconds: float
    schedule_seconds: float
    mail_seconds: float
    mail_overlap_seconds: float
    agent_timeout_seconds: float


def load_workflow_config(path: str | Path | None = None) -> WorkflowConfig:
    # error_texts 는 실패 문장이라 nodes.error_text 가 읽는다
    return WorkflowConfig(**{k: v for k, v in load_yaml("workflow.yaml", path).items() if k != "error_texts"})


# ── 편집기 그래프 읽기 ───────────────────────────────────

@dataclass(frozen=True)
class EditorNode:
    id: str
    type: str
    data: BaseModel

    @property
    def name(self) -> str:
        return getattr(self.data, "label", "") or self.id


@dataclass(frozen=True)
class EditorEdge:
    source: str
    target: str
    branch: str | None = None


@dataclass(frozen=True)
class EditorGraph:
    inputs: tuple[n.FieldDef, ...]
    nodes: Mapping[str, EditorNode]  # 메모 칸은 빠져 있다
    edges: tuple[EditorEdge, ...]
    start: str

    def of_type(self, *types: str) -> list[EditorNode]:
        return [node for node in self.nodes.values() if node.type in types]

    def outgoing(self, node_id: str) -> list[EditorEdge]:
        return [e for e in self.edges if e.source == node_id]

    def incoming(self, node_id: str) -> list[EditorEdge]:
        return [e for e in self.edges if e.target == node_id]

    @classmethod
    def parse(cls, raw: Mapping[str, Any]) -> EditorGraph:
        try:
            inputs = tuple(n.FieldDef.model_validate(f) for f in raw.get("inputs") or [])
        except ValidationError as error:
            raise GraphError(f"실행 입력 정의가 올바르지 않습니다: {_first(error)}") from error
        nodes: dict[str, EditorNode] = {}
        notes: set[str] = set()
        for item in raw.get("nodes") or []:
            node_id, kind = str(item.get("id") or ""), item.get("type")
            data = item.get("data") or {}
            name = data.get("label") or node_id
            if kind not in n.NODE_DATA:
                raise GraphError(f"{name}: 알 수 없는 칸 종류입니다 ({kind}).")
            if not node_id or "__" in node_id or node_id in RESERVED_IDS:
                raise GraphError(f"{name}: 칸 id 로 쓸 수 없는 이름입니다 ({node_id}).")
            if node_id in nodes or node_id in notes:
                raise GraphError(f"{name}: 같은 id 의 칸이 둘 있습니다.")
            if kind == "note":
                notes.add(node_id)
                continue
            try:
                nodes[node_id] = EditorNode(node_id, kind, n.NODE_DATA[kind].model_validate(data))
            except ValidationError as error:
                raise GraphError(f"{name}: 설정이 올바르지 않습니다 — {_first(error)}") from error

        edges = []
        for item in raw.get("edges") or []:
            source, target = item.get("source"), item.get("target")
            if source in notes or target in notes:
                continue
            if source not in nodes or target not in nodes:
                raise GraphError("없는 칸에 이어진 연결이 있습니다.")
            edges.append(EditorEdge(source, target, item.get("branch") or None))

        starts = [node_id for node_id, node in nodes.items() if node.type == "start"]
        if len(starts) != 1:
            raise GraphError("시작 칸은 하나여야 합니다.")
        graph = cls(inputs, nodes, tuple(edges), starts[0])
        graph._check()
        return graph

    def _check(self) -> None:
        if self.incoming(self.start):
            raise GraphError("시작 칸으로 들어오는 연결이 있습니다.")
        for node in self.nodes.values():
            allowed = branches(node)
            for edge in self.outgoing(node.id):
                if allowed is not None and edge.branch not in allowed:
                    raise GraphError(f"{node.name}: 나가는 연결마다 갈래({', '.join(allowed)})를 정해 주세요.")
            if node.type == "end" and self.outgoing(node.id):
                raise GraphError(f"{node.name}: 종료 칸 뒤로는 이을 수 없습니다.")
            if node.type == "switch" and len({c.id for c in node.data.cases} | {"default"}) != len(node.data.cases) + 1:
                raise GraphError(f"{node.name}: 분기 id 가 겹치거나 default 를 썼습니다.")
        reached = self.reach([self.start])
        if missing := [self.nodes[i].name for i in self.nodes if i not in reached]:
            raise GraphError(f"시작 칸에서 이어지지 않은 칸이 있습니다: {', '.join(missing)}")

    def check_values(self, tools: Mapping[str, BaseTool]) -> None:
        """없는 칸의 값, 빈 필수 값, 못 읽는 시각 (화면의 checks.ts 와 같은 규칙)."""
        for node in self.nodes.values():
            d = node.data
            for name in ("task", "title"):
                if not getattr(d, name, "-").strip():
                    raise GraphError(f"{node.name}: {_FIELDS[name]}이(가) 비어 있습니다.")
            if node.type == "tool" and d.tool_id in tools:
                filled = {kv.key for kv in d.args if kv.value.strip()}
                if empty := [p["name"] for p in n.tool_params(tools[d.tool_id]) if p["required"] and p["name"] not in filled]:
                    raise GraphError(f"{node.name}: 꼭 채울 값이 비어 있습니다 ({', '.join(empty)}).")
            if node.type == "wait" and d.mode == "until" and not n.TEMPLATE.search(d.until or ""):
                try:
                    n.read_time(d.until or "")
                except n.StepError as error:
                    raise GraphError(f"{node.name}: {error}") from error
            before = self._upstream(node.id)
            if lost := [path for path in dict.fromkeys(references(node)) if not self._made(path, node, before)]:
                raise GraphError(f"{node.name}: 앞 단계에 없는 값을 쓰고 있습니다 ({', '.join(lost)}).")

    def _upstream(self, node_id: str) -> set[str]:
        """이 칸보다 먼저 돌 수 있는 칸들 (되돌아오는 연결로 오는 칸도)."""
        found, todo = set(), [node_id]
        while todo:
            new = {e.source for e in self.incoming(todo.pop())} - found
            found |= new
            todo += new
        return found

    def _made(self, path: str, node: EditorNode, before: Set[str]) -> bool:
        head, _, rest = path.partition(".")
        key = rest.split(".")[0]
        if head == "item":
            return node.type == "loop"
        if head == "input":
            return not key or key in {f.key for f in self.inputs}
        if head not in before:
            return False
        source = self.nodes[head]
        # 에이전트·변수 설정은 적어 둔 이름만 낸다. 나머지는 결과 안쪽 경로라 여기서 알 수 없다
        names = {"agent": lambda d: {"reply", *(f.key for f in d.outputs)},
                 "transform": lambda d: {a.key for a in d.assignments}}.get(source.type)
        return names is None or not key or key in names(source.data) | {"error"}

    def reach(self, start: Iterable[str], skip: Set[str] = frozenset()) -> set[str]:
        """start 에서 앞으로 이어서 갈 수 있는 칸들 (start 포함). skip 칸으로는 들어가지 않는다."""
        reached, todo = set(), list(start)
        while todo:
            current = todo.pop()
            if current not in reached:
                reached.add(current)
                todo += [e.target for e in self.outgoing(current) if e not in self.back_edges and e.target not in skip]
        return reached

    @cached_property
    def back_edges(self) -> frozenset[EditorEdge]:
        """이미 지나온 칸으로 되돌아가는 연결 (반려 → 다시 작성). 되돌아올 갈래까지 기다리면 서로 기다리다 멈춘다."""
        found, seen, path = set(), {self.start}, {self.start}
        stack = [(self.start, iter(self.outgoing(self.start)))]
        while stack:
            current, edges = stack[-1]
            edge = next(edges, None)
            if edge is None:
                path.discard(current)
                stack.pop()
            elif edge.target in path:
                found.add(edge)
            elif edge.target not in seen:
                seen.add(edge.target)
                path.add(edge.target)
                stack.append((edge.target, iter(self.outgoing(edge.target))))
        return frozenset(found)

    @cached_property
    def joins(self) -> frozenset[str]:
        """선이 둘 이상 모이는 칸들 (되돌아오는 연결은 빼고 센다)."""
        return frozenset(i for i in self.nodes
                         if len({e.source for e in self.incoming(i) if e not in self.back_edges}) > 1)


def references(node: EditorNode) -> list[str]:
    """칸 설정이 가리키는 값 경로 전부 ({{…}} 와, 분기·반복이 바로 적는 경로)."""
    def texts(value: Any) -> Iterable[str]:
        if isinstance(value, str):
            yield value
        elif isinstance(value, Mapping):
            for item in value.values():
                yield from texts(item)
        elif isinstance(value, list):
            for item in value:
                yield from texts(item)

    d = node.data
    found = [path for text in texts(d.model_dump(exclude={"label"})) for path in n.TEMPLATE.findall(text)]
    match node.type:
        case "switch":
            found += [c.attr or d.attr for c in d.cases]
        case "condition":
            found += [r.attr for r in d.rules]
        case "loop":
            found.append(d.items)
    return found


def branches(node: EditorNode) -> tuple[str, ...] | None:
    """갈래를 고르는 칸이면 갈래 이름들, 아니면 None."""
    if node.type == "switch":
        return (*(c.id for c in node.data.cases), "default")
    return n.BRANCHES.get(node.type)


# pydantic 오류 종류 → 화면 문장 (없는 종류는 pydantic 문장 그대로)
_MESSAGES = {
    "missing": "값이 필요합니다", "string_too_short": "비어 있습니다", "too_short": "하나 이상 있어야 합니다",
    "greater_than": "0보다 커야 합니다", "greater_than_equal": "너무 작습니다", "less_than_equal": "너무 큽니다",
    "literal_error": "고를 수 없는 값입니다", "string_pattern_mismatch": "영문·숫자·_ 만 쓸 수 있습니다",
    "int_parsing": "숫자여야 합니다", "float_parsing": "숫자여야 합니다",
}


# 설정 칸 이름 → 화면에 보이는 이름 (inspector.tsx 의 Field label 과 같게). 없는 이름은 그대로
_FIELDS = {"task": "시킬 일", "title": "제목", "agent_id": "에이전트", "version_no": "버전", "items": "목록"}


def _first(error: ValidationError) -> str:
    item = error.errors()[0]
    where = ".".join(_FIELDS.get(str(p), str(p)) for p in item["loc"])
    message = _MESSAGES.get(item["type"], item["msg"])
    return f"{where}: {message}" if where else message


# ── 실행 그래프 ──────────────────────────────────────────

@dataclass(frozen=True)
class Parts:
    """서비스가 DB·설정에서 찾아 넘기는 것 (칸 id → …)."""

    agents: Mapping[str, n.PublishedAgent] = field(default_factory=dict)  # 에이전트·반복 칸
    approvers: Mapping[str, str | None] = field(default_factory=dict)  # 승인 칸 → 승인자 로그인 ID (None: 실행한 사람)
    approver_check: n.ApproverCheck | None = None
    tools: Mapping[str, BaseTool] = field(default_factory=dict)  # 툴 칸
    tool_guards: n.ToolGuards | None = None
    subworkflows: Mapping[str, CompiledStateGraph] = field(default_factory=dict)
    recipients: Mapping[str, Sequence[int]] = field(default_factory=dict)  # 알림함 칸 → users.id
    mail: Mapping[str, tuple[BaseTool, Sequence[str]]] = field(default_factory=dict)  # 메일 알림 칸 → (send_mail, 주소)
    notifier: n.Notifier | None = None


# 반복 칸은 그래프 노드 셋으로 돈다: 칸 id(목록 확인) → 칸id__item(항목마다) → 칸id__done(결과 모으기)
LOOP_ITEM = "__item"
LOOP_DONE = "__done"
JOIN = "__join"  # 선이 둘 이상 모이는 칸은 앞자리(칸id__join)에서 올 갈래를 기다린 뒤 돈다


def loop_ids(graph: CompiledStateGraph) -> frozenset[str]:
    """컴파일된 그래프에서 반복 칸 id 들 (진행 표시가 항목 처리 중에 칸을 끝났다고 보지 않게)."""
    return frozenset(name.removesuffix(LOOP_ITEM) for name in graph.nodes if name.endswith(LOOP_ITEM))


def _exit(node: EditorNode) -> str:
    """그 칸을 다 돈 뒤 다음으로 넘어가는 그래프 노드 이름 (반복 칸은 결과를 모으는 노드)."""
    return f"{node.id}{LOOP_DONE}" if node.type == "loop" else node.id


def _node(node: EditorNode, graph: EditorGraph, parts: Parts, config: WorkflowConfig) -> n.Node:
    d, i = node.data, node.id
    match node.type:
        case "start" | "parallel" | "merge":
            return n.passthrough(i)
        case "end":
            return n.end_node(i, d)
        case "agent":
            return n.agent_node(i, d, parts.agents[i], config.agent_timeout_seconds)
        case "approval":
            has_rejected = any(e.branch == "rejected" for e in graph.outgoing(i))
            return n.approval_node(i, d, parts.approvers.get(i), has_rejected, parts.approver_check)
        case "condition":
            return n.condition_node(i, d)
        case "switch":
            return n.switch_node(i, d)
        case "loop":
            return n.loop_start(i, d, config.max_loop_items)
        case "wait":
            return n.wait_node(i, d)
        case "tool":
            return n.tool_node(i, d, parts.tools[i], _guards(parts))
        case "transform":
            return n.transform_node(i, d)
        case "subworkflow":
            return n.subworkflow_node(i, d, parts.subworkflows[i])
        case "notify":
            if d.channel == "mail":
                tool, emails = parts.mail[i]
                return n.notify_node(i, d, recipients=(), mail=(tool, emails, _guards(parts)))
            return n.notify_node(i, d, recipients=parts.recipients[i], notifier=parts.notifier)
    raise GraphError(f"{node.name}: 실행할 수 없는 칸입니다.")  # pragma: no cover


def _guards(parts: Parts) -> n.ToolGuards:
    if parts.tool_guards is None:
        raise GraphError("툴 가드가 없어 툴·메일 칸을 실행할 수 없습니다.")
    return parts.tool_guards


def _next(node: EditorNode, graph: EditorGraph) -> Callable[[Mapping[str, Any]], list[EditorEdge]]:
    """칸이 끝난 뒤 나가는 연결. 갈래 칸이면 그 칸이 남긴 branch 의 것만."""
    out = graph.outgoing(node.id)
    if branches(node) is None:
        return lambda values: out
    return lambda values: [e for e in out if e.branch == (values.get(node.id) or {}).get("branch")]


def _coming(node_id: str, graph: EditorGraph) -> Callable[[Mapping[str, Any]], bool]:
    """지금 도는 칸 가운데 node_id 로 올 수 있는 것이 있는지. 지금 도는 칸은 바로 앞 차례에 끝난 노드(moved)의 다음 칸이다."""
    def coming(state: Mapping[str, Any]) -> bool:
        passed = {i for i, done in (state.get("passed") or {}).items() if done}
        running = set()
        for name in state.get("moved") or ():
            current, _, part = name.partition("__")
            node = graph.nodes[current]
            if name == _exit(node):
                running |= {e.target for e in _next(node, graph)(state.get("values") or {})} - passed
            else:  # 반복 칸의 항목을 도는 중이거나, 앞자리에서 기다리거나 막 지나갔다
                running.add(current)
        return any(node_id in graph.reach([i], skip=passed) for i in running - {node_id})

    return coming


def _reopened(node: EditorNode, graph: EditorGraph) -> Callable[[Mapping[str, Any]], set[str]]:
    """되돌아간 칸을 꼭 거쳐야 오는 칸은 갈래가 모두 다시 오므로, 먼저 온 갈래(wait=any)를 새로 받는다."""
    again = {e: {i for i in graph.joins & graph.reach([e.target]) if i not in graph.reach([graph.start], skip={e.target})}
             for e in graph.outgoing(node.id) if e in graph.back_edges}
    return lambda update: {i for e in _next(node, graph)(update.get("values") or {}) for i in again.get(e, ())}


def _fan_out(node: EditorNode):
    """반복 칸: 항목마다 Send. 항목이 없으면 바로 결과 모으기로."""
    def route(state: n.WorkflowState) -> list[Send] | str:
        items = n.lookup(node.data.items, state)
        if not items or not isinstance(items, list):  # 목록이 아닌 것은 목록을 낼 단계가 실패한 때뿐이다 (loop_start)
            return f"{node.id}{LOOP_DONE}"
        shared = {key: state.get(key) for key in ("inputs", *n.CARRIED)}
        return [Send(f"{node.id}{LOOP_ITEM}", {**shared, "loop": {"index": index, "item": item}})
                for index, item in enumerate(items)]

    return route


def compile_workflow(graph: EditorGraph, parts: Parts, *, config: WorkflowConfig,
                     checkpointer: BaseCheckpointSaver | None) -> CompiledStateGraph:
    """checkpointer=None 은 하위 워크플로 (부모의 체크포인터를 물려받는다)."""
    builder = StateGraph(n.WorkflowState, context_schema=RunContext)

    def add(name: str, node: EditorNode, run: n.Node) -> None:
        builder.add_node(name, n.marked(name, run, _reopened(node, graph) if name == _exit(node) else lambda update: ()))

    def leave(node: EditorNode) -> Callable[[n.WorkflowState], list[str] | str]:
        """다음 칸들. 이어진 칸이 없거나 멈췄으면 끝."""
        def route(state: n.WorkflowState) -> list[str] | str:
            if branches(node) is not None and state.get("stopped"):
                return END
            targets = {e.target: None for e in _next(node, graph)(state.get("values") or {})}
            return [f"{i}{JOIN}" if i in graph.joins else i for i in targets] or END

        return route

    for node in graph.nodes.values():
        add(node.id, node, _node(node, graph, parts, config))
        if node.id in graph.joins:
            name = f"{node.id}{JOIN}"
            builder.add_node(name, n.join_node(name, node.id, node.data.wait, _coming(node.id, graph)))
        if node.type == "loop":
            limit = asyncio.Semaphore(node.data.concurrency)
            add(f"{node.id}{LOOP_ITEM}", node, n.loop_item(node.id, node.data, parts.agents[node.id], limit,
                                                          config.agent_timeout_seconds))
            add(f"{node.id}{LOOP_DONE}", node, n.loop_done(node.id))
            builder.add_conditional_edges(node.id, _fan_out(node))
            builder.add_edge(f"{node.id}{LOOP_ITEM}", f"{node.id}{LOOP_DONE}")
        builder.add_conditional_edges(_exit(node), leave(node))
    builder.add_edge(START, graph.start)
    return builder.compile(checkpointer=checkpointer).with_config(recursion_limit=config.recursion_limit)
