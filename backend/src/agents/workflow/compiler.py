"""저장한 워크플로(편집기 그래프) → LangGraph StateGraph.

  EditorGraph.parse(graph)  모양 검사만 (DB 없이). 게시할 때 부른다
  compile_workflow(graph, parts, …)  실행 그래프. 에이전트·승인자·툴·하위 워크플로는 서비스가 찾아 parts 로 넘긴다

연결 규칙
- 시작 칸은 하나. 메모 칸과 메모에 닿은 연결은 실행에서 빠진다.
- 승인(approved/rejected)·조건(true/false)·다중 분기(case id/default) 칸에서 나가는 연결은 갈래 이름이 있어야 한다.
  고른 갈래에 이어진 칸이 없으면 그 길은 끝난다.
- 나머지 칸에서 여러 칸으로 이으면 모두 동시에 돈다 (병렬 칸은 이것을 보이게 하는 칸).
- 합류 칸 wait=all 은 들어오는 갈래가 모두 끝나야 지나간다. 그래서 바로 앞에 갈래를 고르는 칸을 둘 수 없고,
  고른 갈래에 따라 일부만 오게 되는 연결도 막는다.
- 되돌아가는 연결(반려 → 다시 작성)은 된다. 끝없이 돌지 않게 recursion_limit 으로 막는다.
- 한 갈래가 승인·대기로 멈추면 그 단계가 끝날 때 실행 전체가 멈췄다가, 결정이 오면 함께 이어 간다 (LangGraph interrupt).
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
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
            if node.type == "merge" and node.data.wait == "all":
                for edge in self.incoming(node.id):
                    if branches(self.nodes[edge.source]) is not None:
                        raise GraphError(f"{node.name}: '모두 기다림' 합류 바로 앞에는 갈래를 고르는 칸을 둘 수 없습니다.")
            if node.type == "switch" and len({c.id for c in node.data.cases} | {"default"}) != len(node.data.cases) + 1:
                raise GraphError(f"{node.name}: 분기 id 가 겹치거나 default 를 썼습니다.")
        reached = self._reach([self.start])
        if missing := [self.nodes[i].name for i in self.nodes if i not in reached]:
            raise GraphError(f"시작 칸에서 이어지지 않은 칸이 있습니다: {', '.join(missing)}")
        for node in self.of_type("merge"):
            if node.data.wait == "all":
                self._check_merge_all(node)

    def _check_merge_all(self, merge: EditorNode) -> None:
        """갈래를 고르는 칸 때문에 합치기로 일부만 오는 길이 있는지. 다 오지 않으면 뒤 칸이 돌지 않은 채 실행이 끝난다.
        고른 갈래와 상관없이 같은 칸들이 오거나, 전부 오거나 하나도 안 오면 괜찮다."""
        lanes = frozenset(e.source for e in self.incoming(merge.id))
        for node in self.nodes.values():
            arrivals = set()
            for branch in branches(node) or ():
                targets = [e.target for e in self.outgoing(node.id) if e.branch == branch]
                if node.type == "approval" and branch == "rejected" and not targets:
                    continue  # 반려를 잇지 않으면 실행 전체를 멈춘다
                arrivals.add(lanes & self._reach(targets, stop=merge.id))
            if len(arrivals) > 1 and arrivals - {frozenset(), lanes}:
                raise GraphError(f"{merge.name}: '{node.name}'에서 고른 갈래만 오기 때문에 모든 갈래를 기다리면 뒤 칸이 실행되지 않습니다. "
                                 "기다리는 방식을 '먼저 끝난 갈래로 바로'로 바꾸거나 연결을 고쳐 주세요.")

    def _reach(self, start: Iterable[str], stop: str | None = None) -> set[str]:
        """start 에서 이어서 갈 수 있는 칸들 (start 포함). stop 칸 뒤로는 가지 않는다."""
        reached, todo = set(), list(start)
        while todo:
            current = todo.pop()
            if current not in reached:
                reached.add(current)
                todo += [e.target for e in self.outgoing(current)] if current != stop else []
        return reached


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
_FIELDS = {"task": "시킬 일", "agent_id": "에이전트", "version_no": "버전", "items": "목록"}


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


def loop_ids(graph: CompiledStateGraph) -> frozenset[str]:
    """컴파일된 그래프에서 반복 칸 id 들 (진행 표시가 항목 처리 중에 칸을 끝났다고 보지 않게)."""
    return frozenset(name.removesuffix(LOOP_ITEM) for name in graph.nodes if name.endswith(LOOP_ITEM))


def _exit(node: EditorNode) -> str:
    """그 칸을 다 돈 뒤 다음으로 넘어가는 그래프 노드 이름 (반복 칸은 결과를 모으는 노드)."""
    return f"{node.id}{LOOP_DONE}" if node.type == "loop" else node.id


def _node(node: EditorNode, graph: EditorGraph, parts: Parts, config: WorkflowConfig) -> n.Node:
    d, i = node.data, node.id
    match node.type:
        case "start" | "parallel":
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
        case "merge":
            return n.merge_node(i)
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


def _router(node: EditorNode, graph: EditorGraph):
    """갈래 칸: 그 칸이 남긴 branch 로 다음 칸들을 고른다. 이어진 칸이 없거나 멈췄으면 끝."""
    targets: dict[str, list[str]] = defaultdict(list)
    for edge in graph.outgoing(node.id):
        targets[edge.branch].append(edge.target)

    def route(state: n.WorkflowState) -> list[str] | str:
        if state.get("stopped"):
            return END
        branch = ((state.get("values") or {}).get(node.id) or {}).get("branch")
        return targets.get(branch) or END

    return route


def _first_arrival(node: EditorNode, targets: list[str]):
    def route(state: n.WorkflowState) -> list[str] | str:
        arrivals = ((state.get("values") or {}).get(node.id) or {}).get("arrivals", 0)
        return (targets or END) if arrivals == 1 else END

    return route


def _fan_out(node: EditorNode):
    """반복 칸: 항목마다 Send. 항목이 없으면 바로 결과 모으기로."""
    def route(state: n.WorkflowState) -> list[Send] | str:
        items = n.lookup(node.data.items, state)
        if not items:
            return f"{node.id}{LOOP_DONE}"
        shared = {key: state.get(key) for key in ("inputs", *n.CARRIED)}
        return [Send(f"{node.id}{LOOP_ITEM}", {**shared, "loop": {"index": index, "item": item}})
                for index, item in enumerate(items)]

    return route


def compile_workflow(graph: EditorGraph, parts: Parts, *, config: WorkflowConfig,
                     checkpointer: BaseCheckpointSaver | None) -> CompiledStateGraph:
    """checkpointer=None 은 하위 워크플로 (부모의 체크포인터를 물려받는다)."""
    builder = StateGraph(n.WorkflowState, context_schema=RunContext)
    for node in graph.nodes.values():
        builder.add_node(node.id, _node(node, graph, parts, config))
        if node.type == "loop":
            limit = asyncio.Semaphore(node.data.concurrency)
            builder.add_node(f"{node.id}{LOOP_ITEM}", n.loop_item(node.id, node.data, parts.agents[node.id], limit,
                                                                       config.agent_timeout_seconds))
            builder.add_node(f"{node.id}{LOOP_DONE}", n.loop_done(node.id))
            builder.add_conditional_edges(node.id, _fan_out(node))
            builder.add_edge(f"{node.id}{LOOP_ITEM}", f"{node.id}{LOOP_DONE}")
    builder.add_edge(START, graph.start)

    def waits_for_all(target: str) -> bool:
        node = graph.nodes[target]
        return node.type == "merge" and node.data.wait == "all"

    for node in graph.nodes.values():
        out = graph.outgoing(node.id)
        if branches(node) is not None:
            builder.add_conditional_edges(_exit(node), _router(node, graph))
            continue
        targets = [e.target for e in out if not waits_for_all(e.target)]
        if node.type == "merge" and node.data.wait == "any":
            builder.add_conditional_edges(node.id, _first_arrival(node, targets))
            continue
        for target in targets:
            builder.add_edge(_exit(node), target)
        if not out:
            builder.add_edge(_exit(node), END)
    for node in graph.nodes.values():
        if waits_for_all(node.id):
            sources = [_exit(graph.nodes[e.source]) for e in graph.incoming(node.id)]
            if sources:
                builder.add_edge(sources if len(sources) > 1 else sources[0], node.id)
    return builder.compile(checkpointer=checkpointer).with_config(recursion_limit=config.recursion_limit)
