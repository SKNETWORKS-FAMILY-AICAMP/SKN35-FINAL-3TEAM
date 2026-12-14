"""Run a stored workflow release with the active employee's permissions."""

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select

from agents.workflow.compiler import WorkflowGraph, compile_workflow
from agents.workflow.nodes import PublishedAgent
from app.services.agent_execution import AGENT_SPEC, AgentExecution
from app.services.agent_sharing import ShareDenied, ShareNotFound, can_use_agent
from app.services.runs import RunOutcome, SessionFactory
from core.models import ModelCatalog, load_catalog
from core.run_context import RunContext
from db.engine import session_scope
from db.models import AgentVersion, User, UserRole, Workflow, WorkflowRelease, WorkflowRun
from permission.contracts import Principal


def _max_input_grade(spec: dict, models: ModelCatalog) -> int | None:
    agent = AGENT_SPEC.validate_python(spec)
    used = [models.get(agent.model_id), *(models.get(sub.model_id or agent.model_id) for sub in agent.subagents)]
    return min((model.max_doc_grade or 0 for model in used if model.external), default=None)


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

        graph_spec = WorkflowGraph.model_validate(release.graph)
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
        graph = compile_workflow(graph_spec, agents, execution.checkpointer)
        roles = tuple((await session.scalars(select(UserRole.role).where(UserRole.user_id == user.id))).all())
        principal = Principal(login_id, roles, {"dept_id": user.dept_id, "position": user.position,
                                                "security_grade": user.security_grade, "job": user.job})
        run = WorkflowRun(workflow_id=workflow_id, release_no=release_no, user_id=user.id,
                          trigger="manual", status="running", inputs={"message": message})
        session.add(run)
        await session.flush()
        run_id = run.id
        await session.commit()

    thread_id = str(run_id)
    context = RunContext(principal, session_id=thread_id, run_id=thread_id)
    try:
        outcome = await execution.runner.start(graph, thread_id=thread_id, ctx=context, inputs={"message": message})
    except Exception:
        async with sessions() as session:
            run = await session.get(WorkflowRun, run_id)
            run.status = "failed"
            run.error = "워크플로 단계 실행에 실패했습니다."
            run.finished_at = datetime.now(timezone.utc)
            await session.commit()
        raise

    async with sessions() as session:
        run = await session.get(WorkflowRun, run_id)
        run.status = outcome.status
        run.output = {"reply": outcome.reply, "nodes": outcome.state.get("outputs", {})}
        if outcome.status == "completed":
            run.finished_at = datetime.now(timezone.utc)
        await session.commit()
    return run_id, outcome
