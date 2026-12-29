"""게시한 워크플로를 실행한 사람 권한으로 돌린다.

편집기 그래프(프론트 WorkflowGraph)를 저장한 그대로 두고, 실행할 때 agents/workflow/compiler.py 로 그래프를 만든다.
여기서는 칸이 가리키는 것을 DB·설정에서 찾는다: 에이전트 게시 버전, 승인자, 툴, 하위 워크플로, 알림 받는 사람.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from langchain_core.tools import BaseTool
from langgraph.graph.state import CompiledStateGraph
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agents.workflow import nodes as n
from agents.workflow.compiler import EditorGraph, GraphError, Parts, WorkflowConfig, compile_workflow, load_workflow_config
from agents.deep.builder import MissingTools, model_ids
from app.services.agent_drafts import resolve_agent_refs
from app.services.agent_execution import AGENT_SPEC, AgentExecution, with_attachment_reader
from app.services.agent_sharing import ShareDenied, ShareNotFound, can_use_agent
from app.services.attachments import for_message, unreadable_docs
from app.services.auth import principal_for
from app.services.run_steps import WorkflowLog
from app.services.runs import Ending, RunOutcome, Runner, SessionFactory
from app.services.uploads import attachment_context
from app.services.workflow_sharing import shared_release
from core.config import load_yaml
from core.models import ModelCatalog, load_catalog
from core.renamed_tools import renamed_tools
from core.run_context import RunContext, knowledge_of
from db.engine import session_scope
from db.models import AgentVersion, AuditLog, MailAccount, Notification, User, Workflow, WorkflowRelease, WorkflowRun
from permission.store import recipient_denial

UnsupportedGraph = GraphError  # 라우터가 422 로 돌려준다
AUTOMATIC = {"schedule": "예약 실행", "mail": "메일 자동 실행", "document": "문서 자동 실행"}  # 사람이 누르지 않고 저절로 도는 실행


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
    owner_id: int | None = None  # 워크플로를 만든 사람. 공유받은 사람이 돌려도 하위 워크플로는 만든 사람의 것을 부른다

    async def compile(self, workflow_id: UUID, spec: Mapping[str, Any], *, depth: int = 0, seen: tuple[UUID, ...] = (),
                      nested: bool = False) -> CompiledStateGraph:
        graph = EditorGraph.parse(spec)
        mail_tool = load_yaml("tools.yaml")["platform_mail"]["send"]  # 메일 알림 칸이 부르는 발송 도구
        files = {f.key: f.description or f.key for f in graph.inputs if f.type == "file"}
        parts = Parts(
            agents={node.id: await self._agent(node, files) for node in graph.of_type("agent", "loop")},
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

    async def _agent(self, node, files: Mapping[str, str]) -> n.PublishedAgent:
        """files: 이 워크플로가 받는 파일 입력 (key → 화면 이름). 시킬 일에 쓰면 채팅 첨부처럼 읽는 도구와 file_id 를 같이 준다."""
        d = node.data
        if not await can_use_agent(self.session, d.agent_id, self.user.login_id):
            raise ShareDenied(f"{node.name}: 이 에이전트를 실행할 권한이 없습니다.")
        spec = await self.session.scalar(select(AgentVersion.spec).where(
            AgentVersion.agent_id == d.agent_id, AgentVersion.version_no == d.version_no))
        if spec is None:
            raise ShareNotFound(f"{node.name}: 지정한 에이전트 게시 버전이 없습니다.")
        spec = await resolve_agent_refs(self.session, spec, self.user.login_id)
        used = set(n.TEMPLATE.findall(d.task))
        attached = [{"file_id": f"{{{{input.{key}}}}}", "filename": name} for key, name in files.items() if f"input.{key}" in used]
        if attached:
            spec = with_attachment_reader(spec, self.execution.tools)
        try:
            graph = self.execution.build(spec, nested=True, response_format=n.output_schema(node.id, d.outputs))
        except MissingTools as error:
            raise GraphError(f"{node.name}: {error}") from error
        return n.PublishedAgent(d.agent_id, graph, _max_input_grade(spec, self.models), knowledge_of(spec),
                                attachment_context(d.task, attached) if attached else None)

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
            raise _gone(node, tool_id, self.execution.tools)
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
            Workflow.owner_user_id == self.owner_id))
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

    def _delivery_log(self, user_ids: Sequence[int], run_id: str | None, envelope: Mapping[str, Any], action: str,
                      **result: Any) -> AuditLog:
        """남에게 보낸(또는 막은) 기록: 받는 사람과 읽은 문서 번호. 글 내용은 남기지 않는다."""
        return AuditLog(user_id=self.user.id, tool_name=action, run_id=UUID(run_id) if run_id else None,
                        context={"envelope": dict(envelope), "to_user_ids": list(user_ids)}, **result)

    async def _delivery_denial(self, session: AsyncSession, user_ids: Sequence[int], run_id: str | None,
                               envelope: Mapping[str, Any], action: str) -> str | None:
        """받는 사람이 볼 수 없는 문서를 읽은 실행이면 감사 기록(action)을 남기고 이유를 돌려준다. 보내도 되면 None."""
        others = [uid for uid in user_ids if uid != self.user.id]  # 본인은 이미 읽은 문서라 검사하지 않는다
        if not others or (denied := await recipient_denial(session, envelope, others, self.user.id, unreadable_docs)) is None:
            return None
        session.add(self._delivery_log(user_ids, run_id, envelope, action, event_type="tool_call", executed=False,
                                       decision=denied.decision.value, reason=denied.reason, rule_id=denied.rule_id))
        await session.commit()
        return denied.reason

    def _delivered(self, user_ids: Sequence[int], run_id: str | None, envelope: Mapping[str, Any], action: str) -> list[AuditLog]:
        """보낸 기록 (나에게만 보낸 것은 남기지 않는다)."""
        if all(uid == self.user.id for uid in user_ids):
            return []
        return [self._delivery_log(user_ids, run_id, envelope, action, event_type="delivery_sent", executed=True, tool_ok=True)]

    async def _check_approver(self, user_id: int, run_id: str | None, envelope: Mapping[str, Any]) -> None:
        async with self.sessions() as session:
            if reason := await self._delivery_denial(session, [user_id], run_id, envelope, "workflow_approval"):
                raise n.StepError(f"승인 요청: {reason} 승인자를 바꾸거나, 승인자에게 보일 설명에서 앞 단계 값을 빼 주세요.")
            session.add_all(self._delivered([user_id], run_id, envelope, "workflow_approval"))
            await session.commit()

    async def _notify(self, user_ids: Sequence[int], title: str, body: str, run_id: str | None,
                      envelope: Mapping[str, Any]) -> None:
        async with self.sessions() as session:
            if reason := await self._delivery_denial(session, user_ids, run_id, envelope, "notify_inbox"):
                raise n.StepError(f"알림: {reason}")
            session.add_all([Notification(user_id=uid, kind="workflow", title=title[:200], body=body,
                                          run_id=UUID(run_id) if run_id else None) for uid in user_ids])
            session.add_all(self._delivered(user_ids, run_id, envelope, "notify_inbox"))
            await session.commit()


def _gone(node, tool_id: str, tools: Mapping[str, BaseTool]) -> GraphError:
    """쓸 수 없는 도구. 다른 도구로 합쳤으면 무엇으로 바꿀지 알려 준다.
    에이전트와 달리 이름만 바꿔 부르지 않는다: 적어 둔 값과 결과의 모양이 달라 틀린 값으로 돌 수 있다."""
    now = tools.get(renamed_tools().get(tool_id, ""))
    hint = f" '{(now.metadata or {}).get('display_name') or now.name}' 도구로 바꾸고 넘길 값을 다시 채워 주세요." if now else ""
    return GraphError(f"{node.name}: 쓸 수 없는 툴입니다 ({tool_id}).{hint}")


def check_graph(graph: Mapping[str, Any], tools: Mapping[str, BaseTool]) -> None:
    """게시 전 검사: 모양과, 실행하면 꼭 실패할 값 (DB 를 보지 않는다). 안 되면 GraphError."""
    parsed = EditorGraph.parse(graph)
    parsed.check_values(tools)
    for node in parsed.of_type("tool"):
        if node.data.tool_id in renamed_tools():  # 없앤 도구. 연결이 잠시 끊긴 외부 도구는 막지 않는다
            raise _gone(node, node.data.tool_id, tools)


@dataclass(frozen=True)
class PreparedRun:
    run_id: UUID
    graph: CompiledStateGraph
    ctx: RunContext


async def _prepare(session: AsyncSession, user: User, workflow_id: UUID, graph: Mapping[str, Any], run_id: UUID,
                   execution: AgentExecution, sessions: SessionFactory, models: ModelCatalog | None) -> PreparedRun:
    owner_id = await session.scalar(select(Workflow.owner_user_id).where(Workflow.id == workflow_id))
    resolver = _Resolver(session, user, execution, models or load_catalog(), load_workflow_config(), sessions, owner_id)
    compiled = await resolver.compile(workflow_id, graph)
    principal = await principal_for(session, user)
    thread_id = str(run_id)
    return PreparedRun(run_id, compiled, RunContext(principal, session_id=thread_id, run_id=thread_id))


async def prepare_run(session: AsyncSession, workflow_id: UUID, user: User, graph: Mapping[str, Any], release_no: int,
                      inputs: Mapping[str, Any], execution: AgentExecution, *, trigger: str,
                      sessions: SessionFactory = session_scope, models: ModelCatalog | None = None) -> PreparedRun:
    """workflow_run 한 줄을 열고 그래프를 만든다 (커밋은 부른 쪽). 시험 실행은 초안 그래프를 같이 적어 둔다."""
    await _check_inputs(session, user, graph, inputs)
    run = WorkflowRun(workflow_id=workflow_id, release_no=release_no, user_id=user.id, trigger=trigger,
                      graph_snapshot=dict(graph) if trigger == "test" else None, status="running", inputs=dict(inputs))
    session.add(run)
    await session.flush()
    return await _prepare(session, user, workflow_id, graph, run.id, execution, sessions, models)


async def carry_over(session: AsyncSession, prepared: PreparedRun, source: WorkflowRun, node_ids: Collection[str]) -> dict[str, Any]:
    """한 칸만 돌리는 시험 실행이 지난 실행(source)에서 이어받을 상태: node_ids 칸의 값과, 그때 읽은 문서의 등급.
    등급은 그 실행 전체에서 가장 높은 것이라, 처음부터 돌릴 때보다 엄하게 볼 수는 있어도 느슨해지지는 않는다.
    값과 돈 시각은 새 실행 기록에도 남긴다 → 다음에는 이 실행 하나만 보고 또 이어 갈 수 있다 (커밋은 부른 쪽)."""
    state = (await prepared.graph.aget_state(Runner.config(str(source.id)))).values
    values = {key: value for key, value in (state.get("values") or {}).items() if key in node_ids}
    steps = (source.output or {}).get("steps") or {}
    run = await session.get(WorkflowRun, prepared.run_id)
    run.output = {"nodes": values, "steps": {key: steps[key] for key in values if key in steps}}
    return {**{key: state[key] for key in n.CARRIED if key in state}, "values": values}


async def open_workflow_run(
    workflow_id: UUID, release_no: int, login_id: str, inputs: Mapping[str, Any], execution: AgentExecution, *,
    sessions: SessionFactory = session_scope, models: ModelCatalog | None = None,
) -> PreparedRun:
    """게시본을 읽어 그래프를 만들고 workflow_run 한 줄을 연다 (실행은 하지 않는다)."""
    async with sessions() as session:
        user = await session.scalar(select(User).where(User.login_id == login_id, User.is_active))
        if user is None:
            raise ShareDenied("활성 사용자를 찾을 수 없습니다.")
        release = await session.scalar(select(WorkflowRelease).where(
            WorkflowRelease.workflow_id == workflow_id, WorkflowRelease.release_no == release_no))
        owner_id = await session.scalar(select(Workflow.owner_user_id).where(Workflow.id == workflow_id))
        if release is None or owner_id != user.id and await shared_release(session, workflow_id, user) != release_no:
            raise ShareNotFound("실행할 수 있는 워크플로 게시본이 없습니다.")
        prepared = await prepare_run(session, workflow_id, user, release.graph, release_no, inputs, execution,
                                     trigger="manual", sessions=sessions, models=models)
        await session.commit()
    return prepared


async def _check_inputs(session: AsyncSession, user: User, graph: Mapping[str, Any], inputs: Mapping[str, Any]) -> None:
    """사람이 값을 적어 시작하는 실행(직접·시험)의 입력 검사. 트리거 실행은 거치지 않는다 (제목이 빈 메일도 들어온다)."""
    fields = graph.get("inputs") or []
    if missing := [f["key"] for f in fields if f.get("key") not in inputs]:
        raise GraphError(f"실행 입력이 빠졌습니다: {', '.join(missing)}")
    files = []
    for f in fields:
        name, value = f.get("description") or f["key"], inputs[f["key"]]
        if value is None or not str(value).strip():
            raise GraphError(f"{name}: 값을 넣어 주세요.")
        if f.get("type") == "number":
            try:
                n.cast(value, "number")
            except ValueError as error:
                raise GraphError(f"{name}: 숫자만 적을 수 있습니다.") from error
        if f.get("type") == "file":
            if not str(value).isdecimal():
                raise GraphError(f"{name}: 파일을 붙여 주세요.")
            files.append(int(value))
    await for_message(session, files, user)  # 볼 수 있고 다 읽은 파일인지


async def run_graph(session: AsyncSession, run: WorkflowRun) -> dict | None:
    """그 실행이 돈 그래프. 시험 실행은 그때의 초안을 적어 두고, 나머지는 게시본을 본다."""
    return run.graph_snapshot or await session.scalar(select(WorkflowRelease.graph).where(
        WorkflowRelease.workflow_id == run.workflow_id, WorkflowRelease.release_no == run.release_no))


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
        graph = await run_graph(session, run)
        if graph is None:
            raise ShareNotFound("워크플로 게시본을 찾을 수 없습니다.")
        return await _prepare(session, user, run.workflow_id, graph, run_id, execution, sessions, models)


async def finish_workflow_run(run_id: UUID, outcome: RunOutcome | None, *, sessions: SessionFactory = session_scope,
                              error: str | None = None, log: WorkflowLog | None = None) -> None:
    """실행 결과를 workflow_run 에 적는다. outcome 이 없으면 실패(error: 직원에게 보일 이유), 있으면 outcome.ending() 대로.
    log: 이번에 돈 칸들의 기록. 저절로 돈 실행은 아무도 보고 있지 않으므로 끝나면 알림함에 넣는다."""
    async with sessions() as session:
        run = await session.get(WorkflowRun, run_id, with_for_update=True)
        if run is None or run.status == "cancelled":
            return
        ending = outcome.ending() if outcome else Ending("failed", error or "워크플로 단계 실행에 실패했습니다.")
        run.status, run.error = ending.status, ending.reason
        if run.status != "waiting":
            run.finished_at = datetime.now(timezone.utc)
        await record_steps(session, run, log, ending.node_id)
        if outcome is not None:
            run.output = {**(run.output or {}), "result": outcome.state.get("result") or {}, "reply": outcome.reply,
                          "nodes": outcome.state.get("values") or {}}
        if run.status != "waiting" and run.trigger in AUTOMATIC:
            session.add(await _result_notice(session, run))
        await session.commit()


async def record_steps(session: AsyncSession, run: WorkflowRun, log: WorkflowLog | None, stopped_id: str | None = None) -> None:
    """칸별 상태·시각과 어느 단계에서 멈추거나 실패했는지를 run.output 에 남긴다 (커밋은 부른 쪽)."""
    if log is not None:
        if run.status != "waiting":
            log.close(run.status)
        run.output = log.merge(run.output)
    steps = (run.output or {}).get("steps") or {}
    if run.status in ("failed", "cancelled"):
        broken = ("failed", "waiting") if run.status == "failed" else ("skipped", "waiting")  # 앞의 것부터. waiting: 승인 뒤 이어 가지 못함
        labels = {node["id"]: (node.get("data") or {}).get("label") or node["id"]
                  for node in (await run_graph(session, run) or {}).get("nodes") or []}
        # 지난 실행에서 이어받은 칸(carry_over)은 이번에 돈 것이 아니라 그래프에 없다
        stopped_id = stopped_id or next((key for state in broken for key, step in steps.items()
                                         if key in labels and step["status"] == state), None)
        run.output = {**(run.output or {}), "stopped_at": labels.get(stopped_id)}


async def _result_notice(session: AsyncSession, run: WorkflowRun) -> Notification:
    """저절로 돈 실행이 끝난 알림. 읽기 전에는 '안 본 결과'다 (routers/workflows.py auto_runs).
    결과 글은 고객 정보가 있을 수 있어 넣지 않는다. 누르면 그 실행의 결과가 열린다."""
    name = await session.scalar(select(Workflow.name).where(Workflow.id == run.workflow_id))
    status = shown_status(run)
    if status == "failed":
        step = (run.output or {}).get("stopped_at")
        where = f"워크플로의 ‘{step}’ 단계가 실패했습니다." if step else "워크플로를 끝까지 실행하지 못했습니다."
        ended, body = "실패했어요", f"‘{name}’ {where}\n이유: {run.error}"
    elif status == "completed":
        ended, body = "끝났어요", f"‘{name}’ 결과가 나왔습니다."
    else:
        ended, body = "반려로 끝났어요", f"‘{name}’ 승인이 반려됐습니다."
    return Notification(user_id=run.user_id, kind="workflow", title=f"‘{name}’ {AUTOMATIC[run.trigger]}이 {ended}", body=body, run_id=run.id,
                        payload={"workflow_id": str(run.workflow_id), "workflow_run_id": str(run.id),
                                 "workflow_run_status": status, "trigger": run.trigger})


def shown_status(run: WorkflowRun) -> str:
    """화면에 보일 실행 상태."""
    return "rejected" if rejected(run) else run.status


def rejected(run: WorkflowRun) -> bool:
    """승인 칸이 반려(기한 지남 포함)로 끝난 실행인지. 반려 갈래로 끝까지 가도 '완료'가 아니라 '반려됨'으로 보인다."""
    values = (run.output or {}).get("nodes") or {} if run.status in ("completed", "cancelled") else {}
    if run.graph_snapshot:  # 시험 실행: 지난 실행에서 이어받은 칸(carry_over)은 빼고 본다
        values = {node["id"]: values.get(node["id"]) for node in run.graph_snapshot.get("nodes") or []}
    return any(isinstance(value, Mapping) and "outcome" in value and value.get("branch") == "rejected" for value in values.values())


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
