"""Save, reopen and run workflows owned by the signed-in user."""

import asyncio
import json
import logging
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from fastapi.responses import StreamingResponse
from openai import APIConnectionError, APIError, APITimeoutError
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import func, select, update

from contracts.permission import Principal
from db.engine import session_scope
from db.models import Agent as AgentRow, AgentShareRequest, AgentTool, PrivateWorkflow, PrivateWorkflowRelease, WorkflowRun
from harness.workflow_runner import RECOVERABLE, WorkflowError, role_problem
from routers.deps import current_user, get_services
from routers.page_permissions import require_features
from services.container import AppServices
from services import agents as agent_rules
from services.db_stores import DbAgentStore, _audit_agent
from services.workflow_runs import WORKFLOW_PROMPT, RunRecorder, create_release, graph_tools, load_release, publish_agent, workflow_runner

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/workflows", tags=["workflows"])
NodeId = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,8}$")]
Text = Annotated[str, StringConstraints(max_length=4000)]
BRANCH_OUTPUTS = {
    "condition": {"true", "false"},
    "router": {"case_1", "case_2", "default"},
    "human_approval": {"approved", "rejected"},
}


class NodePosition(BaseModel):
    x: float = Field(ge=-1_000_000, le=1_000_000)
    y: float = Field(ge=-1_000_000, le=1_000_000)


class InputField(BaseModel):
    """시작 노드 입력 항목. 노드 프롬프트에서 {{input.name}} 으로 쓴다."""
    name: Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,39}$")]
    label: str = Field(default="", max_length=100)
    type: Literal["text", "paragraph", "number", "date", "select"] = "text"
    required: bool = False
    options: list[Annotated[str, StringConstraints(min_length=1, max_length=100)]] | None = Field(default=None, max_length=30)

    @model_validator(mode="after")
    def select_has_options(self):
        if self.type == "select" and not self.options:
            raise ValueError(f"선택형 입력 '{self.label or self.name}' 에는 선택지가 필요합니다.")
        return self


class NodeData(BaseModel):
    kind: Literal["start", "end", "llm", "agent", "tool", "condition", "router", "human_approval", "rag_search"]
    name: str = Field(max_length=100)
    description: str | None = Field(default=None, max_length=1000)
    minGrade: int | None = Field(default=None, ge=1, le=5)  # 옛 그래프 호환. 실행에서 읽지 않는다 (에이전트 등급 없음)
    # 결재선 역할 (에이전트 요소만): 조회·작성·검증·실행. harness/workflow_runner.py ROLE_EFFECTS
    role: Literal["lookup", "maker", "checker", "executor"] | None = None
    variable: str | None = Field(default=None, max_length=100)
    systemPrompt: Text | None = None
    prompt: Text | None = None
    argumentsTemplate: Text | None = None
    toolName: str | None = Field(default=None, max_length=200)
    expression: Text | None = None
    operator: Literal["==", "!=", "contains", "not_contains", ">", "<", ">=", "<="] | None = None
    compareValue: Text | None = None
    query: Text | None = None
    case1: str | None = Field(default=None, max_length=200)
    case2: str | None = Field(default=None, max_length=200)
    approvalMessage: Text | None = None
    inputs: list[InputField] | None = Field(default=None, max_length=20)
    # 실패 처리 (LLM·문서 검색·도구·에이전트만. harness/workflow_runner.py 참고)
    retries: int | None = Field(default=None, ge=0, le=3)
    timeoutSec: int | None = Field(default=None, ge=1, le=600)
    onError: Literal["stop", "default", "branch"] | None = None
    fallback: Text | None = None

    @model_validator(mode="after")
    def tool_has_reference(self):
        if self.kind == "tool" and not (self.toolName or "").strip():
            raise ValueError("도구 요소에는 등록된 도구 식별자가 필요합니다.")
        if self.argumentsTemplate and self.argumentsTemplate.strip():
            if self.kind != "tool":
                raise ValueError("도구 인자 매핑은 도구 요소에서만 사용할 수 있습니다.")
            try:
                arguments = json.loads(self.argumentsTemplate)
            except ValueError:
                raise ValueError("도구 인자 매핑을 JSON으로 읽을 수 없습니다.") from None
            if not isinstance(arguments, dict):
                raise ValueError("도구 인자 매핑은 JSON 객체여야 합니다.")
        if self.inputs:
            if self.kind != "start":
                raise ValueError("입력 항목은 시작 요소에만 둘 수 있습니다.")
            names = [f.name for f in self.inputs]
            if len(set(names)) != len(names):
                raise ValueError("입력 항목 이름이 중복됩니다.")
        recovery = (self.retries, self.timeoutSec, self.onError if self.onError != "stop" else None, self.fallback)
        if self.kind not in RECOVERABLE and any(v is not None for v in recovery):
            raise ValueError("실패 처리는 LLM·문서 검색·도구·에이전트 요소에만 둘 수 있습니다.")
        return self


class WorkflowNode(BaseModel):
    id: NodeId
    position: NodePosition
    data: NodeData


class WorkflowEdge(BaseModel):
    source: NodeId
    target: NodeId
    sourceHandle: Literal["out", "resource", "true", "false", "case_1", "case_2", "default", "approved", "rejected",
                          "error"]
    targetHandle: Literal["in", "model", "tool"]


class WorkflowGraph(BaseModel):
    nodes: list[WorkflowNode] = Field(max_length=100)
    edges: list[WorkflowEdge] = Field(max_length=300)

    @model_validator(mode="after")
    def validate_links(self):
        kinds = {node.id: node.data.kind for node in self.nodes}
        error_ports = {node.id for node in self.nodes if node.data.onError == "branch"}
        if len(kinds) != len(self.nodes):
            raise ValueError("요소 식별자가 중복됩니다.")
        links = set()
        models = set()
        branch_links = set()
        outgoing: dict[str, list[str]] = {node_id: [] for node_id in kinds}
        incoming = dict.fromkeys(kinds, 0)
        for edge in self.edges:
            src, dst = edge.source, edge.target
            if src == dst or src not in kinds or dst not in kinds:
                raise ValueError("연결에는 서로 다른 두 요소가 필요합니다.")
            link = (src, dst, edge.sourceHandle, edge.targetHandle)
            if link in links:
                raise ValueError("같은 연결이 중복됩니다.")
            links.add(link)
            outputs = BRANCH_OUTPUTS.get(kinds[src], {"out"} if kinds[src] != "end" else set())
            if src in error_ports:
                outputs = outputs | {"error"}  # 실패 경로
            if edge.sourceHandle in outputs and edge.targetHandle == "in" and kinds[dst] != "start":
                if kinds[src] in BRANCH_OUTPUTS or edge.sourceHandle == "error":
                    port = (src, edge.sourceHandle)
                    if port in branch_links:
                        raise ValueError("분기 출력마다 한 경로만 연결할 수 있습니다.")
                    branch_links.add(port)
                outgoing[src].append(dst)
                incoming[dst] += 1
            elif (edge.sourceHandle == "resource" and kinds[dst] == "agent"
                  and ((kinds[src] == "tool" and edge.targetHandle == "tool")
                       or (kinds[src] == "llm" and edge.targetHandle == "model" and dst not in models))):
                if edge.targetHandle == "model":
                    models.add(dst)
            else:
                raise ValueError("연결할 수 없는 요소 또는 포트입니다.")
        pending = [node_id for node_id, degree in incoming.items() if degree == 0]
        visited = 0
        while pending:
            visited += 1
            for target in outgoing[pending.pop()]:
                incoming[target] -= 1
                if incoming[target] == 0:
                    pending.append(target)
        if visited != len(kinds):
            raise ValueError("실행 흐름에 순환 연결을 만들 수 없습니다.")
        return self


class WorkflowIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    graph: WorkflowGraph


class WorkflowUpdate(WorkflowIn):
    version: int = Field(ge=1, le=2**31 - 2)


class AgentWorkflowIn(WorkflowIn):
    version: int | None = Field(default=None, ge=1, le=2**31 - 2)
    description: str | None = Field(default=None, max_length=1000)


@router.get("/for-agent/{agent_id}", dependencies=[Depends(require_features("agents"))])
async def agent_workflow(agent_id: str, user: Principal = Depends(current_user), svc: AppServices = Depends(get_services)):
    from routers.agents import edit_lock, load

    agent = await load(svc, agent_id, user, agent_rules.can_view)
    if not agent.workflow_id:
        return None
    # 워크플로 구성은 만든 사람 것이라, 공유된 뒤에는 만든 사람도 승인본만 본다 (고치려면 복사)
    if agent.owner_user_id == user.user_id and agent.scope == "personal" and await edit_lock(agent, svc) is None:
        async with session_scope() as session:
            return await _workflow_out(session, UUID(agent.workflow_id), workflow_owner(user))
    release = await load_release(agent.workflow_id)
    if release is None:
        raise HTTPException(404, "이 에이전트의 워크플로를 찾을 수 없습니다.")
    return {"name": agent.name, "graph": release[1], "published_release_no": release[0]}


async def _save_agent_workflow(body: AgentWorkflowIn, owner: int, svc: AppServices, agent_id: int | None,
                               user: Principal | None = None):
    if not isinstance(svc.agents, DbAgentStore):
        raise HTTPException(503, "에이전트 워크플로를 저장하려면 DB 저장소가 필요합니다.")
    graph = body.graph.model_dump(exclude_none=True)
    if sum(node.data.kind == "start" for node in body.graph.nodes) != 1:
        raise HTTPException(422, "시작 요소는 하나만 있어야 합니다.")
    flow = [edge for edge in body.graph.edges if edge.targetHandle == "in"]
    reachable = {node.id for node in body.graph.nodes if node.data.kind == "start"}
    for _ in body.graph.nodes:
        expanded = reachable | {edge.target for edge in flow if edge.source in reachable}
        if expanded == reachable:
            break
        reachable = expanded
    if not any(node.data.kind == "end" and node.id in reachable for node in body.graph.nodes):
        raise HTTPException(422, "시작에서 종료까지 실행 경로를 연결해 주세요.")
    tools = graph_tools(graph)
    effects = {}
    for name in tools:
        tool = await svc.tools.get(name)
        if tool is None:
            raise HTTPException(422, f"등록되지 않은 도구입니다: {name}")
        effects[name] = tool.spec.effect
    problem = role_problem(graph, effects)
    if problem:
        raise HTTPException(422, problem)
    async with session_scope() as session:
        existing_tools = set()
        if agent_id is None:
            agent = AgentRow(owner_user_id=owner, name=body.name, system_prompt=WORKFLOW_PROMPT, description="워크플로 에이전트")
            session.add(agent)
        else:
            agent = await session.scalar(select(AgentRow).where(AgentRow.id == agent_id, AgentRow.owner_user_id == owner)
                                         .with_for_update())
            if agent is None:
                raise HTTPException(404, "수정할 에이전트를 찾을 수 없습니다.")
            pending = await session.scalar(select(AgentShareRequest.id).where(
                AgentShareRequest.agent_id == agent_id, AgentShareRequest.status == "pending").limit(1))
            if agent.scope != "personal" or pending is not None:
                raise HTTPException(409, "공유 중이거나 승인 대기 중인 에이전트는 변경할 수 없습니다.")
            existing_tools = set((await session.scalars(select(AgentTool.tool_name)
                                                        .where(AgentTool.agent_id == agent_id))).all())
        if user is not None:
            from routers.agents import check_tools_enabled

            await check_tools_enabled(svc, set(tools) - existing_tools)
        if agent.workflow_id:
            workflow = await session.scalar(select(PrivateWorkflow).where(
                PrivateWorkflow.id == agent.workflow_id, PrivateWorkflow.owner_user_id == owner).with_for_update())
            if workflow is None or workflow.version != body.version:
                raise HTTPException(409, "다른 화면에서 먼저 저장했습니다. 다시 열어 주세요.")
            workflow.name, workflow.graph, workflow.version = body.name, graph, workflow.version + 1
            workflow.updated_at = func.now()
        else:
            if body.version is not None:
                raise HTTPException(409, "워크플로가 변경됐습니다. 다시 열어 주세요.")
            workflow = PrivateWorkflow(owner_user_id=owner, name=body.name, graph=graph)
            session.add(workflow)
        await session.flush()
        last = await session.scalar(select(func.max(PrivateWorkflowRelease.release_no)).where(
            PrivateWorkflowRelease.workflow_id == workflow.id))
        release_no = (last or 0) + 1
        session.add(PrivateWorkflowRelease(workflow_id=workflow.id, release_no=release_no,
                                          name=body.name, graph=graph, published_by=owner))
        agent.name, agent.workflow_id, agent.updated_at = body.name, workflow.id, func.now()
        if body.description is not None:
            agent.description = body.description
        await session.flush()
        await DbAgentStore._set_tools(session, agent.id, tools)
        if agent_id is None:
            await _audit_agent(session, "agent_create", owner, agent.id, agent.name, outcome="success")
        result = {"agent_id": str(agent.id)}
        await session.commit()
        return result




class WorkflowSummary(BaseModel, from_attributes=True):
    id: UUID
    name: str
    version: int
    updated_at: datetime
    published_release_no: int | None = None  # 게시한 최신 번호. 채팅은 이 버전을 실행한다
    unpublished_changes: bool = False  # 저장한 초안이 게시본과 다르다


class WorkflowOut(WorkflowSummary):
    graph: WorkflowGraph


def _latest_release():
    """워크플로마다 게시한 최신 버전 (번호·이름·그래프)."""
    R = PrivateWorkflowRelease
    top = select(R.workflow_id, func.max(R.release_no).label("release_no")).group_by(R.workflow_id).subquery()
    return (select(R.workflow_id, R.release_no, R.name, R.graph)
            .join(top, (top.c.workflow_id == R.workflow_id) & (top.c.release_no == R.release_no)).subquery())


def _with_release(columns, latest):
    changed = ((latest.c.release_no.is_not(None))
               & ((latest.c.graph != PrivateWorkflow.graph) | (latest.c.name != PrivateWorkflow.name)))
    return select(*columns, latest.c.release_no.label("published_release_no"), changed.label("unpublished_changes")) \
        .outerjoin(latest, latest.c.workflow_id == PrivateWorkflow.id)


async def _workflow_out(session, workflow_id: UUID, owner: int) -> "WorkflowOut | None":
    latest = _latest_release()
    row = (await session.execute(_with_release(
        [PrivateWorkflow.id, PrivateWorkflow.name, PrivateWorkflow.version, PrivateWorkflow.updated_at,
         PrivateWorkflow.graph], latest)
        .where(PrivateWorkflow.id == workflow_id, PrivateWorkflow.owner_user_id == owner))).mappings().first()
    if row is None:
        return None
    return WorkflowOut.model_validate({**row, "unpublished_changes": bool(row["unpublished_changes"])})


def workflow_owner(user: Principal = Depends(current_user)) -> int:
    owner_id = user.attributes.get("user_pk")
    if owner_id is None:
        raise HTTPException(403, "워크플로를 저장하거나 불러오려면 로그인 모드가 필요합니다.")
    return owner_id


Owner = Annotated[int, Depends(workflow_owner)]


@router.post("/for-agent", status_code=201, dependencies=[Depends(require_features("create.save"))])
async def create_workflow_agent(body: AgentWorkflowIn, owner: Owner, svc: AppServices = Depends(get_services),
                                user: Principal = Depends(current_user)):
    return await _save_agent_workflow(body, owner, svc, None, user)


@router.put("/for-agent/{agent_id}", dependencies=[Depends(require_features("agents.edit"))])
async def update_workflow_agent(agent_id: Annotated[int, Path(ge=1, le=2**63 - 1)], body: AgentWorkflowIn,
                                owner: Owner, svc: AppServices = Depends(get_services),
                                user: Principal = Depends(current_user)):
    return await _save_agent_workflow(body, owner, svc, agent_id, user)


@router.get("", response_model=list[WorkflowSummary])
async def list_workflows(owner: Owner, offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0):
    async with session_scope() as session:
        latest = _latest_release()
        rows = (await session.execute(_with_release(
            [PrivateWorkflow.id, PrivateWorkflow.name, PrivateWorkflow.version, PrivateWorkflow.updated_at], latest)
            .where(PrivateWorkflow.owner_user_id == owner)
            .order_by(PrivateWorkflow.updated_at.desc(), PrivateWorkflow.id.desc()).offset(offset).limit(51)
        )).mappings().all()
        return [{**row, "unpublished_changes": bool(row["unpublished_changes"])} for row in rows]


@router.post("", response_model=WorkflowOut, status_code=201)
async def create_workflow(body: WorkflowIn, owner: Owner):
    async with session_scope() as session:
        workflow = PrivateWorkflow(owner_user_id=owner, name=body.name, graph=body.graph.model_dump(exclude_none=True))
        session.add(workflow)
        await session.flush()
        result = WorkflowOut.model_validate(workflow)
        await session.commit()
        return result


@router.get("/{workflow_id}", response_model=WorkflowOut)
async def get_workflow(workflow_id: UUID, owner: Owner):
    async with session_scope() as session:
        out = await _workflow_out(session, workflow_id, owner)
    if out is None:
        raise HTTPException(404, "워크플로를 찾을 수 없습니다.")
    return out


@router.put("/{workflow_id}", response_model=WorkflowOut)
async def update_workflow(workflow_id: UUID, body: WorkflowUpdate, owner: Owner):
    async with session_scope() as session:
        owned = (PrivateWorkflow.id == workflow_id, PrivateWorkflow.owner_user_id == owner)
        workflow = await session.scalar(update(PrivateWorkflow)
            .where(*owned, PrivateWorkflow.version == body.version)
            .values(name=body.name, graph=body.graph.model_dump(exclude_none=True),
                    version=PrivateWorkflow.version + 1, updated_at=func.now())
            .returning(PrivateWorkflow))
        if workflow is None:
            exists = await session.scalar(select(PrivateWorkflow.id).where(*owned))
            if exists is None:
                raise HTTPException(404, "워크플로를 찾을 수 없습니다.")
            raise HTTPException(409, "다른 화면에서 먼저 저장했습니다. 목록에서 다시 열어 주세요.")
        result = await _workflow_out(session, workflow_id, owner)
        await session.commit()
        return result


# ── 실행 ────────────────────────────────────────────────────

class WorkflowRunIn(BaseModel):
    input: str = Field(default="", max_length=4000)
    inputs: dict[Annotated[str, StringConstraints(max_length=40)], Text] = Field(default_factory=dict, max_length=20)


class DraftRunIn(WorkflowRunIn):
    graph: WorkflowGraph  # 저장하지 않은 편집 중 그래프도 바로 실행해 볼 수 있다
    workflow_id: UUID | None = None  # 저장한 워크플로를 편집 중이면 실행 기록을 그 워크플로에 남긴다


_RUNNING: set[asyncio.Task] = set()  # 화면이 끊겨도 실행(승인 대기 포함)을 끝까지 마친다
KEEPALIVE_SECONDS = 15.0


def _sse(event: dict) -> str:
    return "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"


def _stream(svc: AppServices, user: Principal, graph: dict, text: str, workflow_id: str,
            inputs: dict[str, str] | None = None, recorder: RunRecorder | None = None) -> StreamingResponse:
    """실행 이벤트를 SSE 로 보낸다.

      {"type": "start", "run_id"}
      {"type": "step", "node_id", "kind", "label", "status", ...}   (harness/workflow_runner.py)
      {"type": "result", "run_id", "status": completed|denied|error, "output", "detail"}
      {"type": "error", "status", "message"}    실행 자체가 실패 (LLM 장애 등)
    도구는 실행한 사람의 권한으로 검사·감사한다 (채팅과 같은 경로).
    """
    queue: asyncio.Queue[dict | None] = asyncio.Queue()

    async def on_event(event: dict) -> None:
        queue.put_nowait(event)

    recorder = recorder or RunRecorder(None, user, "test")
    run_id = str(recorder.run_id)

    async def work() -> None:
        failure = None
        try:
            await recorder.start(text, inputs)
            runner = await workflow_runner(svc, recorder.wrap(on_event))
            result = await runner.run(graph, text, user, inputs=inputs, workflow_id=workflow_id, run_id=run_id)
            await recorder.finish(result.status, output=result.output, detail=result.detail, llm_calls=result.llm_calls)
            queue.put_nowait({"type": "result", "run_id": result.run_id, "status": result.status,
                              "output": result.output, "detail": result.detail})
        except WorkflowError as e:
            failure = {"type": "error", "status": 422, "message": str(e)}
        except (APITimeoutError, APIConnectionError, APIError) as e:
            log.warning("워크플로 LLM 호출 실패: %s", e)
            failure = {"type": "error", "status": 502, "message": "LLM 서버 응답이 없습니다. 잠시 후 다시 시도해 주세요."}
        except Exception:
            log.exception("워크플로 실행 실패")
            failure = {"type": "error", "status": 500, "message": "워크플로를 실행하는 중 오류가 발생했습니다."}
        finally:
            if failure is not None:
                await recorder.finish("error", detail=failure["message"])
                queue.put_nowait(failure)
            queue.put_nowait(None)

    task = asyncio.create_task(work())
    _RUNNING.add(task)
    task.add_done_callback(_RUNNING.discard)

    async def events():
        yield _sse({"type": "start", "run_id": run_id})
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), KEEPALIVE_SECONDS)
            except TimeoutError:
                yield ": keepalive\n\n"
                continue
            if event is None:
                return
            yield _sse(event)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/run")
async def run_draft(body: DraftRunIn, owner: Owner, user: Principal = Depends(current_user),
                    svc: AppServices = Depends(get_services)) -> StreamingResponse:
    """편집 중인 그래프를 저장하지 않고 실행한다 (테스트 실행). 저장한 워크플로면 실행 기록을 남긴다."""
    recorder = None
    if body.workflow_id is not None:
        async with session_scope() as session:
            mine = await session.scalar(select(PrivateWorkflow.id).where(
                PrivateWorkflow.id == body.workflow_id, PrivateWorkflow.owner_user_id == owner))
        if mine is None:
            raise HTTPException(404, "워크플로를 찾을 수 없습니다.")
        recorder = RunRecorder(str(body.workflow_id), user, "test")
    return _stream(svc, user, body.graph.model_dump(exclude_none=True), body.input,
                   str(body.workflow_id or "draft"), body.inputs, recorder)


@router.post("/{workflow_id}/run")
async def run_saved(workflow_id: UUID, body: WorkflowRunIn, owner: Owner, user: Principal = Depends(current_user),
                    svc: AppServices = Depends(get_services)) -> StreamingResponse:
    """저장한 워크플로를 실행한다. 본인 것만 실행할 수 있다."""
    async with session_scope() as session:
        graph = await session.scalar(select(PrivateWorkflow.graph).where(
            PrivateWorkflow.id == workflow_id, PrivateWorkflow.owner_user_id == owner))
    if graph is None:
        raise HTTPException(404, "워크플로를 찾을 수 없습니다.")
    return _stream(svc, user, graph, body.input, str(workflow_id), body.inputs,
                   RunRecorder(str(workflow_id), user, "test"))


# ── 게시 (초안 → 게시 버전 → 채팅 에이전트) ─────────────────

class PublishIn(BaseModel):
    note: str | None = Field(default=None, max_length=200)


class ReleaseOut(BaseModel):
    release_no: int
    name: str
    note: str | None
    published_at: datetime


@router.post("/{workflow_id}/publish", dependencies=[Depends(require_features("create.save"))])
async def publish_workflow(workflow_id: UUID, owner: Owner, body: PublishIn | None = None,
                           user: Principal = Depends(current_user), svc: AppServices = Depends(get_services)):
    """저장된 초안을 다음 게시 버전으로 남기고, 이 워크플로로 동작하는 개인 에이전트를 맞춘다.
    채팅은 게시한 최신 버전만 실행한다. 초안을 저장해도 다시 게시하기 전까지 채팅은 바뀌지 않는다."""
    from routers.agents import to_out

    release = await create_release(owner, workflow_id, (body.note or "").strip() if body else None)
    if release is None:
        raise HTTPException(404, "워크플로를 찾을 수 없습니다.")
    agent = await publish_agent(svc, user, str(workflow_id), release["name"], release["graph"])
    return {"release": ReleaseOut.model_validate(release).model_dump(mode="json"),
            "agent": (await to_out(agent, user, svc)).model_dump()}


async def _owned(session, workflow_id: UUID, owner: int) -> None:
    if await session.scalar(select(PrivateWorkflow.id).where(
            PrivateWorkflow.id == workflow_id, PrivateWorkflow.owner_user_id == owner)) is None:
        raise HTTPException(404, "워크플로를 찾을 수 없습니다.")


@router.get("/{workflow_id}/releases", response_model=list[ReleaseOut])
async def list_releases(workflow_id: UUID, owner: Owner):
    R = PrivateWorkflowRelease
    async with session_scope() as session:
        await _owned(session, workflow_id, owner)
        return (await session.execute(select(R.release_no, R.name, R.note, R.published_at)
                                      .where(R.workflow_id == workflow_id).order_by(R.release_no.desc()).limit(100)
                                      )).mappings().all()


@router.post("/{workflow_id}/releases/{release_no}/restore", response_model=WorkflowOut)
async def restore_release(workflow_id: UUID, release_no: Annotated[int, Path(ge=1, le=2**31 - 1)], owner: Owner):
    """게시했던 버전을 초안으로 되돌린다. 채팅에 반영하려면 다시 게시한다 (게시 기록은 지우지 않는다)."""
    R = PrivateWorkflowRelease
    async with session_scope() as session:
        await _owned(session, workflow_id, owner)
        release = (await session.execute(select(R.name, R.graph).where(
            R.workflow_id == workflow_id, R.release_no == release_no))).first()
        if release is None:
            raise HTTPException(404, "게시 버전을 찾을 수 없습니다.")
        await session.execute(update(PrivateWorkflow).where(PrivateWorkflow.id == workflow_id).values(
            name=release.name, graph=release.graph, version=PrivateWorkflow.version + 1, updated_at=func.now()))
        result = await _workflow_out(session, workflow_id, owner)
        await session.commit()
        return result


# ── 실행 기록 ────────────────────────────────────────────────

class RunSummary(BaseModel):
    id: UUID
    trigger: str
    status: str
    release_no: int | None
    input: str | None
    llm_calls: int
    started_at: datetime
    finished_at: datetime | None


class RunOut(RunSummary):
    inputs: dict | None
    output: str | None
    detail: str | None
    steps: list[dict]


@router.get("/{workflow_id}/runs", response_model=list[RunSummary])
async def list_runs(workflow_id: UUID, owner: Owner, offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0):
    """내가 실행한 기록만 (공유한 에이전트로 다른 사람이 실행한 내용은 그 사람 것이다)."""
    W = WorkflowRun
    async with session_scope() as session:
        await _owned(session, workflow_id, owner)
        return (await session.execute(
            select(W.id, W.trigger, W.status, W.release_no, func.left(W.input, 200).label("input"), W.llm_calls,
                   W.started_at, W.finished_at)
            .where(W.workflow_id == workflow_id, W.user_id == owner)
            .order_by(W.started_at.desc(), W.id).offset(offset).limit(51))).mappings().all()


@router.get("/{workflow_id}/runs/{run_id}", response_model=RunOut)
async def get_run(workflow_id: UUID, run_id: UUID, owner: Owner):
    async with session_scope() as session:
        run = await session.scalar(select(WorkflowRun).where(
            WorkflowRun.id == run_id, WorkflowRun.workflow_id == workflow_id, WorkflowRun.user_id == owner))
    if run is None:
        raise HTTPException(404, "실행 기록을 찾을 수 없습니다.")
    return RunOut.model_validate(run, from_attributes=True)
