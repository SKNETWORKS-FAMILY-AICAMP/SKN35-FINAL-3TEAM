"""승인 대기함과 실행 진행 스트림. 채팅·워크플로가 같이 쓴다."""

import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select

from app.routers.auth import CurrentUser, Database
from app.services.live_runs import LiveRuns, approvals_out, as_uuid
from app.services.runs import ApprovalError
from app.services.page_permissions import require_page
from db.models import ApprovalRequest, ChatSession, User, WorkflowRun

router = APIRouter(prefix="/api", tags=["runs"])


def live_runs(request: Request) -> LiveRuns:
    live = getattr(request.app.state, "live_runs", None)
    if live is None:
        raise HTTPException(503, "에이전트 실행 환경이 준비되지 않았습니다.")
    return live


Live = Annotated[LiveRuns, Depends(live_runs)]


class DecisionIn(BaseModel):
    outcome: Literal["approved", "rejected"]
    comment: str | None = Field(default=None, max_length=2000)  # 지금은 저장할 칸이 없어 받기만 한다


def _decides(user: User):
    """내가 결정할 건: 승인자가 나, 또는 승인자가 비었고 요청자가 나."""
    return or_(ApprovalRequest.approver_user_id == user.id,
               and_(ApprovalRequest.approver_user_id.is_(None), ApprovalRequest.requester_user_id == user.id))


def _sees(user: User):
    # 대기 칸(kind wait)은 사람이 결정하지 않으므로 승인함에 보이지 않는다
    return and_(ApprovalRequest.kind != "wait", or_(_decides(user), ApprovalRequest.requester_user_id == user.id))


@router.get("/approvals", dependencies=[require_page("approvals")])
async def list_approvals(user: CurrentUser, session: Database,
                         box: Literal["to_decide", "requested"] = "to_decide",
                         status: Literal["pending", "done"] = "pending"):
    mine = and_(ApprovalRequest.kind != "wait",
                _decides(user) if box == "to_decide" else ApprovalRequest.requester_user_id == user.id)
    state = ApprovalRequest.status == "pending" if status == "pending" else ApprovalRequest.status != "pending"
    rows = (await session.scalars(select(ApprovalRequest).where(mine, state)
                                  .order_by(ApprovalRequest.created_at.desc()).limit(200))).all()
    return await approvals_out(session, rows)


async def _visible(session: Database, user: User, approval_id: int) -> ApprovalRequest:
    approval = await session.scalar(select(ApprovalRequest).where(ApprovalRequest.id == approval_id, _sees(user))
                                    .execution_options(populate_existing=True))
    if approval is None:
        raise HTTPException(404, "승인 요청을 찾을 수 없습니다.")
    return approval


@router.get("/approvals/{approval_id}", dependencies=[require_page("approvals")])
async def get_approval(approval_id: int, user: CurrentUser, session: Database):
    (out,) = await approvals_out(session, [await _visible(session, user, approval_id)])
    return out


@router.post("/approvals/{approval_id}/decision", dependencies=[require_page("approvals")])
async def decide(approval_id: int, body: DecisionIn, user: CurrentUser, session: Database, live: Live):
    await _visible(session, user, approval_id)
    try:
        decided = await live.execution.runner.approvals.decide(approval_id, user.login_id, body.outcome)
    except ApprovalError as error:
        message = str(error)
        raise HTTPException(409 if "이미" in message else 403 if "권한" in message else 404, message) from error
    if decided.resume:
        live.resume(decided.thread_id, dict(decided.resume))  # 대기 건이 다 결정됐으면 뒤에서 이어 간다
    (out,) = await approvals_out(session, [await _visible(session, user, approval_id)])
    return {"approval": out, "resumed": decided.resume is not None}


async def _can_watch(session: Database, user: User, thread_id: str, live: LiveRuns) -> bool:
    if live.test_owner(thread_id) == user.id:
        return True
    key = as_uuid(thread_id)
    if key is not None:
        if await session.scalar(select(ChatSession.id).where(ChatSession.id == key, ChatSession.user_id == user.id)):
            return True
        if await session.scalar(select(WorkflowRun.id).where(WorkflowRun.id == key, WorkflowRun.user_id == user.id)):
            return True
    return await session.scalar(select(ApprovalRequest.id).where(
        ApprovalRequest.thread_id == thread_id, _sees(user)).limit(1)) is not None


@router.get("/threads/{thread_id}/events")
async def thread_events(thread_id: str, user: CurrentUser, session: Database, live: Live, after: int | None = None):
    """after: 다시 연결할 때 마지막으로 받은 이벤트 id (SSE id 줄)."""
    if not await _can_watch(session, user, thread_id, live):
        raise HTTPException(404, "실행을 찾을 수 없습니다.")

    async def lines():
        yield ": connected\n\n"  # 기록이 없어도 응답 머리를 바로 보내 연결됐음을 알린다
        async for item in live.events.stream(thread_id, after):
            if item is None:
                yield ": keepalive\n\n"
            else:
                event_id, event = item
                yield f"id: {event_id}\ndata: {json.dumps(jsonable_encoder(event), ensure_ascii=False)}\n\n"

    return StreamingResponse(lines(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
