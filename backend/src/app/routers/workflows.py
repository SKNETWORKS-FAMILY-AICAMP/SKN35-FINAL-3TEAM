"""워크플로: 편집기 그래프 저장·배포·실행. 실행은 뒤에서 돌고 진행은 /api/threads/:id/events 로 받는다."""

from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.routers.auth import CurrentUser, Database
from app.routers.runs import Live
from app.services.agent_drafts import DraftError
from app.services.agent_sharing import visible_agents
from app.services.page_permissions import require_page
from app.services.workflow_drafts import draft_workflow, load_config as draft_config
from app.services.workflow_execution import UnsupportedGraph, check_graph, open_workflow_run
from core.models import load_catalog
from db.models import Dept, User, Workflow, WorkflowRelease

router = APIRouter(prefix="/api/workflows", tags=["workflows"])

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


async def owned(session: Database, user: CurrentUser, workflow_id: UUID) -> Workflow:
    workflow = await session.get(Workflow, workflow_id)
    if workflow is None or workflow.owner_user_id != user.id:
        raise HTTPException(404, "워크플로를 찾을 수 없습니다.")
    return workflow


Owned = Annotated[Workflow, Depends(owned)]


def _latest(workflow_id):
    return select(func.max(WorkflowRelease.release_no)).where(WorkflowRelease.workflow_id == workflow_id)


def summary(workflow: Workflow, latest: int | None) -> dict:
    return {"id": str(workflow.id), "name": workflow.name, "latest_release_no": latest, "updated_at": workflow.updated_at}


def release_out(release: WorkflowRelease, publisher: dict | None) -> dict:
    return {"release_no": release.release_no, "note": release.note, "published_by": publisher,
            "published_at": release.published_at}


async def detail(session: Database, workflow: Workflow) -> dict:
    rows = (await session.execute(
        select(WorkflowRelease, User.id, User.name, Dept.name)
        .outerjoin(User, User.id == WorkflowRelease.published_by).outerjoin(Dept, Dept.id == User.dept_id)
        .where(WorkflowRelease.workflow_id == workflow.id).order_by(WorkflowRelease.release_no.desc()))).all()
    releases = [release_out(r, {"id": uid, "name": name, "dept_name": dept} if uid else None) for r, uid, name, dept in rows]
    return {**summary(workflow, releases[0]["release_no"] if releases else None),
            "draft_graph": workflow.draft_graph or EMPTY_GRAPH, "releases": releases}


@router.get("", dependencies=[require_page("workflows")])
async def list_workflows(user: CurrentUser, session: Database):
    rows = await session.execute(select(Workflow, _latest(Workflow.id).scalar_subquery())
                                 .where(Workflow.owner_user_id == user.id).order_by(Workflow.updated_at.desc()))
    return [summary(workflow, latest) for workflow, latest in rows]


@router.post("", status_code=201, dependencies=[require_page("new.workflow")])
async def create_workflow(body: WorkflowIn, user: CurrentUser, session: Database):
    workflow = Workflow(owner_user_id=user.id, name=body.name, draft_graph=EMPTY_GRAPH)
    session.add(workflow)
    await session.flush()
    await session.refresh(workflow)
    result = await detail(session, workflow)
    await session.commit()
    return result


@router.post("/draft-from-text", dependencies=[require_page("workflows.edit")])
async def draft_from_text(body: DraftTextIn, user: CurrentUser, session: Database, live: Live):
    """말로 설명해 워크플로 초안을 만든다. 저장하지 않고 그래프만 돌려준다."""
    model_id = body.model_id or draft_config().get("model_id")
    if model_id is not None and model_id not in load_catalog().models:
        raise HTTPException(422, "고를 수 없는 모델입니다.")
    agents = await visible_agents(session, user)
    try:
        graph, summary = await draft_workflow(live.execution.resolve_model(model_id), body.prompt, agents,
                                              live.execution.tools)
    except DraftError as error:
        if str(error).startswith("초안 그래프"):
            raise HTTPException(422, f"{error} 설명을 조금 더 자세히 적어 다시 시도해 주세요.") from error
        raise HTTPException(502, "초안을 만들지 못했어요. 잠시 뒤 다시 시도해 주세요.") from error
    except RuntimeError as error:  # 모델 주소·키 설정이 없을 때
        raise HTTPException(503, "초안 모델의 서버 설정을 확인해 주세요.") from error
    return {"graph": graph, "summary": summary}


@router.get("/{workflow_id}", dependencies=[require_page("workflows")])
async def get_workflow(workflow: Owned, session: Database):
    return await detail(session, workflow)


@router.put("/{workflow_id}", dependencies=[require_page("workflows.edit")])
async def save_draft(body: DraftIn, workflow: Owned, session: Database):
    workflow.name, workflow.draft_graph = body.name, body.draft_graph
    workflow.updated_at = datetime.now(timezone.utc)
    result = await detail(session, workflow)
    await session.commit()
    return result


@router.post("/{workflow_id}/releases", status_code=201, dependencies=[require_page("workflows.publish")])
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


@router.post("/{workflow_id}/runs", status_code=202, dependencies=[require_page("workflows.run")])
async def start_run(body: RunIn, workflow: Owned, user: CurrentUser, session: Database, live: Live):
    latest = await session.scalar(_latest(workflow.id))
    if latest is None:
        raise HTTPException(409, "배포된 버전이 있어야 실행할 수 있습니다.")
    try:
        prepared = await open_workflow_run(workflow.id, latest, user.login_id, body.inputs, live.execution,
                                           sessions=live.sessions)
    except UnsupportedGraph as error:
        raise HTTPException(422, str(error)) from error
    live.start_workflow(prepared, body.inputs)
    return {"thread_id": str(prepared.run_id)}
