"""Run a published agent as one workflow step."""

from dataclasses import dataclass, replace
from typing import NotRequired, TypedDict

from langchain_core.messages import AIMessage
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from core.run_context import RunContext


class WorkflowState(TypedDict):
    message: str
    outputs: NotRequired[dict[str, str]]
    messages: NotRequired[list[AIMessage]]
    doc_label: NotRequired[int | None]
    doc_sources: NotRequired[list[str]]


@dataclass(frozen=True)
class PublishedAgent:
    agent_id: int
    graph: CompiledStateGraph
    max_input_grade: int | None = None


def agent_step(node_id: str, agent: PublishedAgent, previous_id: str | None):
    async def run(state: WorkflowState, runtime: Runtime[RunContext]) -> dict:
        grade = state.get("doc_label")
        if grade is not None and agent.max_input_grade is not None and grade > agent.max_input_grade:
            raise ValueError(f"{node_id}: 앞 단계의 문서 등급을 이 모델에 전달할 수 없습니다.")

        outputs = state.get("outputs", {})
        message = state["message"] if previous_id is None else outputs[previous_id]
        inputs = {"messages": [("user", message)], "doc_label": grade,
                  "doc_sources": state.get("doc_sources", [])}
        # LangGraph supplies the parent checkpointer and a separate namespace to the nested graph.
        result = await agent.graph.ainvoke(inputs, context=replace(runtime.context, agent_id=str(agent.agent_id)))
        reply = next((msg for msg in reversed(result["messages"])
                      if isinstance(msg, AIMessage) and not msg.tool_calls), None)
        if reply is None:
            raise ValueError(f"{node_id}: 다음 단계로 전달할 답변이 없습니다.")
        grades = [value for value in (grade, result.get("doc_label")) if value is not None]
        return {
            "outputs": {**outputs, node_id: str(reply.text)},
            "messages": [reply],
            "doc_label": max(grades, default=None),
            "doc_sources": sorted(set(state.get("doc_sources", [])) | set(result.get("doc_sources", []))),
        }

    return run
