"""Server-side permissions and decisions for sharing published agents."""

import asyncio
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Literal

from sqlalchemy import and_, case, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agents.deep.subagents import load_subagents
from core.safeguard import Judge, load_config
from db.models import Agent, AgentAssignment, AgentShareRequest, AgentVersion, Dept, Notification, User, UserRole
from permission.contracts import ADMIN, DEPT_HEAD

Scope = Literal["dept", "company"]
SHARE_TARGETS = {"personal": ("dept", "company"), "dept": ("company",)}


def person_label(user: User) -> str:
    return f"{user.name} ({user.position})" if user.position else user.name


def _share_notice(session: AsyncSession, *, user_id: int, kind: str, title: str, body: str,
                  request: AgentShareRequest, agent: Agent, status: str) -> None:
    """Queue a durable inbox notification in the caller's share-request transaction."""
    session.add(Notification(
        user_id=user_id, kind=kind, title=title[:200], body=body,
        payload={"key": f"share:{request.id}:{status}:{user_id}", "share_request_id": request.id,
                 "agent_id": agent.id, "status": status},
    ))


class ShareError(ValueError):
    pass


class ShareDenied(ShareError):
    pass


class ShareNotFound(ShareError):
    pass


async def active_user(session: AsyncSession, login_id: str) -> User:
    user = await session.scalar(select(User).where(User.login_id == login_id, User.is_active))
    if user is None:
        raise ShareDenied("활성 사용자를 찾을 수 없습니다.")
    return user


async def has_role(session: AsyncSession, user_id: int, role: str) -> bool:
    return await session.get(UserRole, (role, user_id)) is not None


async def _agent(session: AsyncSession, agent_id: int) -> Agent:
    agent = await session.scalar(select(Agent).where(Agent.id == agent_id).with_for_update())
    if agent is None or agent.status != "active":
        raise ShareNotFound("공유할 수 있는 에이전트가 없습니다.")
    return agent


async def department_head(session: AsyncSession, requester: User) -> User:
    dept = await session.get(Dept, requester.dept_id)
    head = await session.get(User, dept.head_user_id) if dept and dept.head_user_id else None
    if (head is None or not head.is_active or head.dept_id != requester.dept_id or head.id == requester.id
            or not await has_role(session, head.id, DEPT_HEAD)):
        raise ShareError("요청자와 다른 활성 소속 부서장이 필요합니다.")
    return head


async def _require_share_requester(session: AsyncSession, agent: Agent, requester: User) -> None:
    if agent.scope == "personal" and agent.owner_user_id == requester.id:
        return
    if agent.scope == "dept" and await session.get(AgentAssignment, (agent.id, requester.dept_id)) is not None:
        return
    raise ShareDenied("개인 에이전트의 제작자나 공유 대상 부서원만 요청할 수 있습니다.")


async def _latest_version(session: AsyncSession, agent_id: int) -> int | None:
    return await session.scalar(
        select(AgentVersion.version_no).where(AgentVersion.agent_id == agent_id)
        .order_by(AgentVersion.version_no.desc()).limit(1)
    )


async def _pending(session: AsyncSession, agent_id: int) -> bool:
    return await session.scalar(select(AgentShareRequest.id).where(
        AgentShareRequest.agent_id == agent_id, AgentShareRequest.status == "pending"
    ).limit(1)) is not None


def covered_by(scope: str, dept_id: int | None):
    """이 범위의 사람들이 모두 쓸 수 있는 에이전트인지. 전사면 전사 에이전트, 부서면 전사이거나 그 부서에 배정된 부서 에이전트."""
    assigned = select(AgentAssignment.agent_id).where(AgentAssignment.agent_id == Agent.id,
                                                      AgentAssignment.dept_id == dept_id).exists()
    company = and_(Agent.status == "active", Agent.scope == "company")
    return company if scope == "company" else or_(
        company, and_(Agent.status == "active", Agent.scope == "dept", assigned))


async def _require_refs_shared(session: AsyncSession, agent_id: int, version_no: int, scope: str, dept_id: int | None) -> None:
    """서브에이전트로 쓴 게시 에이전트도 공유하려는 범위의 사람들이 쓸 수 있어야 한다."""
    spec = await session.scalar(select(AgentVersion.spec).where(AgentVersion.agent_id == agent_id,
                                                                AgentVersion.version_no == version_no))
    ref_ids = {int(item["agent_id"]) for item in (spec or {}).get("subagents") or []
               if isinstance(item, dict) and "agent_id" in item}
    if not ref_ids:
        return
    ok = set((await session.scalars(select(Agent.id).where(Agent.id.in_(ref_ids), covered_by(scope, dept_id)))).all())
    if missing := ref_ids - ok:
        names = (await session.scalars(select(Agent.name).where(Agent.id.in_(missing)))).all()
        raise ShareError(f"서브에이전트로 쓴 에이전트({', '.join(names) or '삭제됨'})가 아직 이 범위에 공유되지 않았습니다. "
                         "그 에이전트를 먼저 공유해 주세요.")


async def platform_admin(session: AsyncSession, requester: User) -> int:
    """전사 공유 요청을 받을 관리자 (요청자 말고 활성 관리자 중 첫 사람). 결정은 관리자 누구나 할 수 있다."""
    admin = await session.scalar(select(User.id).join(UserRole, UserRole.user_id == User.id).where(
        User.is_active, UserRole.role == ADMIN, User.id != requester.id).order_by(User.id).limit(1))
    if admin is None:
        raise ShareError("전사 공유를 승인할 별도의 활성 관리자가 없습니다.")
    return admin


async def can_decide_share(session: AsyncSession, request: AgentShareRequest, actor: User) -> bool:
    """부서 공유는 지정된 부서장이, 전사 공유는 요청자가 아닌 관리자 누구나 결정한다."""
    if request.status != "pending" or actor.id == request.requester_id:
        return False
    if request.requested_scope == "company":
        return await has_role(session, actor.id, ADMIN)
    return actor.id == request.approver_id


def _visible_to(actor: User):
    assigned_dept = select(AgentAssignment.agent_id).where(
        AgentAssignment.agent_id == Agent.id, AgentAssignment.dept_id == actor.dept_id,
    ).exists()
    return and_(Agent.status == "active", or_(
        and_(Agent.scope == "personal", Agent.owner_user_id == actor.id),
        and_(Agent.scope == "dept", assigned_dept),
        Agent.scope == "company",
    ))


async def visible_agents(session: AsyncSession, actor: User):
    """고를 수 있는 에이전트 목록 (에이전트 목록·서브에이전트·워크플로 칸). 기본 에이전트는 따로 보여 주므로 뺀다."""
    published_spec = (select(AgentVersion.spec).where(AgentVersion.agent_id == Agent.id)
                      .order_by(AgentVersion.version_no.desc()).limit(1).correlate(Agent).scalar_subquery())
    own_draft = case((and_(Agent.owner_user_id == actor.id, Agent.scope == "personal"), Agent.draft_spec))
    rows = await session.execute(
        select(Agent.id, Agent.name, Agent.scope, Agent.description, Agent.updated_at,
               own_draft.label("draft_spec"), published_spec.label("published_spec"),
               User.login_id.label("created_by"), User.name.label("creator_name"), User.id.label("creator_id"),
               select(func.max(AgentVersion.version_no)).where(AgentVersion.agent_id == Agent.id)
               .correlate(Agent).scalar_subquery().label("latest_version_no"))
        .join(User, User.id == Agent.owner_user_id)
        .where(_visible_to(actor), Agent.is_default.is_(False))
        .order_by(Agent.updated_at.desc(), Agent.id.desc())
    )
    return rows.mappings().all()


async def default_agent(session: AsyncSession, login_id: str) -> Agent | None:
    """이 직원이 쓸 수 있는 기본 에이전트 (홈·새 대화 맨 위). 없거나 꺼졌으면 None."""
    actor = await active_user(session, login_id)
    return await session.scalar(select(Agent).where(Agent.is_default, _visible_to(actor)))


async def can_use_agent(session: AsyncSession, agent_id: int, login_id: str) -> bool:
    actor = await active_user(session, login_id)
    return await session.scalar(select(Agent.id).where(Agent.id == agent_id, _visible_to(actor))) is not None


async def visible_share_requests(session: AsyncSession, login_id: str) -> list[AgentShareRequest]:
    actor = await active_user(session, login_id)
    query = select(AgentShareRequest).order_by(AgentShareRequest.id.desc())
    if not await has_role(session, actor.id, ADMIN):
        query = query.where(or_(
            AgentShareRequest.requester_id == actor.id,
            AgentShareRequest.approver_id == actor.id,
            AgentShareRequest.dept_approved_by == actor.id,
            AgentShareRequest.decided_by == actor.id,
        ))
    return list((await session.scalars(query)).all())


async def can_manage_agent(session: AsyncSession, agent: Agent, actor: User) -> bool:
    if agent.scope == "personal":
        return agent.owner_user_id == actor.id
    if agent.scope == "company":
        return await has_role(session, actor.id, ADMIN)
    if agent.scope == "dept" and await has_role(session, actor.id, DEPT_HEAD):
        dept = await session.get(Dept, actor.dept_id)
        assignment = await session.get(AgentAssignment, (agent.id, actor.dept_id))
        return dept is not None and dept.head_user_id == actor.id and assignment is not None
    return False


async def require_agent_edit(session: AsyncSession, agent_id: int, login_id: str) -> Agent:
    """Call while mutating the agent, its published versions, or its sharing settings."""
    actor = await active_user(session, login_id)
    agent = await _agent(session, agent_id)
    if not await can_manage_agent(session, agent, actor):
        raise ShareDenied("이 에이전트를 관리할 권한이 없습니다.")
    if await _pending(session, agent_id):
        raise ShareError("공유 결재가 끝날 때까지 에이전트를 변경할 수 없습니다.")
    return agent


async def request_share(
    session: AsyncSession, agent_id: int, login_id: str, scope: Scope, comment: str | None = None,
) -> AgentShareRequest:
    requester = await active_user(session, login_id)
    agent = await _agent(session, agent_id)
    if scope not in SHARE_TARGETS.get(agent.scope, ()):
        raise ShareError("현재 공개 범위보다 넓은 공유만 요청할 수 있습니다.")
    await _require_share_requester(session, agent, requester)
    if await _pending(session, agent_id):
        raise ShareError("이미 승인 대기 중인 공유 요청이 있습니다.")
    # 부서 공유는 소속 부서장, 전사 공유는 관리자가 바로 결정한다
    approver = (await department_head(session, requester)).id if scope == "dept" else await platform_admin(session, requester)
    version_no = await _latest_version(session, agent_id)
    if version_no is None:
        raise ShareError("게시된 버전이 필요합니다.")
    await _require_refs_shared(session, agent_id, version_no, scope, requester.dept_id)
    screened = await session.scalar(select(AgentVersion.safeguard).where(
        AgentVersion.agent_id == agent_id, AgentVersion.version_no == version_no))
    if (screened or {}).get("flagged") and load_config()["points"]["publish_check"]["block_share"]:
        raise ShareError("게시한 지시문에 모델에 대한 지시로 의심되는 문장이 있어 공유할 수 없습니다. 고쳐서 다시 게시해 주세요.")
    request = AgentShareRequest(
        agent_id=agent.id, requester_id=requester.id, approver_id=approver,
        requested_scope=scope, version_no=version_no, comment=comment, safeguard=screened,
    )
    session.add(request)
    await session.flush()
    dept_name = await session.scalar(select(Dept.name).where(Dept.id == requester.dept_id)) or "소속 부서"
    scope_label = "부서" if scope == "dept" else "전사"
    _share_notice(session, user_id=approver, kind="share_request", title="에이전트 공유 요청",
                  body=f"{person_label(requester)} 님이 '{agent.name}' 에이전트의 {scope_label} 공유를 요청했습니다. 부서 {dept_name}.",
                  request=request, agent=agent, status="pending")
    return request


async def decide_share(
    session: AsyncSession, request_id: int, login_id: str, approved: bool, comment: str | None = None,
) -> AgentShareRequest:
    actor = await active_user(session, login_id)
    agent_id = await session.scalar(select(AgentShareRequest.agent_id).where(AgentShareRequest.id == request_id))
    if agent_id is None:
        raise ShareNotFound("공유 요청을 찾을 수 없습니다.")
    agent = await _agent(session, agent_id)
    request = await session.get(AgentShareRequest, request_id, populate_existing=True)
    if request is None:
        raise ShareNotFound("공유 요청을 찾을 수 없습니다.")
    if request.status != "pending" or request.requested_scope not in SHARE_TARGETS.get(agent.scope, ()):
        raise ShareError("이 요청을 결정할 수 없습니다.")
    if not await can_decide_share(session, request, actor):
        raise ShareDenied("관리자만 전사 공유를 결정할 수 있습니다." if request.requested_scope == "company"
                          else "소속 부서장만 부서 공유를 결정할 수 있습니다.")
    requester = await session.get(User, request.requester_id)
    if requester is None or not requester.is_active:
        raise ShareError("요청자가 활성 상태여야 합니다.")
    await _require_share_requester(session, agent, requester)
    if request.requested_scope == "dept" and actor.id != (await department_head(session, requester)).id:
        raise ShareDenied("소속 부서장만 부서 공유를 결정할 수 있습니다.")

    now = datetime.now(timezone.utc)
    if approved and (request.version_no is None or request.version_no != await _latest_version(session, agent_id)):
        raise ShareError("제출한 게시 버전이 바뀌었습니다.")
    request.status = "approved" if approved else "rejected"
    request.decided_by = actor.id
    request.decided_at = now
    request.decision_comment = comment
    if approved:  # 요청한 뒤 참조 에이전트의 공유 범위가 줄었을 수 있어 다시 본다
        await _require_refs_shared(session, agent_id, request.version_no, request.requested_scope, requester.dept_id)
        agent.scope = request.requested_scope
        if request.requested_scope == "dept":
            session.add(AgentAssignment(agent_id=agent.id, dept_id=requester.dept_id, assigned_by=actor.id))
    await session.flush()
    outcome = "승인" if approved else "반려"
    scope_label = "부서" if request.requested_scope == "dept" else "전사"
    note = f"\n의견: {comment.strip()}" if comment and comment.strip() else ""
    _share_notice(session, user_id=request.requester_id, kind="share_result", title=f"에이전트 공유 요청 {outcome}",
                  body=f"{person_label(actor)} 님이 '{agent.name}' 에이전트의 {scope_label} 공유 요청을 {outcome}했습니다.{note}",
                  request=request, agent=agent, status=request.status)
    return request


async def stop_agent_sharing(session: AsyncSession, agent: Agent, actor: User) -> None:
    """공유를 끝내고 만든 사람만 쓰는 에이전트로 되돌린다. 게시 버전과 승인 기록은 남는다."""
    scope_label = "부서" if agent.scope == "dept" else "전사"
    agent.scope = "personal"
    await session.execute(delete(AgentAssignment).where(AgentAssignment.agent_id == agent.id))
    if agent.owner_user_id != actor.id:
        session.add(Notification(
            user_id=agent.owner_user_id, kind="share_result", title="에이전트 공유 종료",
            body=f"{person_label(actor)} 님이 '{agent.name}' 에이전트의 {scope_label} 공유를 그만뒀습니다. 이제 나만 쓸 수 있습니다.",
            payload={"agent_id": agent.id, "status": "stopped"}))


def _platform_preset(item: Mapping) -> bool:
    """게시 때 풀어 둔 플랫폼 서브에이전트를 그대로 둔 것이면 True (이름이 같고 설명·지시문이 config 와 같다).
    사용자가 설명·지시문을 고쳤으면 직접 쓴 글이라 False."""
    preset = load_subagents().get(item.get("name") or "")
    return preset is not None and all((item.get(key) or "") == getattr(preset.spec, key)
                                      for key in ("description", "system_prompt"))


async def screen_spec(judge: Judge | None, spec: Mapping) -> dict | None:
    """게시할 설정 중 사람이 쓴 글(지시문, 직접 만든 서브에이전트의 지시문·설명, 참조 설명)을 판정한다.
    판정기가 꺼져 있으면 None. 플랫폼 서브에이전트는 검증된 것이라 보지 않는다: 문자열 id 든,
    게시 때 설정으로 풀어 둔 것이든 (고치지 않았으면) 같다."""
    if judge is None:
        return None
    parts = [("지시문", spec.get("system_prompt") or "")]
    for item in spec.get("subagents") or []:
        if isinstance(item, Mapping) and not _platform_preset(item):
            name = item.get("name") or f"agent_{item.get('agent_id')}"
            parts += [(f"서브에이전트 {name} 설명", item.get("description") or ""),
                      (f"서브에이전트 {name} 지시문", item.get("system_prompt") or "")]
    verdicts = await asyncio.gather(*(judge.judge([text]) for _, text in parts))
    return {"checked": sum(v.checked for v in verdicts), "unchecked": sum(v.unchecked for v in verdicts),
            "flagged": [f for (where, _), v in zip(parts, verdicts) for f in v.summary(where=where)["flagged"]]}
