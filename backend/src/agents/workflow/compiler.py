"""Compile a published workflow of sequential Deep Agent nodes."""

from collections.abc import Mapping
from typing import Literal

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ConfigDict, Field

from agents.workflow.nodes import PublishedAgent, WorkflowState, agent_step
from core.run_context import RunContext


class AgentNode(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
    kind: Literal["agent"]
    agent_id: int = Field(gt=0)
    version_no: int = Field(gt=0)


class Edge(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    source: str
    target: str


class WorkflowGraph(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    nodes: list[AgentNode] = Field(min_length=1)
    edges: list[Edge]

    def ordered_nodes(self) -> list[AgentNode]:
        nodes = {node.id: node for node in self.nodes}
        if len(nodes) != len(self.nodes) or nodes.keys() & {"message", "messages", "outputs", "doc_label", "doc_sources"}:
            raise ValueError("노드 ID는 서로 다르고 상태 필드 이름과 겹치지 않아야 합니다.")
        outgoing: dict[str, str] = {}
        incoming: set[str] = set()
        for edge in self.edges:
            if edge.source not in nodes or edge.target not in nodes:
                raise ValueError("연결에 존재하지 않는 노드가 있습니다.")
            if edge.source in outgoing or edge.target in incoming:
                raise ValueError("현재 워크플로는 분기·합류 없는 순차 연결만 지원합니다.")
            outgoing[edge.source] = edge.target
            incoming.add(edge.target)
        roots = nodes.keys() - incoming
        if len(roots) != 1:
            raise ValueError("워크플로 시작 노드는 하나여야 합니다.")
        ordered = []
        current = next(iter(roots))
        while current is not None:
            ordered.append(nodes[current])
            current = outgoing.get(current)
        if len(ordered) != len(nodes):
            raise ValueError("모든 노드는 시작 노드에서 순서대로 연결되어야 합니다.")
        return ordered


def compile_workflow(
    graph: WorkflowGraph, agents: Mapping[str, PublishedAgent], checkpointer: BaseCheckpointSaver,
):
    builder = StateGraph(WorkflowState, context_schema=RunContext)
    previous = None
    for node in graph.ordered_nodes():
        builder.add_node(node.id, agent_step(node.id, agents[node.id], previous))
        builder.add_edge(previous or START, node.id)
        previous = node.id
    builder.add_edge(previous, END)
    return builder.compile(checkpointer=checkpointer)
