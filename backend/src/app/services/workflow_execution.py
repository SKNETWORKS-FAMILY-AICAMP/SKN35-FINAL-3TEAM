"""Run a stored workflow release with the active employee's permissions.

편집기 그래프(프론트 WorkflowGraph: start·end·agent·note … 노드)를 저장한 그대로 두고, 실행할 때 엔진 그래프
(agents/workflow/compiler.py: 에이전트 순차 연결)로 바꾼다. 엔진이 아직 못 돌리는 노드가 있으면 UnsupportedGraph.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from langgraph.graph.state import CompiledStateGraph
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agents.workflow.compiler import WorkflowGraph, compile_workflow
from agents.workflow.nodes import PublishedAgent
from app.services.agent_execution import AGENT_SPEC, AgentExecution
from app.services.agent_sharing import ShareDenied, ShareNotFound, can_use_agent
from app.services.auth import principal_for
from app.services.runs import RunOutcome, SessionFactory
from core.models import ModelCatalog, load_catalog
from core.run_context import RunContext
from db.engine import session_scope
from db.models import AgentVersion, User, Workflow, WorkflowRelease, WorkflowRun

# 엔진이 지금 돌릴 수 있는 편집기 노드. start·end·note 는 엔진 그래프에서 빠지고 agent 만 남는다.
RUNNABLE_NODES = frozenset({"start", "end", "note", "agent"})


class UnsupportedGraph(ValueError):
    """엔진이 아직 돌릴 수 없는 그래프 (노드 종류·연결 모양)."""


def engine_graph(graph: Mapping[str, Any]) -> WorkflowGraph:
    """편집기 그래프 → 엔진 그래프. 이미 엔진 모양({kind: agent})이면 그대로 읽는다."""
    nodes = list(graph.get("nodes") or [])
    if nodes and all("kind" in node for node in nodes):
        return WorkflowGraph.model_validate(graph)
    # 화면에 보이는 노드 이름으로 알려 준다 (이름이 없으면 종류)
    unsupported = [(node.get("data") or {}).get("label") or str(node.get("type"))
                   for node in nodes if node.get("type") not in RUNNABLE_NODES]
    if unsupported:
        raise UnsupportedGraph(f"아직 실행 엔진이 지원하지 않는 노드가 있습니다: {', '.join(dict.fromkeys(unsupported))}")
    agents = {node["id"]: node["data"] for node in nodes if node.get("type") == "agent"}
    if not agents:
        raise UnsupportedGraph("에이전트 노드가 하나 이상 있어야 합니다.")
    try:
        spec = WorkflowGraph.model_validate({
            "nodes": [{"id": node_id, "kind": "agent", "agent_id": data["agent_id"], "version_no": data["version_no"]}
                      for node_id, data in agents.items()],
            "edges": [{"source": edge["source"], "target": edge["target"]} for edge in graph.get("edges") or []
                      if edge["source"] in agents and edge["target"] in agents],
        })
        spec.ordered_nodes()
    except ValueError as error:
        raise UnsupportedGraph(str(error)) from error
    return spec


def bookend_nodes(graph: Mapping[str, Any]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """편집기의 시작·종료 노드 id. 엔진 그래프엔 없어서 실행 화면에는 따로 알린다."""
    nodes = graph.get("nodes") or []
    return (tuple(node["id"] for node in nodes if node.get("type") == "start"),
            tuple(node["id"] for node in nodes if node.get("type") == "end"))


def workflow_message(inputs: Mapping[str, Any]) -> str:
    """실행 입력 → 첫 에이전트에게 줄 요청 한 덩어리 (엔진은 지금 글 하나만 받는다)."""
    if len(inputs) == 1:
        return str(next(iter(inputs.values())))
    return "\n".join(f"{key}: {value}" for key, value in inputs.items())


def _max_input_grade(spec: dict, models: ModelCatalog) -> int | None:
    agent = AGENT_SPEC.validate_python(spec)
    used = [models.get(agent.model_id), *(models.get(sub.model_id or agent.model_id) for sub in agent.subagents)]
    return min((model.max_doc_grade or 0 for model in used if model.external), default=None)


async def _compile(session: AsyncSession, spec: dict, login_id: str, execution: AgentExecution,
                   models: ModelCatalog) -> CompiledStateGraph:
    graph_spec = engine_graph(spec)
    agents = {}
    for node in graph_spec.ordered_nodes():
        if not await can_use_agent(session, node.agent_id, login_id):
            raise ShareDenied(f"{node.id}: 이 에이전트를 실행할 권한이 없습니다.")
        spec = await session.scalar(select(AgentVersion.spec).where(
            AgentVersion.agent_id == node.agent_id, AgentVersion.version_no == node.version_no,
        ))
        if spec is None:
            raise ShareNotFound(f"{node.id}: 지정한 에이전트 게시 버전이 없습니다.")
        agents[node.id] = PublishedAgent(node.agent_id, execution.build(spec, nested=True),
                                         _max_input_grade(spec, models))
    return compile_workflow(graph_spec, agents, execution.checkpointer)


@dataclass(frozen=True)
class PreparedRun:
    run_id: UUID
    graph: CompiledStateGraph
    ctx: RunContext
    starts: tuple[str, ...] = ()  # 편집기 시작 노드 (실행을 시작하면 완료로 알린다)
    ends: tuple[str, ...] = ()  # 편집기 종료 노드 (실행이 끝나면 완료로 알린다)


async def prepare_run(session: AsyncSession, workflow_id: UUID, user: User, spec: dict, release_no: int,
                      inputs: Mapping[str, Any], execution: AgentExecution, *, trigger: str,
                      models: ModelCatalog | None = None) -> PreparedRun:
    graph = await _compile(session, spec, user.login_id, execution, models or load_catalog())
    principal = await principal_for(session, user)
    run = WorkflowRun(workflow_id=workflow_id, release_no=release_no, user_id=user.id, trigger=trigger,
                      graph_snapshot=spec if trigger == "test" else None, status="running", inputs=dict(inputs))
    session.add(run)
    await session.flush()
    thread_id = str(run.id)
    return PreparedRun(run.id, graph, RunContext(principal, session_id=thread_id, run_id=thread_id),
                       *bookend_nodes(spec))


async def open_workflow_run(
    workflow_id: UUID, release_no: int, login_id: str, inputs: Mapping[str, Any], execution: AgentExecution, *,
    sessions: SessionFactory = session_scope, models: ModelCatalog | None = None,
) -> PreparedRun:
    """게시본을 읽어 그래프를 만들고 workflow_run 한 줄을 연다 (실행은 하지 않는다)."""
    models = models or load_catalog()
    async with sessions() as session:
        user = await session.scalar(select(User).where(User.login_id == login_id, User.is_active))
        if user is None:
            raise ShareDenied("활성 사용자를 찾을 수 없습니다.")
        release = await session.scalar(select(WorkflowRelease).join(Workflow).where(
            WorkflowRelease.workflow_id == workflow_id, WorkflowRelease.release_no == release_no,
            Workflow.owner_user_id == user.id,
        ))
        if release is None:
            raise ShareNotFound("실행할 수 있는 워크플로 게시본이 없습니다.")
        prepared = await prepare_run(session, workflow_id, user, release.graph, release_no, inputs,
                                     execution, trigger="manual", models=models)
        await session.commit()
    return prepared


async def reopen_workflow_run(
    run_id: UUID, execution: AgentExecution, *, sessions: SessionFactory = session_scope, models: ModelCatalog | None = None,
) -> PreparedRun:
    """승인으로 멈춘 실행을 이어 가려고, 처음 실행한 사람 권한으로 같은 그래프를 다시 만든다."""
    models = models or load_catalog()
    async with sessions() as session:
        run = await session.get(WorkflowRun, run_id)
        if run is None:
            raise ShareNotFound("워크플로 실행을 찾을 수 없습니다.")
        user = await session.get(User, run.user_id)
        if user is None or not user.is_active:
            raise ShareDenied("활성 사용자를 찾을 수 없습니다.")
        spec = run.graph_snapshot
        if spec is None:
            spec = await session.scalar(select(WorkflowRelease.graph).where(
                WorkflowRelease.workflow_id == run.workflow_id, WorkflowRelease.release_no == run.release_no))
        if spec is None:
            raise ShareNotFound("워크플로 게시본을 찾을 수 없습니다.")
        graph = await _compile(session, spec, user.login_id, execution, models)
        principal = await principal_for(session, user)
    thread_id = str(run_id)
    return PreparedRun(run_id, graph, RunContext(principal, session_id=thread_id, run_id=thread_id),
                       *bookend_nodes(spec))


async def finish_workflow_run(run_id: UUID, outcome: RunOutcome | None, *, sessions: SessionFactory = session_scope) -> None:
    """실행 결과를 workflow_run 에 적는다. outcome 이 없으면 실패."""
    async with sessions() as session:
        run = await session.get(WorkflowRun, run_id)
        if outcome is None:
            run.status = "failed"
            run.error = "워크플로 단계 실행에 실패했습니다."
        else:
            run.status = outcome.status
            run.output = {"reply": outcome.reply, "nodes": outcome.state.get("outputs", {})}
        if run.status != "waiting":
            run.finished_at = datetime.now(timezone.utc)
        await session.commit()


async def run_workflow(
    workflow_id: UUID,
    release_no: int,
    login_id: str,
    message: str,
    execution: AgentExecution,
    *,
    sessions: SessionFactory = session_scope,
    models: ModelCatalog | None = None,
) -> tuple[UUID, RunOutcome]:
    """Load the employee's release, then start a new run of its pinned agent versions."""
    prepared = await open_workflow_run(workflow_id, release_no, login_id, {"message": message}, execution,
                                       sessions=sessions, models=models)
    try:
        outcome = await execution.runner.start(prepared.graph, thread_id=str(prepared.run_id), ctx=prepared.ctx,
                                               inputs={"message": message})
    except Exception:
        await finish_workflow_run(prepared.run_id, None, sessions=sessions)
        raise
    await finish_workflow_run(prepared.run_id, outcome, sessions=sessions)
    return prepared.run_id, outcome
