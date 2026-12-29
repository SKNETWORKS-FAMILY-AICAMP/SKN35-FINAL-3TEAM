from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import cast, func, or_, select, update
from sqlalchemy.dialects.postgresql import JSONPATH
from sqlalchemy.orm import aliased

from agents.deep.builder import require_tools
from agents.deep.subagents import load_subagents
from agents.workflow.nodes import tool_params
from app.routers.auth import CurrentUser, Database
from app.routers.knowledge import readable_documents
from app.routers.runs import Live
from app.routers.templates import template_visible
from app.services.agent_drafts import (
    DraftError, admit_draft_model, draft_edit, draft_from_published, draft_model, draft_model_id, new_spec,
    is_agent_ref, resolve_agent_refs, spec_ready,
)
from app.services.agent_execution import AGENT_SPEC, AgentExecution
from app.services.agent_sharing import (
    Scope, can_decide_share, can_manage_agent, can_use_agent, decide_share, default_agent, request_share, require_agent_edit,
    screen_spec, stop_agent_sharing,
    visible_agents, visible_share_requests,
)
from app.services.auth import principal_for
from app.services.live_runs import TestThread, docs_denial, new_test_thread, test_agent_id
from app.services.mcp_servers import is_extra
from app.services.runs import run_usage
from app.services.template_icons import without_icon
from app.services.workflow_sharing import decide_workflow_share, used_agents, visible_workflow_shares
from app.settings import settings
from core.middleware.stack import load_middleware_config
from core.models import load_catalog, model_ready
from core.run_context import RunContext, knowledge_of
from db.models import (Agent, AgentShareRequest, AgentTemplate, AgentVersion, AuditLog, ChatSession, Dept, Doc, User,
                       Workflow, WorkflowRelease, WorkflowShareRequest)
from permission.contracts import ADMIN, DEPT_HEAD, Decision
from permission.store import audit_text

router = APIRouter(prefix="/api", tags=["agent sharing"])

ShareId = Annotated[str, Path(pattern=r"^w?\d{1,18}$")]  # 숫자는 에이전트, w 로 시작하면 워크플로 공유 요청


class AgentIn(BaseModel):
    """시작 방법: 빈 에이전트 · 말로 설명(draft_spec) · 추천 템플릿(from_template_id) · 다른 에이전트 복사(from_agent_id)."""
    name: str = Field(min_length=1, max_length=100)
    description: str | None = None
    draft_spec: dict = Field(default_factory=dict)
    from_template_id: int | None = None
    from_agent_id: int | None = None


class DraftEditIn(BaseModel):
    spec: dict
    instruction: str = Field(min_length=1, max_length=4000)
    model_id: str | None = None  # 초안을 짜는 모델. 없으면 agent_draft.yaml, 그것도 없으면 기본 모델


class AgentPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    draft_spec: dict | None = None
    description: str | None = None


class PublishIn(BaseModel):
    note: str | None = Field(default=None, max_length=200)


class AgentSummary(BaseModel):
    id: int
    name: str
    scope: Literal["personal", "dept", "company"]
    created_by: str
    creator_name: str
    creator_id: int
    description: str | None = None
    latest_version_no: int | None = None
    updated_at: datetime
    status: Literal["draft", "published"]
    tools: list[str]
    subagent_count: int
    can_chat: bool
    weekly_runs: int
    weekly_tests: int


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
            "created_by": creator.login_id, "creator_name": creator.name, "creator_id": creator.id,
            "description": agent.description,
            "updated_at": agent.updated_at}


async def shares_out(session: Database, shares: list[AgentShareRequest], actor: User):
    ids = {value for share in shares for value in (
        share.requester_id, share.approver_id, share.dept_approved_by, share.decided_by
    ) if value is not None}
    rows = (await session.execute(select(User, Dept.name).join(Dept, Dept.id == User.dept_id)
                                  .where(User.id.in_(ids)))).all()
    users = {user.id: user.login_id for user, _ in rows}
    refs = {user.id: {"id": user.id, "name": user.name, "dept_name": dept} for user, dept in rows}
    names = dict((await session.execute(select(Agent.id, Agent.name)
                  .where(Agent.id.in_([share.agent_id for share in shares])))).all())
    decidable = {share.id: await can_decide_share(session, share, actor) for share in shares}
    return [{
        "id": share.id, "kind": "agent", "name": names[share.agent_id], "agent_id": share.agent_id, "version_no": share.version_no,
        "scope": share.requested_scope, "status": share.status,
        "stage": (ADMIN if share.requested_scope == "company" else DEPT_HEAD) if share.status == "pending" else None,
        "requested_by": users.get(share.requester_id),
        "approver": users.get(share.approver_id) if share.status == "pending" else None,
        "dept_approved_by": users.get(share.dept_approved_by), "decided_by": users.get(share.decided_by),
        "comment": share.comment, "dept_approved_comment": share.dept_approved_comment,
        "decision_comment": share.decision_comment,
        "safeguard": share.safeguard,  # 제출한 버전의 지시문 판정 (걸린 문장·위치)
        "agent": {"id": share.agent_id, "name": names[share.agent_id], "latest_version_no": share.version_no},
        "requester": refs.get(share.requester_id), "requested_scope": share.requested_scope,
        "requested_at": share.requested_at, "decided_at": share.decided_at,
        "decider": refs.get(share.decided_by),
        "can_decide": decidable[share.id],
    } for share in shares]


async def workflow_shares_out(session: Database, shares: list[WorkflowShareRequest], actor: User):
    """shares_out 과 같은 모양. id 는 에이전트 요청과 겹치지 않게 앞에 w 를 붙인다."""
    ids = {value for share in shares for value in (share.requester_id, share.decided_by) if value is not None}
    refs = {user.id: {"id": user.id, "name": user.name, "dept_name": dept} for user, dept in await session.execute(
        select(User, Dept.name).join(Dept, Dept.id == User.dept_id).where(User.id.in_(ids)))}
    names = dict((await session.execute(select(Workflow.id, Workflow.name)
                                        .where(Workflow.id.in_([share.workflow_id for share in shares])))).all())
    return [{
        "id": f"w{share.id}", "kind": "workflow", "name": names[share.workflow_id], "workflow_id": str(share.workflow_id),
        "version_no": share.release_no, "requested_scope": share.requested_scope, "status": share.status,
        "comment": share.comment, "decision_comment": share.decision_comment, "safeguard": None,
        "requester": refs.get(share.requester_id), "decider": refs.get(share.decided_by),
        "requested_at": share.requested_at, "decided_at": share.decided_at,
        "can_decide": await can_decide_share(session, share, actor),
    } for share in shares]


@router.get("/agents", response_model=AgentLists)
async def list_agents(
    user: CurrentUser, session: Database,
    q: Annotated[str, Query(max_length=200)] = "",
    status: Literal["draft", "published"] | None = None,
    tool: Annotated[str | None, Query(max_length=100)] = None,
):
    groups = {"personal": [], "dept": [], "company": []}
    search = q.strip().casefold()
    activity = {(agent_id, event_type): count for agent_id, event_type, count in await session.execute(
        select(AuditLog.agent_id, AuditLog.event_type, func.count()).where(
            AuditLog.user_id == user.id, AuditLog.agent_id.is_not(None),
            AuditLog.ts >= datetime.now(timezone.utc) - settings().stats,
            AuditLog.event_type.in_(("agent_run_finished", "agent_test_finished")),
        ).group_by(AuditLog.agent_id, AuditLog.event_type)
    )}
    for row in await visible_agents(session, user):
        published = row["latest_version_no"] is not None
        state = "published" if published else "draft"
        spec = row["published_spec"] if published else row["draft_spec"]
        spec = spec if isinstance(spec, dict) else {}
        raw_tools = spec.get("tools")
        tools = [name for name in raw_tools if isinstance(name, str)] if isinstance(raw_tools, list) else []
        subagents = spec.get("subagents")
        if (status and status != state) or (tool and tool not in tools):
            continue
        if search and not any(search in words.casefold() for words in (row["name"], row["description"] or "", *tools)):
            continue
        groups[row["scope"]].append({
            **row, "status": state, "tools": tools, "can_chat": published,
            "subagent_count": len(subagents) if isinstance(subagents, list) else 0,
            "weekly_runs": activity.get((row["id"], "agent_run_finished"), 0),
            "weekly_tests": activity.get((row["id"], "agent_test_finished"), 0),
        })
    return groups


@router.get("/catalog")
async def get_catalog(user: CurrentUser, session: Database, request: Request):
    models = load_catalog()
    execution = getattr(request.app.state, "agent_execution", None)
    egress = execution.egress if execution else None
    principal = await principal_for(session, user) if egress else None
    # 외부 모델 사용 권한 (egress.py): 막힌 모델은 allowed=false 와 이유를 같이 준다
    decisions = {m.id: await egress.model_decision(principal, m) for m in models.models.values()} if egress else {}
    tools = execution.tools if execution else {}
    hub = getattr(request.app.state, "mcp_hub", None)
    servers = await hub.options() if hub else []
    owner = hub.owners() if hub else {}
    return {
        "default_model": models.default,
        "models": [{"id": m.id, "label": m.label, "external": m.external,
                    "max_doc_grade": m.max_doc_grade, "small": m.small,
                    "available": model_ready(m),
                    "allowed": m.id not in decisions or decisions[m.id].decision is Decision.ALLOW,
                    "denied_reason": decisions[m.id].reason if m.id in decisions
                    and decisions[m.id].decision is not Decision.ALLOW else None}
                   for m in models.models.values()],
        "tools": [{"id": name, "display_name": (tool.metadata or {}).get("display_name", name),
                   "effect": (tool.metadata or {}).get("effect", "write"),
                   "needs_approval": (tool.metadata or {}).get("requires_approval", False)
                   or (tool.metadata or {}).get("effect") == "send",
                   "category": (tool.metadata or {}).get("domain"),
                   "description": (tool.metadata or {}).get("summary") or tool.description,
                   "uses_knowledge": bool((tool.metadata or {}).get("uses_knowledge")),
                   "mcp_server": owner.get(name), "mcp_extra": is_extra(tool), "params": tool_params(tool)}
                  for name, tool in tools.items()],
        "subagents": [{"id": key, "label": entry.label, "icon": entry.icon, "description": entry.spec.description, "tools": entry.spec.tools}
                      for key, entry in load_subagents().items() if all(name in tools for name in entry.spec.tools)],
        "middleware": [{"key": key, "label": value["label"], "description": value.get("description"),
                        "params": value.get("params", [])}
                       for key, value in load_middleware_config().selectable.items()],
        "mcp_servers": servers,
        # 서브에이전트로 쓸 수 있는 게시 에이전트. 초안 subagents 에 {agent_id, version_no, name?, description?} 로 넣는다.
        # 다른 게시 에이전트를 쓰는 에이전트는 서브에이전트로 쓸 수 없다 (한 단계만) — subagent_ok=false
        "published_agents": [{"id": row.id, "name": row.name, "description": row.description, "scope": row.scope,
                              "creator_name": row.creator_name, "mine": row.creator_id == user.id,
                              "tools": (row.published_spec or {}).get("tools") or [],
                              "latest_version_no": row.latest_version_no,
                              "subagent_ok": not any(is_agent_ref(item)
                                                     for item in (row.published_spec or {}).get("subagents") or [])}
                             for row in await visible_agents(session, user) if row.latest_version_no is not None],
    }


async def _starting_spec(body: AgentIn, user: User, session: Database, request: Request) -> dict:
    if body.from_template_id is not None and body.from_agent_id is not None:
        raise HTTPException(422, "템플릿과 복사할 에이전트 중 하나만 고를 수 있습니다.")
    if body.from_template_id is not None:
        template = await session.get(AgentTemplate, body.from_template_id, with_for_update=True)
        if template is None or not template_visible(template, user):
            raise HTTPException(404, "템플릿이 없거나 꺼져 있습니다.")
        execution = getattr(request.app.state, "agent_execution", None)
        if not spec_ready(template.spec, execution.tools if execution else {}, load_catalog()):
            raise HTTPException(409, "아직 준비 중인 템플릿입니다.")
        await session.execute(update(AgentTemplate).where(AgentTemplate.id == template.id)
                              .values(usage_count=AgentTemplate.usage_count + 1))
        return without_icon(template.spec)  # 카드 아이콘은 템플릿에만
    if body.from_agent_id is not None:
        if not await can_use_agent(session, body.from_agent_id, user.login_id):
            raise HTTPException(404, "복사할 수 있는 에이전트가 없습니다.")
        spec = await session.scalar(select(AgentVersion.spec).where(AgentVersion.agent_id == body.from_agent_id)
                                    .order_by(AgentVersion.version_no.desc()).limit(1))
        if spec is None:
            raise HTTPException(409, "배포된 버전이 있어야 복사할 수 있습니다.")
        return draft_from_published(spec)  # 최신 배포 버전을 내 개인 초안으로
    return body.draft_spec


@router.post("/agents", status_code=201)
async def create_agent(body: AgentIn, user: CurrentUser, session: Database, request: Request):
    spec = new_spec(body.name, await _starting_spec(body, user, session, request))
    agent = Agent(owner_user_id=user.id, name=body.name, description=body.description, draft_spec=spec)
    session.add(agent)
    await session.flush()
    result = await agent_out(session, agent)
    await session.commit()
    return result


@router.post("/agents/draft-edit")
async def draft_edit_agent(body: DraftEditIn, user: CurrentUser, session: Database,
                           execution: Annotated[AgentExecution, Depends(get_agent_execution)]):
    """말로 설명해 초안을 만들거나 고친다. 저장은 하지 않고 고친 초안만 돌려준다."""
    models = load_catalog()
    try:
        model_id = draft_model(models, body.model_id, draft_model_id())
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    try:
        await admit_draft_model(execution.egress, await principal_for(session, user), models, model_id)
    except PermissionError as error:
        raise HTTPException(403, str(error)) from error
    documents = await readable_documents(session, user)  # 지식으로 고를 후보
    await session.commit()  # 모델을 기다리는 동안 DB 연결을 쥐지 않는다
    try:
        async with execution.runner.measure("draft", user.login_id):
            spec, summary = await draft_edit(execution.resolve_model(model_id), body.spec, body.instruction,
                                             execution.tools, models, documents)
    except DraftError as error:
        raise HTTPException(502, "초안을 만들지 못했어요. 잠시 뒤 다시 시도해 주세요.") from error
    except RuntimeError as error:  # 모델 주소·키 설정이 없을 때
        raise HTTPException(503, "초안 모델의 서버 설정을 확인해 주세요.") from error
    return {"spec": spec, "summary": summary}


class DefaultAgentOut(BaseModel):
    id: int
    name: str
    description: str | None
    version_no: int


@router.get("/agents/default", response_model=DefaultAgentOut | None)
async def get_default_agent(user: CurrentUser, session: Database):
    """홈 입력칸과 새 대화 맨 위의 기본 에이전트. 없거나 아직 게시한 버전이 없으면 null."""
    agent = await default_agent(session, user.login_id)
    version = agent and await session.scalar(select(func.max(AgentVersion.version_no)).where(AgentVersion.agent_id == agent.id))
    if not agent or not version:
        return None
    return DefaultAgentOut(id=agent.id, name=agent.name, description=agent.description, version_no=version)


@router.get("/agents/{agent_id}")
async def get_agent(agent_id: int, user: CurrentUser, session: Database):
    if not await can_use_agent(session, agent_id, user.login_id):
        raise HTTPException(404, "볼 수 있는 에이전트가 없습니다.")
    agent = await session.get(Agent, agent_id)
    versions = (await session.execute(
        select(AgentVersion, User.name).outerjoin(User, User.id == AgentVersion.published_by)
        .where(AgentVersion.agent_id == agent_id).order_by(AgentVersion.version_no.desc())
    )).all()
    manages = await can_manage_agent(session, agent, user)
    pending = await session.scalar(select(AgentShareRequest.id).where(
        AgentShareRequest.agent_id == agent_id, AgentShareRequest.status == "pending").limit(1))
    dept = await session.get(Dept, user.dept_id)
    may_request = (agent.scope == "dept" or (agent.scope == "personal" and agent.owner_user_id == user.id))
    result = await agent_out(session, agent)
    return {**result, "can_manage": manages, "can_edit": manages and pending is None,
            "edit_block_reason": ("공유 승인 대기 중에는 설정을 변경할 수 없습니다." if manages and pending else None),
            "draft_spec": agent.draft_spec if manages else None, "share_pending": pending is not None,
            "can_request_share": bool(versions and pending is None and may_request and dept
                                      and dept.head_user_id not in (None, user.id)),
            "latest_version_no": versions[0][0].version_no if versions else None,
            "has_unpublished_changes": manages and (not versions or agent.updated_at > versions[0][0].published_at),
            "versions": [{"version_no": version.version_no, "note": version.note, "published_at": version.published_at,
                          "published_by": {"name": publisher} if publisher else None} for version, publisher in versions]}


@router.get("/agents/{agent_id}/versions/{version_no}")
async def get_agent_version(agent_id: int, version_no: int, user: CurrentUser, session: Database):
    """게시 버전이 무슨 일을 하는지 (워크플로 칸의 미리보기). 쓸 수 있는 에이전트는 복사도 할 수 있으므로 설정을 그대로 보인다."""
    spec = await session.scalar(select(AgentVersion.spec).where(
        AgentVersion.agent_id == agent_id, AgentVersion.version_no == version_no))
    if spec is None or not await can_use_agent(session, agent_id, user.login_id):
        raise HTTPException(404, "볼 수 있는 에이전트 버전이 없습니다.")
    agent = await session.get(Agent, agent_id)
    return {"agent_id": agent_id, "version_no": version_no, "description": agent.description,
            "can_edit": await can_manage_agent(session, agent, user), "system_prompt": spec.get("system_prompt") or "",
            "tools": spec.get("tools") or [], "subagents": len(spec.get("subagents") or []),
            "knowledge": len(spec.get("knowledge") or [])}


@router.patch("/agents/{agent_id}")
async def edit_agent(agent_id: int, body: AgentPatch, user: CurrentUser, session: Database):
    agent = await require_agent_edit(session, agent_id, user.login_id)
    for key, value in body.model_dump(exclude_unset=True).items():
        if value is not None or key == "description":
            setattr(agent, key, value)
    # DB 시각으로 남긴다: 게시 시각(published_at)도 DB now() 라, 앱 서버 시계가 DB 와 몇 초 어긋나도
    # '대화에 반영 안 한 변경'(updated_at > published_at) 비교가 틀리지 않는다
    agent.updated_at = func.now()
    await session.flush()
    await session.refresh(agent, ["updated_at"])
    result = await agent_out(session, agent)
    await session.commit()
    return result


def _refers_to(column, agent_id: int):
    """JSON 어디에든 {"agent_id": agent_id} 가 있는지 (워크플로 칸·서브에이전트 참조)."""
    return func.jsonb_path_exists(column, cast("$.** ? (@.agent_id == $id || @.agent_id == $text)", JSONPATH),
                                  func.jsonb_build_object("id", agent_id, "text", str(agent_id)))


async def agent_users(session: Database, agent_id: int, beyond_owner: int | None = None) -> list[str]:
    """이 에이전트를 쓰고 있는 워크플로·다른 에이전트 이름과 만든 사람. 지우면 그쪽이 깨지므로 먼저 알려 준다.
    beyond_owner 를 주면 그 사람만 쓰게 되었을 때 깨지는 것만: 남이 만들었거나 공유 중인 것.
    이때 실행되지 않는 지난 워크플로 버전은 보지 않는다 (남의 지난 버전 때문에 공유를 영영 못 끄지 않게)."""
    releases = select(WorkflowRelease.workflow_id).where(_refers_to(WorkflowRelease.graph, agent_id))
    workflows = select(Workflow.name, User.name).join(User, User.id == Workflow.owner_user_id)
    agents = select(Agent.name, User.name).join(User, User.id == Agent.owner_user_id).where(Agent.id != agent_id, or_(
        _refers_to(Agent.draft_spec, agent_id),
        Agent.id.in_(select(AgentVersion.agent_id).where(_refers_to(AgentVersion.spec, agent_id)))))
    if beyond_owner is not None:
        shared = select(WorkflowShareRequest.id).where(WorkflowShareRequest.status.in_(("approved", "pending")))
        newer = aliased(WorkflowRelease)
        releases = releases.where(or_(
            ~select(newer.workflow_id).where(newer.workflow_id == WorkflowRelease.workflow_id,
                                             newer.release_no > WorkflowRelease.release_no).exists(),
            shared.where(WorkflowShareRequest.workflow_id == WorkflowRelease.workflow_id,
                         WorkflowShareRequest.release_no == WorkflowRelease.release_no).exists()))
        workflows = workflows.where(or_(Workflow.owner_user_id != beyond_owner,
                                        shared.where(WorkflowShareRequest.workflow_id == Workflow.id).exists()))
        agents = agents.where(or_(Agent.owner_user_id != beyond_owner, Agent.scope != "personal"))
    workflows = workflows.where(or_(_refers_to(Workflow.draft_graph, agent_id), Workflow.id.in_(releases)))
    return ([f"워크플로 '{name}'({owner})" for name, owner in (await session.execute(workflows)).all()]
            + [f"에이전트 '{name}'({owner})" for name, owner in (await session.execute(agents)).all()])


def _in_use(users: list[str], action: str) -> HTTPException:
    return HTTPException(409, f"{', '.join(users[:3])}{' 외' if len(users) > 3 else ''}에서 쓰고 있어 {action} 수 없어요. "
                              "그쪽에서 먼저 빼 주세요.")


@router.delete("/agents/{agent_id}", status_code=204)
async def delete_agent(agent_id: int, user: CurrentUser, session: Database):
    """에이전트와 게시 버전·공유 기록·지식 고정·전용 기억을 지운다 (DB 외래키 CASCADE).
    대화는 목록에 남기고 '에이전트 삭제됨'으로 표시한다 (agent_removed, 외래키는 SET NULL). 이어서 보낼 수는 없다.
    관리할 수 있는 사람만, 공유 결재 중이 아닐 때만. 워크플로나 다른 에이전트가 쓰고 있으면 409."""
    agent = await require_agent_edit(session, agent_id, user.login_id)
    users = await agent_users(session, agent_id)
    if users:
        raise _in_use(users, "지울")
    session.add(AuditLog(event_type="agent_deleted", user_id=user.id, agent_id=agent_id, target_type="agent",
                         target_id=agent_id, context={"name": agent.name, "scope": agent.scope}))
    await session.execute(update(ChatSession).where(ChatSession.agent_id == agent_id).values(agent_removed=True))
    await session.delete(agent)
    await session.commit()


@router.post("/agents/{agent_id}/publish", status_code=201)
async def publish_agent(agent_id: int, user: CurrentUser, session: Database, request: Request,
                        execution: Annotated[AgentExecution, Depends(get_agent_execution)], body: PublishIn | None = None):
    agent = await require_agent_edit(session, agent_id, user.login_id)
    latest = await session.scalar(select(func.max(AgentVersion.version_no)).where(AgentVersion.agent_id == agent_id))
    version = (latest or 0) + 1
    try:  # 게시 에이전트 참조는 확인만 하고 참조 모양으로 저장한다 (버전 spec 은 실행할 때마다 다시 읽고 권한 확인)
        spec = await resolve_agent_refs(session, agent.draft_spec, user.login_id, attach=False)
        runnable = AGENT_SPEC.validate_python(await resolve_agent_refs(session, agent.draft_spec, user.login_id))
    except (KeyError, ValidationError) as error:
        raise HTTPException(422, "초안의 모델·도구·서브에이전트를 확인해 주세요.") from error
    require_tools(runnable, execution.tools)  # 대화에서 막힐 에이전트는 게시하지 않는다 (참조한 에이전트의 도구까지)
    screened = await screen_spec(getattr(request.app.state, "publish_judge", None), spec)
    session.add(AgentVersion(agent_id=agent_id, version_no=version, spec=spec, published_by=user.id,
                             note=body.note if body else None, safeguard=screened))
    if screened and screened["flagged"]:  # 게시는 막지 않는다 (본인만 쓰는 버전). 공유 요청은 막는다 (agent_sharing)
        session.add(AuditLog(event_type="prompt_risk", user_id=user.id, agent_id=agent_id,
                             target_type="agent_version", target_id=version, context=screened))
    session.add(AuditLog(event_type="agent_published", user_id=user.id, agent_id=agent_id, target_type="agent",
                         target_id=agent_id, context={"name": agent.name, "version_no": version}))
    await session.commit()
    return {"agent_id": agent_id, "version_no": version, "safeguard": screened}


class TestRunIn(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    thread_id: str | None = None


@router.post("/agents/{agent_id}/test-runs", status_code=202)
async def test_run_agent(
    agent_id: int, body: TestRunIn, user: CurrentUser, session: Database,
    execution: Annotated[AgentExecution, Depends(get_agent_execution)], live: Live,
):
    """저장한 초안으로 시험 대화. 배포 전에도 되고 대화 목록에는 남지 않는다. 진행은 /api/threads/:id/events."""
    agent = await require_agent_edit(session, agent_id, user.login_id)
    try:
        spec = await resolve_agent_refs(session, agent.draft_spec, user.login_id)
    except KeyError as error:
        raise HTTPException(422, "초안의 모델·도구·서브에이전트를 확인해 주세요.") from error
    try:
        graph = execution.build(spec)
    except (KeyError, ValueError) as error:
        raise HTTPException(422, "초안의 모델·도구·서브에이전트를 확인해 주세요.") from error
    except RuntimeError as error:
        raise HTTPException(503, "에이전트 모델의 서버 설정을 확인해 주세요.") from error
    # 이어 가는 대화는 내 것일 때만. 서버를 다시 켜 잊었거나 남의 것이면 새 시험 대화로 시작한다
    thread_id = body.thread_id
    if not (thread_id and test_agent_id(thread_id) == agent_id and live.test_owner(thread_id) == user.id):
        thread_id = new_test_thread(agent_id)
    elif denied := await docs_denial(session, graph, thread_id, user.id):
        raise HTTPException(403, denied)
    ctx = RunContext(await principal_for(session, user), session_id=thread_id, agent_id=str(agent_id), run_id=thread_id,
                     memory="read", knowledge=knowledge_of(spec))  # 시험에선 기억을 읽기만
    live.start_test(thread_id, TestThread(user.id, agent_id, ctx), graph, body.message)
    return {"thread_id": thread_id}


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
    spec = await resolve_agent_refs(session, version.spec, user.login_id)
    try:
        graph = execution.build(spec)
    except (KeyError, ValueError) as error:
        raise HTTPException(422, "게시된 에이전트의 모델·도구·설정을 확인해 주세요.") from error
    except RuntimeError as error:
        raise HTTPException(503, "에이전트 모델의 서버 설정을 확인해 주세요.") from error

    principal = await principal_for(session, user)
    user_id = user.id
    version_no = version.version_no
    chat = ChatSession(user_id=user.id, agent_id=agent_id, agent_version_no=version_no)
    session.add(chat)
    await session.flush()
    session_id = str(chat.id)
    await session.commit()
    context = RunContext(principal, session_id=session_id, agent_id=str(agent_id), run_id=session_id, memory="write",
                         knowledge=knowledge_of(spec))
    try:
        outcome = await execution.runner.start(
            graph, thread_id=session_id, ctx=context, inputs={"messages": [("user", body.message)]},
        )
    except Exception:
        session.add(AuditLog(event_type="agent_run_finished", user_id=user_id, agent_id=agent_id,
                             executed=True, tool_ok=False))
        await session.commit()
        raise
    if outcome.status == "completed":
        session.add(AuditLog(event_type="agent_run_finished", user_id=user_id, agent_id=agent_id,
                             executed=True, tool_ok=True, context=run_usage(outcome.state)))
        await session.commit()
    return {"session_id": session_id, "agent_id": agent_id, "version_no": version_no,
            "status": outcome.status, "reply": outcome.reply, "approval_ids": outcome.approvals}


@router.post("/agents/{agent_id}/share-requests", status_code=201)
async def create_share(agent_id: int, body: ShareIn, user: CurrentUser, session: Database):
    share = await request_share(session, agent_id, user.login_id, body.scope, body.comment)
    (result,) = await shares_out(session, [share], user)
    await session.commit()
    return result


@router.delete("/agents/{agent_id}/share", status_code=204)
async def stop_share(agent_id: int, user: CurrentUser, session: Database):
    """공유 그만하기: 전사 공유는 관리자가, 부서 공유는 그 부서장이 끈다. 만든 사람만 쓰는 상태로 돌아간다."""
    agent = await require_agent_edit(session, agent_id, user.login_id)
    if agent.scope == "personal":
        raise HTTPException(409, "공유 중인 에이전트가 아닙니다.")
    if agent.is_default:
        raise HTTPException(409, "모든 직원이 쓰는 기본 에이전트라 공유를 끌 수 없습니다.")
    if users := await agent_users(session, agent_id, beyond_owner=agent.owner_user_id):
        raise _in_use(users, "공유를 끌")
    session.add(AuditLog(event_type="agent_share_stopped", user_id=user.id, agent_id=agent_id, target_type="agent",
                         target_id=agent_id, context={"name": agent.name, "scope": agent.scope}))
    await stop_agent_sharing(session, agent, user)
    await session.commit()


@router.get("/share-requests")
async def list_shares(user: CurrentUser, session: Database,
                      status: Literal["pending", "approved", "rejected"] | None = None):
    """에이전트와 워크플로의 공유 요청을 최근 순으로."""
    items = [*await shares_out(session, await visible_share_requests(session, user.login_id), user),
             *await workflow_shares_out(session, await visible_workflow_shares(session, user.login_id), user)]
    return sorted((item for item in items if status is None or item["status"] == status),
                  key=lambda item: item["requested_at"], reverse=True)


async def _workflow_share_detail(session: Database, request_id: int, user: User) -> dict:
    share = next((item for item in await visible_workflow_shares(session, user.login_id) if item.id == request_id), None)
    if share is None:
        raise HTTPException(404, "공유 요청을 찾을 수 없습니다.")
    graph = await session.scalar(select(WorkflowRelease.graph).where(
        WorkflowRelease.workflow_id == share.workflow_id, WorkflowRelease.release_no == share.release_no))
    (item,) = await workflow_shares_out(session, [share], user)
    return {**item, "submitted_graph": graph, "agents": await used_agents(session, graph, share.dept_id)}


@router.get("/share-requests/{request_id}")
async def share_detail(request_id: ShareId, user: CurrentUser, session: Database):
    """결정하기 전에 보는 제출본 (지시문·도구·지식 문서, 워크플로는 단계와 쓰는 에이전트).
    목록에 보이는 사람(요청자·결정하는 부서장·관리자)만 연다."""
    if request_id.startswith("w"):
        return await _workflow_share_detail(session, int(request_id[1:]), user)
    share = next((item for item in await visible_share_requests(session, user.login_id) if item.id == int(request_id)), None)
    if share is None:
        raise HTTPException(404, "공유 요청을 찾을 수 없습니다.")
    agent = await session.get(Agent, share.agent_id)
    version = await session.scalar(select(AgentVersion).where(
        AgentVersion.agent_id == share.agent_id, AgentVersion.version_no == share.version_no,
    ))
    (item,) = await shares_out(session, [share], user)
    picked = [int(doc_id) for doc_id in (version.spec.get("knowledge") or [])] if version else []
    docs = await session.execute(select(Doc.id, Doc.title, Doc.security_grade, Doc.scope).where(
        Doc.id.in_(picked), Doc.deleted_at.is_(None)).order_by(Doc.title))
    knowledge = [{"id": doc_id, "title": title, "security_grade": grade, "scope": scope} for doc_id, title, grade, scope in docs]
    return {**item, "source_scope": agent.scope if share.status == "pending" else None,
            "description": agent.description, "submitted_spec": version.spec if version else None,
            "knowledge": knowledge, "missing_knowledge": len(set(picked)) - len(knowledge)}


@router.post("/share-requests/{request_id}/decision")
async def review_share(request_id: ShareId, body: DecisionIn, user: CurrentUser, session: Database):
    if request_id.startswith("w"):
        share = await decide_workflow_share(session, int(request_id[1:]), user.login_id, body.approved, body.comment)
        (result,) = await workflow_shares_out(session, [share], user)
    else:
        share = await decide_share(session, int(request_id), user.login_id, body.approved, body.comment)
        (result,) = await shares_out(session, [share], user)
    session.add(AuditLog(  # 에이전트·워크플로를 지우면 공유 요청도 지워지므로 결정은 감사 로그에도 남긴다
        event_type="share_decided", user_id=user.id, agent_id=share.agent_id if result["kind"] == "agent" else None,
        approval=share.status, reason=audit_text(share.decision_comment), target_type=f"{result['kind']}_share_request",
        target_id=share.id, context={"kind": result["kind"], "name": result["name"], "version_no": result["version_no"],
                                     "scope": share.requested_scope,
                                     "requester": {"id": share.requester_id, "name": (result["requester"] or {}).get("name")}}))
    await session.commit()
    return result
