"""워크플로 공유. 에이전트 공유와 같은 사람이 승인한다: 부서는 소속 부서장, 전사는 관리자.

- 열리는 것은 승인받은 게시 버전 하나다. 만든 사람이 새 버전을 게시해도 다시 승인받기 전까지 받은 사람은 그 버전을 실행한다.
- 받은 사람은 자기 권한으로 실행하고 자기 실행 기록만 본다. 고치려면 복제한다.
- 워크플로가 쓰는 에이전트가 받는 사람들에게 먼저 공유돼 있어야 한다 (받은 사람이 실행하면 그 자리에서 막히므로).
"""

from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agents.workflow.compiler import load_workflow_config
from app.services.agent_sharing import (
    Scope, ShareDenied, ShareError, ShareNotFound, active_user, can_decide_share, covered_by, department_head, has_role,
    person_label, platform_admin,
)
from db.models import Agent, Notification, User, Workflow, WorkflowRelease, WorkflowShareRequest as Share
from permission.contracts import ADMIN

SCOPE_LABEL = {"dept": "부서", "company": "전사"}


def _open_to(user: User):
    return and_(Share.status == "approved",
                or_(Share.requested_scope == "company", and_(Share.requested_scope == "dept", Share.dept_id == user.dept_id)))


async def shared_release(session: AsyncSession, workflow_id: UUID, user: User) -> int | None:
    """이 직원에게 공유된 게시 버전. 공유받지 않았으면 None."""
    return await session.scalar(select(Share.release_no).where(Share.workflow_id == workflow_id, _open_to(user)))


async def shared_with(session: AsyncSession, user: User) -> list[tuple[Workflow, Share, User]]:
    """다른 직원이 공유해 이 직원이 실행할 수 있는 워크플로."""
    rows = await session.execute(select(Workflow, Share, User).join(Share, Share.workflow_id == Workflow.id)
                                 .join(User, User.id == Workflow.owner_user_id)
                                 .where(_open_to(user), Workflow.owner_user_id != user.id)
                                 .order_by(Share.decided_at.desc(), Share.id.desc()))
    return [tuple(row) for row in rows]


async def share_states(session: AsyncSession, workflow_ids: Iterable[UUID]) -> dict[UUID, dict[str, dict]]:
    """워크플로마다 지금 열린 공유(approved)와 승인 대기 중인 요청(pending)."""
    rows = await session.scalars(select(Share).where(Share.workflow_id.in_(list(workflow_ids)),
                                                     Share.status.in_(("approved", "pending"))))
    states: dict[UUID, dict[str, dict]] = {}
    for share in rows:
        states.setdefault(share.workflow_id, {})[share.status] = {"scope": share.requested_scope, "release_no": share.release_no}
    return states


async def used_agents(session: AsyncSession, graph: Mapping[str, Any], dept_id: int) -> list[dict]:
    """그래프가 (하위 워크플로까지) 쓰는 에이전트와, 그 에이전트를 부서·전사 사람들이 쓸 수 있는지."""
    ids: list[int] = []
    graphs = [graph]
    for _ in range(load_workflow_config().max_subworkflow_depth + 1):
        children = []
        for node in (node for item in graphs for node in item.get("nodes") or []):
            data = node.get("data") or {}
            if data.get("agent_id") and node.get("type") in ("agent", "loop"):
                ids.append(int(data["agent_id"]))
            if data.get("workflow_id") and node.get("type") == "subworkflow":
                children.append((data["workflow_id"], data.get("release_no")))
        graphs = [child for workflow_id, release_no in children if (child := await session.scalar(
            select(WorkflowRelease.graph).where(WorkflowRelease.workflow_id == workflow_id,
                                                WorkflowRelease.release_no == release_no)))]
    rows = {agent_id: {"id": agent_id, "name": name, "scope": scope, "dept": bool(dept), "company": bool(company)}
            for agent_id, name, scope, dept, company in await session.execute(
                select(Agent.id, Agent.name, Agent.scope, covered_by("dept", dept_id), covered_by("company", dept_id))
                .where(Agent.id.in_(ids)))}
    return [rows.get(i) or {"id": i, "name": None, "scope": None, "dept": False, "company": False} for i in dict.fromkeys(ids)]


async def _release_graph(session: AsyncSession, workflow_id: UUID, release_no: int) -> dict:
    graph = await session.scalar(select(WorkflowRelease.graph).where(
        WorkflowRelease.workflow_id == workflow_id, WorkflowRelease.release_no == release_no))
    if graph is None:
        raise ShareError("게시된 버전이 필요합니다.")
    return graph


async def _require_agents_shared(session: AsyncSession, share: Share) -> None:
    agents = await used_agents(session, await _release_graph(session, share.workflow_id, share.release_no), share.dept_id)
    if missing := [agent["name"] or "삭제된 에이전트" for agent in agents if not agent[share.requested_scope]]:
        raise ShareError(f"이 워크플로가 쓰는 에이전트({', '.join(missing)})가 아직 이 범위에 공유되지 않았습니다. "
                         "그 에이전트를 먼저 공유해 주세요.")


def _notice(session: AsyncSession, share: Share, *, user_id: int, kind: str, title: str, body: str) -> None:
    session.add(Notification(user_id=user_id, kind=kind, title=title, body=body, payload={
        "key": f"workflow_share:{share.id}:{share.status}:{user_id}", "share_request_id": f"w{share.id}", "status": share.status}))


async def request_workflow_share(session: AsyncSession, workflow: Workflow, requester: User, scope: Scope,
                                 comment: str | None = None) -> Share:
    """최신 게시본의 공유를 요청한다. 이미 공유했으면 더 넓은 범위이거나 새로 게시한 버전일 때만."""
    await session.refresh(workflow, with_for_update=True)
    states = (await share_states(session, [workflow.id])).get(workflow.id, {})
    if "pending" in states:
        raise ShareError("이미 승인 대기 중인 공유 요청이 있습니다.")
    release_no = await session.scalar(select(WorkflowRelease.release_no).where(WorkflowRelease.workflow_id == workflow.id)
                                      .order_by(WorkflowRelease.release_no.desc()).limit(1))
    if release_no is None:
        raise ShareError("게시된 버전이 필요합니다.")
    if live := states.get("approved"):
        if live["scope"] == "company" and scope == "dept":
            raise ShareError("이미 전사에 공유돼 있습니다.")
        if live["scope"] == scope and live["release_no"] == release_no:
            raise ShareError("이 버전은 이미 공유돼 있습니다.")
    approver_id = (await department_head(session, requester)).id if scope == "dept" else await platform_admin(session, requester)
    share = Share(workflow_id=workflow.id, release_no=release_no, requester_id=requester.id, approver_id=approver_id,
                  dept_id=requester.dept_id, requested_scope=scope, status="pending", comment=(comment or "").strip() or None)
    await _require_agents_shared(session, share)
    session.add(share)
    await session.flush()
    _notice(session, share, user_id=approver_id, kind="share_request", title="워크플로 공유 요청",
            body=f"{person_label(requester)} 님이 '{workflow.name}' 워크플로의 {SCOPE_LABEL[scope]} 공유를 요청했습니다.")
    return share


async def decide_workflow_share(session: AsyncSession, request_id: int, login_id: str, approved: bool,
                                comment: str | None = None) -> Share:
    actor = await active_user(session, login_id)
    share = await session.scalar(select(Share).where(Share.id == request_id).with_for_update())
    if share is None:
        raise ShareNotFound("공유 요청을 찾을 수 없습니다.")
    if share.status != "pending":
        raise ShareError("이 요청을 결정할 수 없습니다.")
    if not await can_decide_share(session, share, actor):
        raise ShareDenied("관리자만 전사 공유를 결정할 수 있습니다." if share.requested_scope == "company"
                          else "소속 부서장만 부서 공유를 결정할 수 있습니다.")
    requester = await session.get(User, share.requester_id)
    if approved:
        if not requester.is_active:
            raise ShareError("요청자가 활성 상태여야 합니다.")
        if share.requested_scope == "dept" and (requester.dept_id != share.dept_id
                                                or (await department_head(session, requester)).id != actor.id):
            raise ShareError("요청자의 부서가 바뀌었습니다. 다시 요청해야 합니다.")
        await _require_agents_shared(session, share)  # 요청한 뒤 에이전트의 공유 범위가 줄었을 수 있어 다시 본다
        await session.execute(update(Share).where(Share.workflow_id == share.workflow_id, Share.status == "approved")
                              .values(status="revoked"))
    share.status = "approved" if approved else "rejected"
    share.decided_by, share.decided_at, share.decision_comment = actor.id, datetime.now(timezone.utc), comment
    await session.flush()
    name = await session.scalar(select(Workflow.name).where(Workflow.id == share.workflow_id))
    outcome = "승인" if approved else "반려"
    note = f"\n의견: {comment.strip()}" if comment and comment.strip() else ""
    _notice(session, share, user_id=share.requester_id, kind="share_result", title=f"워크플로 공유 요청 {outcome}",
            body=f"{person_label(actor)} 님이 '{name}' 워크플로의 {SCOPE_LABEL[share.requested_scope]} 공유 요청을 {outcome}했습니다.{note}")
    return share


async def stop_sharing(session: AsyncSession, workflow_id: UUID) -> None:
    """만든 사람이 공유를 그만둔다 (승인 대기 중인 요청도 거둔다). 이미 도는 실행은 끝까지 간다."""
    await session.execute(update(Share).where(Share.workflow_id == workflow_id, Share.status.in_(("approved", "pending")))
                          .values(status="revoked"))


async def visible_workflow_shares(session: AsyncSession, login_id: str) -> list[Share]:
    """공유 화면에 보일 요청: 관리자는 모두, 나머지는 내가 요청했거나 결정하는 것."""
    actor = await active_user(session, login_id)
    query = select(Share).order_by(Share.id.desc())
    if not await has_role(session, actor.id, ADMIN):
        query = query.where(or_(Share.requester_id == actor.id, Share.approver_id == actor.id, Share.decided_by == actor.id))
    return list(await session.scalars(query))
