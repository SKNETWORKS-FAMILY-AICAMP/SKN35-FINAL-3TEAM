"""게시한 워크플로를 실행한 사람 권한으로 돌린다.

편집기 그래프(프론트 WorkflowGraph)를 저장한 그대로 두고, 실행할 때 agents/workflow/compiler.py 로 그래프를 만든다.
여기서는 칸이 가리키는 것을 DB·설정에서 찾는다: 에이전트 게시 버전, 승인자, 툴, 하위 워크플로, 알림 받는 사람.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from langgraph.graph.state import CompiledStateGraph
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agents.workflow import nodes as n
from agents.workflow.compiler import EditorGraph, GraphError, Parts, WorkflowConfig, compile_workflow, load_workflow_config
from agents.deep.builder import model_ids
from app.services.agent_drafts import resolve_agent_refs
from app.services.agent_execution import AGENT_SPEC, AgentExecution
from app.services.agent_sharing import ShareDenied, ShareNotFound, can_use_agent
from app.services.auth import principal_for
from app.services.runs import RunOutcome, SessionFactory
from core.config import load_yaml
from core.models import ModelCatalog, load_catalog
from core.run_context import RunContext, knowledge_of
from db.engine import session_scope
from db.models import AgentVersion, AuditLog, MailAccount, Notification, User, Workflow, WorkflowRelease, WorkflowRun
from permission.store import recipient_grade_denial

UnsupportedGraph = GraphError  # 라우터가 422 로 돌려준다


def _max_input_grade(spec: dict, models: ModelCatalog) -> int | None:
    used = [models.get(model_id) for model_id in model_ids(AGENT_SPEC.validate_python(spec))]
    return min((model.max_doc_grade or 0 for model in used if model.external), default=None)


@dataclass(frozen=True)
class _Resolver:
    session: AsyncSession
    user: User
    execution: AgentExecution
    models: ModelCatalog
    config: WorkflowConfig
    sessions: SessionFactory

    async def compile(self, workflow_id: UUID, spec: Mapping[str, Any], *, depth: int = 0, seen: tuple[UUID, ...] = (),
                      nested: bool = False) -> CompiledStateGraph:
        graph = EditorGraph.parse(spec)
        mail_tool = load_yaml("tools.yaml")["platform_mail"]["send"]  # 메일 알림 칸이 부르는 발송 도구
        parts = Parts(
            agents={node.id: await self._agent(node) for node in graph.of_type("agent", "loop")},
            approvers={node.id: await self._login(node, node.data.approver_user_id) for node in graph.of_type("approval")},
            tools={node.id: self._tool(node, node.data.tool_id) for node in graph.of_type("tool")},
            tool_guards=self.execution.tool_middleware,
            subworkflows={node.id: await self._child(node, depth, (*seen, workflow_id))
                          for node in graph.of_type("subworkflow")},
            recipients={node.id: await self._recipients(node) for node in graph.of_type("notify")
                        if node.data.channel == "inbox"},
            mail={node.id: (self._tool(node, mail_tool), await self._emails(node)) for node in graph.of_type("notify")
                  if node.data.channel == "mail"},
            notifier=self._notify,
            approver_check=self._check_approver,
        )
        return compile_workflow(graph, parts, config=self.config,
                                checkpointer=None if nested else self.execution.checkpointer)

    async def _agent(self, node) -> n.PublishedAgent:
        d = node.data
        if not await can_use_agent(self.session, d.agent_id, self.user.login_id):
            raise ShareDenied(f"{node.name}: 이 에이전트를 실행할 권한이 없습니다.")
        spec = await self.session.scalar(select(AgentVersion.spec).where(
            AgentVersion.agent_id == d.agent_id, AgentVersion.version_no == d.version_no))
        if spec is None:
            raise ShareNotFound(f"{node.name}: 지정한 에이전트 게시 버전이 없습니다.")
        spec = await resolve_agent_refs(self.session, spec, self.user.login_id)
        graph = self.execution.build(spec, nested=True, response_format=n.output_schema(node.id, d.outputs))
        return n.PublishedAgent(d.agent_id, graph, _max_input_grade(spec, self.models), knowledge_of(spec))

    async def _login(self, node, user_id: int | None) -> str | None:
        if user_id is None:
            return None
        login = await self.session.scalar(select(User.login_id).where(User.id == user_id, User.is_active))
        if login is None:
            raise GraphError(f"{node.name}: 승인자를 찾을 수 없습니다.")
        return login

    def _tool(self, node, tool_id: str):
        tool = self.execution.tools.get(tool_id)
        if tool is None:
            raise GraphError(f"{node.name}: 쓸 수 없는 툴입니다 ({tool_id}).")
        return tool

    async def _child(self, node, depth: int, seen: tuple[UUID, ...]) -> CompiledStateGraph:
        if depth + 1 > self.config.max_subworkflow_depth:
            raise GraphError(f"{node.name}: 하위 워크플로는 {self.config.max_subworkflow_depth}단계까지만 부를 수 있습니다.")
        try:
            workflow_id = UUID(node.data.workflow_id)
        except ValueError as error:
            raise GraphError(f"{node.name}: 하위 워크플로 id 가 올바르지 않습니다.") from error
        if workflow_id in seen:
            raise GraphError(f"{node.name}: 자기 자신을 하위 워크플로로 부를 수 없습니다.")
        release = await self.session.scalar(select(WorkflowRelease).join(Workflow).where(
            WorkflowRelease.workflow_id == workflow_id, WorkflowRelease.release_no == node.data.release_no,
            Workflow.owner_user_id == self.user.id))
        if release is None:
            raise ShareNotFound(f"{node.name}: 실행할 수 있는 하위 워크플로 게시본이 없습니다.")
        return await self.compile(workflow_id, release.graph, depth=depth + 1, seen=seen, nested=True)

    async def _recipients(self, node) -> Sequence[int]:
        ids = list(node.data.to_user_ids) or [self.user.id]
        found = set((await self.session.scalars(select(User.id).where(User.id.in_(ids), User.is_active))).all())
        if missing := [i for i in ids if i not in found]:
            raise GraphError(f"{node.name}: 받는 사람을 찾을 수 없습니다 ({', '.join(map(str, missing))}).")
        return ids

    async def _emails(self, node) -> Sequence[str]:
        ids = await self._recipients(node)
        rows = dict((await self.session.execute(select(MailAccount.owner_user_id, MailAccount.email)
                                                .where(MailAccount.owner_user_id.in_(ids)))).all())
        if missing := [i for i in ids if i not in rows]:
            raise GraphError(f"{node.name}: 메일 계정을 연결하지 않은 받는 사람이 있습니다 ({', '.join(map(str, missing))}).")
        return [rows[i] for i in ids]

    async def _grade_denial(self, user_ids: Sequence[int], run_id: str | None, envelope: Mapping[str, Any],
                            action: str) -> str | None:
        """읽은 문서의 등급이 받는 사람보다 높으면 감사 기록(action)을 남기고 이유를 돌려준다. 보여도 되면 None."""
        others = [uid for uid in user_ids if uid != self.user.id]  # 본인은 이미 읽은 문서라 검사하지 않는다
        if not others:
            return None
        async with self.sessions() as session:
            grades = (await session.scalars(select(User.security_grade).where(User.id.in_(others)))).all()
            if not grades or (denied := recipient_grade_denial(envelope, grades)) is None:
                return None
            session.add(AuditLog(event_type="tool_call", user_id=self.user.id, tool_name=action,
                                 run_id=UUID(run_id) if run_id else None, decision=denied.decision.value,
                                 reason=denied.reason, rule_id=denied.rule_id, executed=False,
                                 context={"envelope": dict(envelope), "to_user_ids": list(user_ids)}))
            await session.commit()
        return denied.reason

    async def _check_approver(self, user_id: int, run_id: str | None, envelope: Mapping[str, Any]) -> None:
        if reason := await self._grade_denial([user_id], run_id, envelope, "workflow_approval"):
            raise n.StepError(f"승인 요청: {reason} 승인자를 바꾸거나, 승인자에게 보일 설명에서 앞 단계 값을 빼 주세요.")

    async def _notify(self, user_ids: Sequence[int], title: str, body: str, run_id: str | None,
                      envelope: Mapping[str, Any]) -> None:
        if reason := await self._grade_denial(user_ids, run_id, envelope, "notify_inbox"):
            raise n.StepError(f"알림: {reason}")
        async with self.sessions() as session:
            session.add_all([Notification(user_id=uid, kind="workflow", title=title[:200], body=body,
                                          run_id=UUID(run_id) if run_id else None) for uid in user_ids])
            await session.commit()


def check_graph(graph: Mapping[str, Any]) -> None:
    """게시 전 모양 검사 (DB 를 보지 않는다). 안 되면 GraphError."""
    EditorGraph.parse(graph)


@dataclass(frozen=True)
class PreparedRun:
    run_id: UUID
    graph: CompiledStateGraph
    ctx: RunContext


async def _prepare(session: AsyncSession, user: User, workflow_id: UUID, graph: Mapping[str, Any], run_id: UUID,
                   execution: AgentExecution, sessions: SessionFactory, models: ModelCatalog | None) -> PreparedRun:
    resolver = _Resolver(session, user, execution, models or load_catalog(), load_workflow_config(), sessions)
    compiled = await resolver.compile(workflow_id, graph)
    principal = await principal_for(session, user)
    thread_id = str(run_id)
    return PreparedRun(run_id, compiled, RunContext(principal, session_id=thread_id, run_id=thread_id))


async def prepare_run(session: AsyncSession, workflow_id: UUID, user: User, graph: Mapping[str, Any], release_no: int,
                      inputs: Mapping[str, Any], execution: AgentExecution, *, trigger: str,
                      sessions: SessionFactory = session_scope, models: ModelCatalog | None = None) -> PreparedRun:
    """workflow_run 한 줄을 열고 그래프를 만든다 (커밋은 부른 쪽). 시험 실행은 초안 그래프를 같이 적어 둔다."""
    _check_inputs(graph, inputs)
    run = WorkflowRun(workflow_id=workflow_id, release_no=release_no, user_id=user.id, trigger=trigger,
                      graph_snapshot=dict(graph) if trigger == "test" else None, status="running", inputs=dict(inputs))
    session.add(run)
    await session.flush()
    return await _prepare(session, user, workflow_id, graph, run.id, execution, sessions, models)


async def open_workflow_run(
    workflow_id: UUID, release_no: int, login_id: str, inputs: Mapping[str, Any], execution: AgentExecution, *,
    sessions: SessionFactory = session_scope, models: ModelCatalog | None = None,
) -> PreparedRun:
    """게시본을 읽어 그래프를 만들고 workflow_run 한 줄을 연다 (실행은 하지 않는다)."""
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
        prepared = await prepare_run(session, workflow_id, user, release.graph, release_no, inputs, execution,
                                     trigger="manual", sessions=sessions, models=models)
        await session.commit()
    return prepared


def _check_inputs(graph: Mapping[str, Any], inputs: Mapping[str, Any]) -> None:
    if missing := [f["key"] for f in graph.get("inputs") or [] if f.get("key") not in inputs]:
        raise GraphError(f"실행 입력이 빠졌습니다: {', '.join(missing)}")


async def reopen_workflow_run(
    run_id: UUID, execution: AgentExecution, *, sessions: SessionFactory = session_scope, models: ModelCatalog | None = None,
) -> PreparedRun:
    """승인·대기로 멈춘 실행을 이어 가려고, 처음 실행한 사람 권한으로 같은 그래프를 다시 만든다."""
    async with sessions() as session:
        run = await session.get(WorkflowRun, run_id)
        if run is None:
            raise ShareNotFound("워크플로 실행을 찾을 수 없습니다.")
        user = await session.get(User, run.user_id)
        if user is None or not user.is_active:
            raise ShareDenied("활성 사용자를 찾을 수 없습니다.")
        graph = run.graph_snapshot  # 시험 실행은 그때의 초안 그래프를 적어 둔다
        if graph is None:
            graph = await session.scalar(select(WorkflowRelease.graph).where(
                WorkflowRelease.workflow_id == run.workflow_id, WorkflowRelease.release_no == run.release_no))
        if graph is None:
            raise ShareNotFound("워크플로 게시본을 찾을 수 없습니다.")
        return await _prepare(session, user, run.workflow_id, graph, run_id, execution, sessions, models)


async def finish_workflow_run(run_id: UUID, outcome: RunOutcome | None, *, sessions: SessionFactory = session_scope,
                              error: str | None = None) -> None:
    """실행 결과를 workflow_run 에 적는다. outcome 이 없으면 실패(error: 직원에게 보일 이유), 반려로 멈췄으면 cancelled."""
    async with sessions() as session:
        run = await session.get(WorkflowRun, run_id, with_for_update=True)
        if run is None or run.status == "cancelled":
            return
        if outcome is None:
            run.status = "failed"
            run.error = error or "워크플로 단계 실행에 실패했습니다."
        else:
            stopped = outcome.state.get("stopped")
            run.status = "cancelled" if stopped and outcome.status == "completed" else outcome.status
            run.error = stopped.get("reason") if stopped else None
            run.output = {"result": outcome.state.get("result") or {}, "reply": outcome.reply,
                          "nodes": outcome.state.get("values") or {}}
        if run.status != "waiting":
            run.finished_at = datetime.now(timezone.utc)
        await session.commit()


async def run_workflow(
    workflow_id: UUID, release_no: int, login_id: str, inputs: Mapping[str, Any], execution: AgentExecution, *,
    sessions: SessionFactory = session_scope, models: ModelCatalog | None = None,
) -> tuple[UUID, RunOutcome]:
    """요청 안에서 끝까지 돌린다 (시험·스크립트용. 화면은 LiveRuns 로 뒤에서 돌린다)."""
    prepared = await open_workflow_run(workflow_id, release_no, login_id, inputs, execution,
                                       sessions=sessions, models=models)
    try:
        outcome = await execution.runner.start(prepared.graph, thread_id=str(prepared.run_id), ctx=prepared.ctx,
                                               inputs={"inputs": dict(inputs)})
    except Exception as error:
        await finish_workflow_run(prepared.run_id, None, sessions=sessions, error=n.error_text(error))
        raise
    await finish_workflow_run(prepared.run_id, outcome, sessions=sessions)
    return prepared.run_id, outcome
