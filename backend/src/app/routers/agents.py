from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from app.routers.auth import CurrentUser, Database
from app.services.agent_execution import AgentExecution
from app.services.agent_sharing import (
    Scope, can_use_agent, decide_share, request_share, require_agent_edit, visible_agents, visible_share_requests,
)
from core.run_context import RunContext
from db.models import Agent, AgentShareRequest, AgentVersion, ChatSession, User, UserRole
from permission.contracts import Principal

router = APIRouter(prefix="/api", tags=["agent sharing"])


class AgentIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    draft_spec: dict = Field(default_factory=dict)


class AgentPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    draft_spec: dict | None = None


class AgentSummary(BaseModel):
    id: int
    name: str
    scope: Literal["personal", "dept", "company"]
    created_by: str
    creator_name: str


class AgentLists(BaseModel):
    personal: list[AgentSummary] = Field(default_factory=list)
    dept: list[AgentSummary] = Field(default_factory=list)
    company: list[AgentSummary] = Field(default_factory=list)


class ShareIn(BaseModel):
    scope: Scope
    comment: str | None = Field(default=None, max_length=2000)


class DecisionIn(BaseModel):
    approved: bool
    comment: str | None = Field(default=None, max_length=2000)


class RunIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    message: str = Field(min_length=1, max_length=20000)


def get_agent_execution(request: Request) -> AgentExecution:
    execution = getattr(request.app.state, "agent_execution", None)
    if execution is None:
        raise HTTPException(503, "에이전트 실행 환경이 준비되지 않았습니다.")
    return execution


async def agent_out(session: Database, agent: Agent):
    creator = await session.get(User, agent.owner_user_id)
    return {"id": agent.id, "name": agent.name, "scope": agent.scope,
            "created_by": creator.login_id, "creator_name": creator.name}


async def shares_out(session: Database, shares: list[AgentShareRequest]):
    ids = {value for share in shares for value in (
        share.requester_id, share.approver_id, share.dept_approved_by, share.decided_by
    ) if value is not None}
    rows = await session.execute(select(User.id, User.login_id).where(User.id.in_(ids)))
    users = {user_id: login_id for user_id, login_id in rows}
    return [{
        "id": share.id, "agent_id": share.agent_id, "version_no": share.version_no,
        "scope": share.requested_scope, "status": share.status,
        "stage": ("admin" if share.dept_approved_by else "dept_head") if share.status == "pending" else None,
        "requested_by": users.get(share.requester_id),
        "approver": users.get(share.approver_id) if share.status == "pending" else None,
        "dept_approved_by": users.get(share.dept_approved_by), "decided_by": users.get(share.decided_by),
        "comment": share.comment, "dept_approved_comment": share.dept_approved_comment,
        "decision_comment": share.decision_comment,
    } for share in shares]


@router.get("/agents", response_model=AgentLists)
async def list_agents(user: CurrentUser, session: Database):
    groups = {"personal": [], "dept": [], "company": []}
    for row in await visible_agents(session, user):
        groups[row["scope"]].append(row)
    return groups


@router.post("/agents", status_code=201)
async def create_agent(body: AgentIn, user: CurrentUser, session: Database):
    agent = Agent(owner_user_id=user.id, **body.model_dump())
    session.add(agent)
    await session.flush()
    result = await agent_out(session, agent)
    await session.commit()
    return result


@router.get("/agents/{agent_id}")
async def get_agent(agent_id: int, user: CurrentUser, session: Database):
    if not await can_use_agent(session, agent_id, user.login_id):
        raise HTTPException(404, "볼 수 있는 에이전트가 없습니다.")
    return await agent_out(session, await session.get(Agent, agent_id))


@router.patch("/agents/{agent_id}")
async def edit_agent(agent_id: int, body: AgentPatch, user: CurrentUser, session: Database):
    agent = await require_agent_edit(session, agent_id, user.login_id)
    for key, value in body.model_dump(exclude_none=True).items():
        setattr(agent, key, value)
    agent.updated_at = datetime.now(timezone.utc)
    result = await agent_out(session, agent)
    await session.commit()
    return result


@router.post("/agents/{agent_id}/publish", status_code=201)
async def publish_agent(agent_id: int, user: CurrentUser, session: Database):
    agent = await require_agent_edit(session, agent_id, user.login_id)
    latest = await session.scalar(select(func.max(AgentVersion.version_no)).where(AgentVersion.agent_id == agent_id))
    version = (latest or 0) + 1
    session.add(AgentVersion(agent_id=agent_id, version_no=version, spec=agent.draft_spec, published_by=user.id))
    await session.commit()
    return {"agent_id": agent_id, "version_no": version}


@router.post("/agents/{agent_id}/run")
async def run_agent(
    agent_id: int, body: RunIn, user: CurrentUser, session: Database,
    execution: Annotated[AgentExecution, Depends(get_agent_execution)],
):
    if not await can_use_agent(session, agent_id, user.login_id):
        raise HTTPException(404, "실행할 수 있는 에이전트가 없습니다.")
    version = await session.scalar(select(AgentVersion).where(AgentVersion.agent_id == agent_id)
                                   .order_by(AgentVersion.version_no.desc()).limit(1))
    if version is None:
        raise HTTPException(409, "게시된 버전이 필요합니다.")
    try:
        graph = execution.build(version.spec)
    except (KeyError, ValueError) as error:
        raise HTTPException(422, "게시된 에이전트의 모델·도구·설정을 확인해 주세요.") from error
    except RuntimeError as error:
        raise HTTPException(503, "에이전트 모델의 서버 설정을 확인해 주세요.") from error

    roles = tuple((await session.scalars(select(UserRole.role).where(UserRole.user_id == user.id))).all())
    principal = Principal(user.login_id, roles, {"dept_id": user.dept_id, "position": user.position,
                                                "security_grade": user.security_grade, "job": user.job})
    version_no = version.version_no
    chat = ChatSession(user_id=user.id, agent_id=agent_id, agent_version_no=version_no)
    session.add(chat)
    await session.flush()
    session_id = str(chat.id)
    await session.commit()
    context = RunContext(principal, session_id=session_id, agent_id=str(agent_id), run_id=session_id)
    outcome = await execution.runner.start(
        graph, thread_id=session_id, ctx=context, inputs={"messages": [("user", body.message)]},
    )
    return {"session_id": session_id, "agent_id": agent_id, "version_no": version_no,
            "status": outcome.status, "reply": outcome.reply, "approval_ids": outcome.approvals}


@router.post("/agents/{agent_id}/share-requests", status_code=201)
async def create_share(agent_id: int, body: ShareIn, user: CurrentUser, session: Database):
    share = await request_share(session, agent_id, user.login_id, body.scope, body.comment)
    (result,) = await shares_out(session, [share])
    await session.commit()
    return result


@router.get("/share-requests")
async def list_shares(user: CurrentUser, session: Database):
    return await shares_out(session, await visible_share_requests(session, user.login_id))


@router.post("/share-requests/{request_id}/decision")
async def review_share(request_id: int, body: DecisionIn, user: CurrentUser, session: Database):
    share = await decide_share(session, request_id, user.login_id, body.approved, body.comment)
    (result,) = await shares_out(session, [share])
    await session.commit()
    return result
