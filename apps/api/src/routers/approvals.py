"""COM-07: ASK 판정 승인/거절.

채팅 요청은 승인 응답이 올 때까지 기다린다. 화면은 그동안 GET /api/approvals 로
대기 중인 요청을 가져와 보여주고, 사용자가 누르면 POST 로 응답한다.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from contracts.permission import Principal
from routers.deps import current_user, get_services
from services.container import AppServices

router = APIRouter(prefix="/api/approvals", tags=["approvals"])


class ApprovalOut(BaseModel):
    call_id: str
    session_id: str
    tool_name: str
    display_name: str
    arguments: dict[str, Any]
    reason: str
    # 결재선 (permission/approval.py): 다른 사람이 승인하는 요청이면 routed, 누를 수 있는 사람만 can_answer
    requester_id: str
    requester_name: str
    approver_id: str
    approver_name: str
    routed: bool
    can_answer: bool
    # 판정에 쓴 속성 (ToolCall.context): 이번 대화에서 읽은 문서 최고 등급, 근거 문서, 에이전트 역할
    label: int = 1
    sources: list[str] = []
    agent_role: str | None = None
    created_at: float = 0


class ApprovalAnswer(BaseModel):
    approved: bool


def _name(svc: AppServices, user_id: str) -> str:
    person = svc.users.get(user_id)
    return str(person.attributes.get("name") or user_id) if person is not None else user_id


@router.get("", response_model=list[ApprovalOut])
async def list_pending(
    as_: Literal["requester", "approver"] = Query("requester", alias="as"),
    user: Principal = Depends(current_user),
    svc: AppServices = Depends(get_services),
) -> list[ApprovalOut]:
    """as=requester (기본, 채팅 화면): 내가 요청한 것. 상급자 승인 건은 버튼 없이 대기만 보인다.
    as=approver (알림함): 다른 사람이 요청했고 내가 승인할 것."""
    labels = {s.name: s.label for s in await svc.tools.specs()}
    out = []
    for p in svc.approvals.pending():
        requester = p.call.principal.user_id
        if as_ == "requester" and requester != user.user_id:
            continue
        if as_ == "approver" and not (p.routed and p.approver_id == user.user_id):
            continue
        context = p.call.context or {}
        envelope = context.get("envelope") or {}
        agent = context.get("agent") or {}
        out.append(ApprovalOut(
            call_id=p.call.call_id,
            session_id=p.call.session_id,
            tool_name=p.call.tool_name,
            display_name=labels.get(p.call.tool_name, p.call.tool_name),
            arguments=p.call.arguments,
            reason=p.result.reason,
            requester_id=requester,
            requester_name=_name(svc, requester),
            approver_id=p.approver_id,
            approver_name=_name(svc, p.approver_id),
            routed=p.routed,
            can_answer=p.approver_id == user.user_id,
            label=int(envelope.get("label") or 1),
            sources=[str(x) for x in envelope.get("sources") or []],
            agent_role=agent.get("role"),
            created_at=p.created_at,
        ))
    return sorted(out, key=lambda a: a.created_at)


@router.post("/{call_id}", status_code=204)
async def answer(
    call_id: str,
    body: ApprovalAnswer,
    user: Principal = Depends(current_user),
    svc: AppServices = Depends(get_services),
) -> None:
    pending = svc.approvals.get(call_id) if hasattr(svc.approvals, "get") else None
    if (pending is not None and getattr(pending, "approver_id", user.user_id) != user.user_id
            and pending.call.principal.user_id == user.user_id):  # 요청자 본인에게만 이유를 알린다 (남에게는 없는 요청)
        raise HTTPException(403, f"{_name(svc, pending.approver_id)}님이 승인할 요청입니다")
    if not svc.approvals.resolve(call_id, body.approved, user_id=user.user_id):
        raise HTTPException(404, "대기 중인 승인 요청이 없습니다")
