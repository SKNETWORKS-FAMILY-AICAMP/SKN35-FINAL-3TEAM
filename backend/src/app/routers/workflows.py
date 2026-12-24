"""워크플로: 편집기 그래프 저장·배포·실행. 실행은 뒤에서 돌고 진행은 /api/threads/:id/events 로 받는다."""

import os
import secrets
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import String, and_, cast, delete, func, select, update

from app.routers.auth import CurrentUser, Database
from app.routers.runs import Live
from app.services.agent_drafts import DraftAnswerError, DraftError, admit_draft_model, draft_model
from app.services.auth import principal_for
from app.services.agent_sharing import Scope, visible_agents
from app.services.mcp_servers import is_extra
from app.services.workflow_drafts import draft_workflow
from app.services.workflow_drafts import load_config as draft_config
from app.services.workflow_execution import (
    UnsupportedGraph, check_graph, open_workflow_run, prepare_run, record_steps, rejected, run_graph,
)
from app.services.workflow_sharing import request_workflow_share, share_states, shared_release, shared_with, stop_sharing, used_agents
from app.services.workflow_triggers import enqueue, next_schedule
from app.settings import settings
from core.models import load_catalog
from db.models import (
    ApprovalRequest, Dept, User, Workflow, WorkflowRelease, WorkflowRun, WorkflowShareRequest as Share, WorkflowTrigger,
)

router = APIRouter(prefix="/api/workflows", tags=["workflows"])
integration_router = APIRouter(prefix="/api/integrations/workflows", tags=["workflow events"])

EMPTY_GRAPH = {"inputs": [], "nodes": [], "edges": []}
Scalar = str | int | float | bool


class WorkflowIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class DraftIn(WorkflowIn):
    draft_graph: dict


class ReleaseIn(BaseModel):
    note: str | None = Field(default=None, max_length=200)


class RunIn(BaseModel):
    inputs: dict[str, Scalar] = Field(default_factory=dict)


class DraftTextIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000)
    model_id: str | None = None  # 초안을 짜는 모델. 없으면 workflow_draft.yaml, 그것도 없으면 기본 모델


class ShareIn(BaseModel):
    scope: Scope
    comment: str | None = Field(default=None, max_length=1000)


class TestRunIn(RunIn):
    node_id: str | None = Field(default=None, max_length=100)


class TriggerIn(RunIn):
    enabled: bool = True
    time: str | None = Field(default=None, pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    weekdays: list[Annotated[int, Field(ge=0, le=6)]] = Field(default_factory=list, max_length=7)
    last_day_of_month: bool = False
    source: str | None = Field(default=None, min_length=1, max_length=150)

    @model_validator(mode="after")
    def validate_schedule(self):
        if self.weekdays and self.last_day_of_month:
            raise ValueError("요일과 매월 말일을 동시에 선택할 수 없습니다.")
        return self


class EventIn(BaseModel):
    event_id: str = Field(min_length=1, max_length=150)
    source: str = Field(min_length=1, max_length=150)


async def owned(session: Database, user: CurrentUser, workflow_id: UUID) -> Workflow:
    workflow = await session.get(Workflow, workflow_id)
    if workflow is None or workflow.owner_user_id != user.id:
        raise HTTPException(404, "워크플로를 찾을 수 없습니다.")
    return workflow


async def usable(session: Database, user: CurrentUser, workflow_id: UUID) -> Workflow:
    """내 워크플로이거나 공유받은 워크플로 (실행·복제·내 실행 기록)."""
    workflow = await session.get(Workflow, workflow_id)
    if workflow is None or workflow.owner_user_id != user.id and await shared_release(session, workflow_id, user) is None:
        raise HTTPException(404, "워크플로를 찾을 수 없습니다.")
    return workflow


async def my_run(session: Database, user: CurrentUser, workflow_id: UUID, run_id: UUID) -> WorkflowRun:
    """내가 돌린 실행만. 공유한 워크플로라도 만든 사람은 다른 직원의 실행과 결과를 볼 수 없다."""
    run = await session.scalar(select(WorkflowRun).where(
        WorkflowRun.id == run_id, WorkflowRun.workflow_id == workflow_id, WorkflowRun.user_id == user.id))
    if run is None:
        raise HTTPException(404, "워크플로 실행을 찾을 수 없습니다.")
    return run


Owned = Annotated[Workflow, Depends(owned)]
Usable = Annotated[Workflow, Depends(usable)]
MyRun = Annotated[WorkflowRun, Depends(my_run)]


def _latest(workflow_id):
    return select(func.max(WorkflowRelease.release_no)).where(WorkflowRelease.workflow_id == workflow_id)


def summary(workflow: Workflow, latest: int | None) -> dict:
    return {"id": str(workflow.id), "name": workflow.name, "latest_release_no": latest, "updated_at": workflow.updated_at}


def release_out(release: WorkflowRelease, publisher: dict | None) -> dict:
    return {"release_no": release.release_no, "note": release.note, "published_by": publisher,
            "published_at": release.published_at, "inputs": release.graph.get("inputs") or []}  # 실행할 때 물을 값


async def detail(session: Database, workflow: Workflow) -> dict:
    rows = (await session.execute(
        select(WorkflowRelease, User.id, User.name, Dept.name)
        .outerjoin(User, User.id == WorkflowRelease.published_by).outerjoin(Dept, Dept.id == User.dept_id)
        .where(WorkflowRelease.workflow_id == workflow.id).order_by(WorkflowRelease.release_no.desc()))).all()
    releases = [release_out(r, {"id": uid, "name": name, "dept_name": dept} if uid else None) for r, uid, name, dept in rows]
    return {**summary(workflow, releases[0]["release_no"] if releases else None),
            "draft_graph": workflow.draft_graph or EMPTY_GRAPH, "releases": releases,
            "share": (await share_states(session, [workflow.id])).get(workflow.id, {})}


def _last_run_id(user: User):
    """그 워크플로에서 내가 마지막으로 돌린 실행."""
    return (select(WorkflowRun.id).where(WorkflowRun.workflow_id == Workflow.id, WorkflowRun.user_id == user.id)
            .order_by(WorkflowRun.started_at.desc(), WorkflowRun.id.desc()).limit(1).correlate(Workflow).scalar_subquery())


def _node_count(graph: object) -> int:
    nodes = graph.get("nodes") if isinstance(graph, dict) else None
    return len(nodes) if isinstance(nodes, list) else 0


@router.get("")
async def list_workflows(user: CurrentUser, session: Database, q: Annotated[str, Query(max_length=200)] = "",
                         status: Literal["draft", "published"] | None = None,
                         trigger: Literal["manual", "schedule", "mail", "document"] | None = None):
    latest_release = _latest(Workflow.id).correlate(Workflow).scalar_subquery()
    query = (select(Workflow, WorkflowRelease.release_no, WorkflowRelease.graph["inputs"], WorkflowRun)
             .outerjoin(WorkflowRelease, and_(WorkflowRelease.workflow_id == Workflow.id, WorkflowRelease.release_no == latest_release))
             .outerjoin(WorkflowRun, WorkflowRun.id == _last_run_id(user))
             .where(Workflow.owner_user_id == user.id))
    if search := q.strip():
        query = query.where(Workflow.name.icontains(search, autoescape=True))
    if status is not None:
        query = query.where(latest_release.is_(None) if status == "draft" else latest_release.is_not(None))
    enabled_trigger = select(WorkflowTrigger.workflow_id).where(
        WorkflowTrigger.workflow_id == Workflow.id, WorkflowTrigger.enabled,
    )
    if trigger == "manual":
        query = query.where(~enabled_trigger.exists())
    elif trigger is not None:
        query = query.where(enabled_trigger.where(WorkflowTrigger.kind == trigger).exists())
    rows = (await session.execute(query.order_by(Workflow.updated_at.desc(), Workflow.id.desc()))).all()
    enabled = await session.execute(select(WorkflowTrigger.workflow_id, WorkflowTrigger.kind).where(
        WorkflowTrigger.workflow_id.in_([workflow.id for workflow, *_ in rows]), WorkflowTrigger.enabled,
    ).order_by(WorkflowTrigger.kind))
    triggers_by_workflow = {}
    for workflow_id, kind in enabled:
        triggers_by_workflow.setdefault(workflow_id, []).append(kind)
    shares = await share_states(session, [workflow.id for workflow, *_ in rows])
    return [{**summary(workflow, latest), "owner_name": user.name,
             "status": "published" if latest is not None else "draft", "inputs": inputs or [],
             "node_count": _node_count(workflow.draft_graph), "triggers": triggers_by_workflow.get(workflow.id, []),
             "share": shares.get(workflow.id, {}), "last_run": run_out(run) if run else None}
            for workflow, latest, inputs, run in rows]


@router.get("/shared")
async def list_shared_workflows(user: CurrentUser, session: Database):
    """다른 직원이 공유한 워크플로. 승인받은 버전을 내 권한으로 실행한다."""
    rows = await shared_with(session, user)
    ids = [workflow.id for workflow, *_ in rows]
    graphs = {workflow_id: graph for workflow_id, graph in await session.execute(
        select(Share.workflow_id, WorkflowRelease.graph).join(WorkflowRelease, and_(
            WorkflowRelease.workflow_id == Share.workflow_id, WorkflowRelease.release_no == Share.release_no))
        .where(Share.id.in_([share.id for _, share, _ in rows])))}
    runs = {run.workflow_id: run for run in await session.scalars(
        select(WorkflowRun).join(Workflow, Workflow.id == WorkflowRun.workflow_id)
        .where(Workflow.id.in_(ids), WorkflowRun.id == _last_run_id(user)))}
    depts = dict((await session.execute(select(Dept.id, Dept.name).where(Dept.id.in_([owner.dept_id for *_, owner in rows])))).all())
    return [{**summary(workflow, share.release_no), "inputs": graphs[workflow.id].get("inputs") or [],
             "node_count": _node_count(graphs[workflow.id]), "scope": share.requested_scope,
             "owner": {"id": owner.id, "name": owner.name, "dept_name": depts.get(owner.dept_id)},
             "last_run": run_out(runs[workflow.id]) if workflow.id in runs else None}
            for workflow, share, owner in rows]


def run_out(run: WorkflowRun) -> dict:
    return {"id": str(run.id), "release_no": run.release_no, "trigger": run.trigger,
            "status": "rejected" if rejected(run) else run.status, "stopped_at": (run.output or {}).get("stopped_at"),
            "started_at": run.started_at, "finished_at": run.finished_at, "error": run.error}


@router.get("/stats")
async def workflow_stats(user: CurrentUser, session: Database):
    period = settings().stats
    since = datetime.now(timezone.utc) - period
    rows = (await session.execute(select(WorkflowRun.status, func.count()).where(
        WorkflowRun.user_id == user.id, WorkflowRun.trigger != "test", WorkflowRun.started_at >= since,
    ).group_by(WorkflowRun.status))).all()
    duration = func.extract("epoch", WorkflowRun.finished_at - WorkflowRun.started_at)
    avg, maximum = (await session.execute(select(func.avg(duration), func.max(duration)).where(
        WorkflowRun.user_id == user.id, WorkflowRun.trigger != "test", WorkflowRun.started_at >= since,
        WorkflowRun.finished_at.is_not(None),
    ))).one()
    previous = await session.scalar(select(func.count()).select_from(WorkflowRun).where(
        WorkflowRun.user_id == user.id, WorkflowRun.trigger != "test",
        WorkflowRun.started_at >= since - period, WorkflowRun.started_at < since,
    ))
    pending, oldest = (await session.execute(
        select(func.count(), func.min(ApprovalRequest.created_at)).select_from(WorkflowRun)
        .join(ApprovalRequest, ApprovalRequest.thread_id == cast(WorkflowRun.id, String))
        .where(WorkflowRun.user_id == user.id, WorkflowRun.trigger != "test", ApprovalRequest.status == "pending")
    )).one()
    statuses = dict(rows)
    completed = statuses.get("completed", 0)
    failed = statuses.get("failed", 0)
    return {"since": since, "total": sum(statuses.values()), "by_status": statuses,
            "previous_total": previous, "pending_approvals": pending, "oldest_approval_at": oldest,
            "success_rate": completed / (completed + failed) if completed + failed else None,
            "average_seconds": float(avg) if avg is not None else None,
            "maximum_seconds": float(maximum) if maximum is not None else None}


@router.get("/{workflow_id}/runs")
async def workflow_runs(workflow: Usable, user: CurrentUser, session: Database,
                        limit: Annotated[int, Query(ge=1, le=100)] = 20):
    rows = await session.scalars(select(WorkflowRun).where(WorkflowRun.workflow_id == workflow.id, WorkflowRun.user_id == user.id)
                                 .order_by(WorkflowRun.started_at.desc(), WorkflowRun.id.desc()).limit(limit))
    return [run_out(run) for run in rows]


@router.get("/{workflow_id}/runs/{run_id}")
async def workflow_run(run: MyRun, session: Database):
    """지난 실행 다시 보기: 그때의 그래프 위에 칸별 상태·값, 승인 칸은 누가 어떻게 결정했는지."""
    output = run.output or {}
    decided = await session.execute(select(ApprovalRequest, User.name).outerjoin(User, User.id == ApprovalRequest.decided_by).where(
        ApprovalRequest.thread_id == str(run.id), ApprovalRequest.kind == "workflow_step").order_by(ApprovalRequest.id))
    approvals = {request.payload.get("node_id"): {
        "id": request.id, "status": request.status, "decided_by": name, "decided_at": request.decided_at}
        for request, name in decided}
    return {**run_out(run), "inputs": run.inputs or {}, "graph": await run_graph(session, run) or EMPTY_GRAPH,
            "steps": output.get("steps") or {}, "outputs": output.get("nodes") or {}, "result": output.get("result") or {},
            "approvals": approvals}


@router.post("/{workflow_id}/runs/{run_id}/stop", status_code=204)
async def stop_workflow_run(run_id: UUID, run: MyRun, user: CurrentUser, session: Database, live: Live):
    await session.refresh(run, with_for_update=True)
    if run.status not in ("queued", "running", "waiting", "cancelled"):
        raise HTTPException(409, "이미 끝난 실행입니다.")
    now = datetime.now(timezone.utc)
    newly_cancelled = run.status != "cancelled"
    if newly_cancelled:
        run.status, run.finished_at = "cancelled", now
        run.error = "사용자가 실행을 멈췄습니다."
    await session.commit()
    if newly_cancelled or live.running(str(run_id)):
        await live.stop(str(run_id))
        await record_steps(session, run, live.logs.pop(str(run_id), None))
    await session.execute(update(ApprovalRequest).where(
        ApprovalRequest.thread_id == str(run_id), ApprovalRequest.status == "pending",
    ).values(status="rejected", decided_at=now, decided_by=user.id))
    await session.commit()


@router.delete("/{workflow_id}", status_code=204)
async def delete_workflow(workflow: Owned, session: Database, live: Live):
    await session.refresh(workflow, with_for_update=True)
    runs = list(await session.execute(select(WorkflowRun.id, WorkflowRun.status)
                                     .where(WorkflowRun.workflow_id == workflow.id).with_for_update()))
    if any(status in ("queued", "running", "waiting") or live.running(str(run_id)) for run_id, status in runs):
        raise HTTPException(409, "대기 중이거나 실행 중인 워크플로를 먼저 멈춰 주세요.")
    threads = [str(run_id) for run_id, _ in runs]
    if threads:
        await session.execute(delete(ApprovalRequest).where(ApprovalRequest.thread_id.in_(threads)))
    await session.delete(workflow)
    await session.flush()
    for thread_id in threads:
        await live.execution.checkpointer.adelete_thread(thread_id)
    await session.commit()


@router.post("/{workflow_id}/test-runs", status_code=202)
async def test_run(body: TestRunIn, workflow: Owned, user: CurrentUser, session: Database, live: Live):
    """저장한 초안 그래프로 시험 실행 (게시하지 않아도 된다). node_id 를 주면 시작 칸 → 그 칸 하나만 돌린다."""
    graph = workflow.draft_graph
    if body.node_id is not None:
        graph = _single_step(graph, body.node_id)
    try:
        prepared = await prepare_run(session, workflow.id, user, graph, 0, body.inputs, live.execution, trigger="test")
    except UnsupportedGraph as error:
        raise HTTPException(422, str(error)) from error
    await session.commit()
    live.start_workflow(prepared, body.inputs)
    return {"thread_id": str(prepared.run_id)}


def _single_step(graph: dict, node_id: str) -> dict:
    nodes = {node.get("id"): node for node in graph.get("nodes") or [] if isinstance(node, dict)}
    if node_id not in nodes:
        raise HTTPException(404, "워크플로 단계를 찾을 수 없습니다.")
    start = next((node for node in nodes.values() if node.get("type") == "start"), None)
    if start is None or start.get("id") == node_id:
        return graph
    return {**graph, "nodes": [start, nodes[node_id]],
            "edges": [{"source": start["id"], "target": node_id}]}


@router.get("/{workflow_id}/triggers")
async def triggers(workflow: Owned, session: Database):
    return list(await session.scalars(select(WorkflowTrigger).where(WorkflowTrigger.workflow_id == workflow.id)
                                      .order_by(WorkflowTrigger.kind)))


@router.put("/{workflow_id}/triggers/{kind}")
async def put_trigger(kind: Literal["schedule", "mail", "document"], body: TriggerIn,
                      workflow: Owned, session: Database):
    if (kind == "schedule" and body.time is None) or (kind != "schedule" and body.source is None):
        raise HTTPException(422, "예약 시각 또는 이벤트 출처를 입력해 주세요.")
    await session.get(Workflow, workflow.id, with_for_update=True)
    trigger = await session.get(WorkflowTrigger, (workflow.id, kind), with_for_update=True)
    if trigger is None:
        trigger = WorkflowTrigger(workflow_id=workflow.id, kind=kind)
        session.add(trigger)
    trigger.enabled = body.enabled
    trigger.configuration = body.model_dump(exclude={"enabled"})
    trigger.next_run_at = (next_schedule(trigger.configuration, datetime.now(timezone.utc))
                           if kind == "schedule" and body.enabled else None)
    await session.commit()
    return trigger


@integration_router.post("/{workflow_id}/{kind}/events", status_code=202)
async def receive_event(workflow_id: UUID, kind: Literal["mail", "document"], body: EventIn,
                        session: Database, authorization: Annotated[str | None, Header()] = None):
    expected = os.getenv(f"ARGUS_{kind.upper()}_EVENT_TOKEN")
    if not expected or not authorization or not secrets.compare_digest(authorization.encode(), f"Bearer {expected}".encode()):
        raise HTTPException(401, "이벤트 인증에 실패했습니다.")
    trigger = await session.get(WorkflowTrigger, (workflow_id, kind), with_for_update=True)
    if trigger is None or not trigger.enabled or trigger.configuration.get("source") != body.source:
        raise HTTPException(404, "이 이벤트에 연결된 트리거가 없습니다.")
    inputs = {**trigger.configuration.get("inputs", {}), "event_id": body.event_id}
    run_id = await enqueue(session, trigger, body.event_id, inputs)
    await session.commit()
    return {"thread_id": str(run_id) if run_id else None}


@router.post("", status_code=201)
async def create_workflow(body: WorkflowIn, user: CurrentUser, session: Database):
    # 한 번도 저장·배포하지 않은 빈 초안이 있으면 그것을 다시 쓴다 (새 워크플로를 열었다가 떠날 때마다 빈 초안이 쌓이던 것)
    workflow = await session.scalar(select(Workflow).where(
        Workflow.owner_user_id == user.id, Workflow.draft_graph == EMPTY_GRAPH,
        ~select(WorkflowRelease.id).where(WorkflowRelease.workflow_id == Workflow.id).exists(),
    ).order_by(Workflow.created_at.desc()).limit(1).with_for_update())
    if workflow is None:
        workflow = Workflow(owner_user_id=user.id, name=body.name, draft_graph=EMPTY_GRAPH)
        session.add(workflow)
    else:
        workflow.name, workflow.updated_at = body.name, func.now()
    await session.flush()
    await session.refresh(workflow)
    result = await detail(session, workflow)
    await session.commit()
    return result


@router.post("/draft-from-text")
async def draft_from_text(body: DraftTextIn, user: CurrentUser, session: Database, live: Live):
    """말로 설명해 워크플로 초안을 만든다. 저장하지 않고 그래프만 돌려준다."""
    try:
        models = load_catalog()
        model_id = draft_model(models, body.model_id, draft_config().get("model_id"))
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    try:
        await admit_draft_model(live.execution.egress, await principal_for(session, user), models, model_id)
    except PermissionError as error:
        raise HTTPException(403, str(error)) from error
    agents = await visible_agents(session, user)
    try:
        async with live.execution.runner.measure("draft", user.login_id):
            graph, summary = await draft_workflow(
                live.execution.resolve_model(model_id), body.prompt, agents,
                {name: tool for name, tool in live.execution.tools.items() if not is_extra(tool)})
    except DraftAnswerError as error:
        raise HTTPException(422, f"{error} 설명을 조금 더 자세히 적어 다시 시도해 주세요.") from error
    except DraftError as error:
        raise HTTPException(502, "초안을 만들지 못했어요. 잠시 뒤 다시 시도해 주세요.") from error
    return {"graph": graph, "summary": summary}


@router.post("/{workflow_id}/copy", status_code=201)
async def copy_workflow(workflow: Usable, user: CurrentUser, session: Database):
    """내 워크플로는 지금 초안을, 공유받은 워크플로는 승인된 버전을 내 새 초안으로 복제한다."""
    graph = workflow.draft_graph if workflow.owner_user_id == user.id else await session.scalar(
        select(WorkflowRelease.graph).where(WorkflowRelease.workflow_id == workflow.id,
                                            WorkflowRelease.release_no == await shared_release(session, workflow.id, user)))
    suffix = " 사본"
    copy = Workflow(owner_user_id=user.id, name=workflow.name[:100 - len(suffix)] + suffix, draft_graph=graph)
    session.add(copy)
    await session.flush()
    await session.refresh(copy)
    result = await detail(session, copy)
    await session.commit()
    return result


@router.get("/{workflow_id}/releases/{release_no}")
async def get_release(release_no: int, workflow: Usable, user: CurrentUser, session: Database):
    """게시한 버전의 그래프. 만든 사람은 지난 버전을 초안으로 불러오고, 공유받은 사람은 승인된 버전만 본다."""
    if workflow.owner_user_id != user.id and release_no != await shared_release(session, workflow.id, user):
        raise HTTPException(404, "게시한 버전을 찾을 수 없습니다.")
    graph = await session.scalar(select(WorkflowRelease.graph).where(
        WorkflowRelease.workflow_id == workflow.id, WorkflowRelease.release_no == release_no))
    if graph is None:
        raise HTTPException(404, "게시한 버전을 찾을 수 없습니다.")
    return {"release_no": release_no, "graph": graph}


@router.get("/{workflow_id}/share")
async def share_check(workflow: Owned, user: CurrentUser, session: Database):
    """공유 요청 창: 지금 공유 상태와, 최신 게시본이 쓰는 에이전트를 부서·전사 사람들이 쓸 수 있는지."""
    release = await session.scalar(select(WorkflowRelease).where(WorkflowRelease.workflow_id == workflow.id)
                                   .order_by(WorkflowRelease.release_no.desc()).limit(1))
    return {"release_no": release.release_no if release else None,
            **(await share_states(session, [workflow.id])).get(workflow.id, {}),
            "agents": await used_agents(session, release.graph, user.dept_id) if release else []}


@router.post("/{workflow_id}/share-requests", status_code=201)
async def create_share(body: ShareIn, workflow: Owned, user: CurrentUser, session: Database):
    share = await request_workflow_share(session, workflow, user, body.scope, body.comment)
    await session.commit()
    return {"id": f"w{share.id}", "scope": share.requested_scope, "release_no": share.release_no, "status": share.status}


@router.delete("/{workflow_id}/share", status_code=204)
async def delete_share(workflow: Owned, session: Database):
    await stop_sharing(session, workflow.id)
    await session.commit()


@router.get("/{workflow_id}")
async def get_workflow(workflow: Owned, session: Database):
    return await detail(session, workflow)


@router.put("/{workflow_id}")
async def save_draft(body: DraftIn, workflow: Owned, session: Database):
    workflow.name, workflow.draft_graph = body.name, body.draft_graph
    workflow.updated_at = func.now()  # 배포 시각(published_at, DB now())과 같은 시계로 비교한다 (화면의 '배포 안 한 변경')
    await session.flush()
    await session.refresh(workflow, ["updated_at"])
    result = await detail(session, workflow)
    await session.commit()
    return result


@router.post("/{workflow_id}/releases", status_code=201)
async def publish(workflow: Owned, user: CurrentUser, session: Database, body: ReleaseIn | None = None):
    try:
        check_graph(workflow.draft_graph)  # 실행할 수 없는 그래프는 배포하지 않는다
    except UnsupportedGraph as error:
        raise HTTPException(422, str(error)) from error
    release = WorkflowRelease(workflow_id=workflow.id, release_no=(await session.scalar(_latest(workflow.id)) or 0) + 1,
                              graph=workflow.draft_graph, note=body.note if body else None, published_by=user.id)
    session.add(release)
    await session.flush()
    await session.refresh(release)
    result = release_out(release, {"id": user.id, "name": user.name, "dept_name": await session.scalar(
        select(Dept.name).where(Dept.id == user.dept_id))})
    await session.commit()
    return result


@router.post("/{workflow_id}/runs", status_code=202)
async def start_run(body: RunIn, workflow: Usable, user: CurrentUser, session: Database, live: Live):
    release_no = (await session.scalar(_latest(workflow.id)) if workflow.owner_user_id == user.id
                  else await shared_release(session, workflow.id, user))
    if release_no is None:
        raise HTTPException(409, "배포된 버전이 있어야 실행할 수 있습니다.")
    try:
        prepared = await open_workflow_run(workflow.id, release_no, user.login_id, body.inputs, live.execution,
                                           sessions=live.sessions)
    except UnsupportedGraph as error:
        raise HTTPException(422, str(error)) from error
    live.start_workflow(prepared, body.inputs)
    return {"thread_id": str(prepared.run_id)}
