"""ASK 판정 승인 처리 (COM-07, SYS-16).

하네스가 request_approval() 을 await 하면 Future 를 만들어 두고 기다린다.
웹 쪽은 pending() 으로 대기 중인 요청을 보여주고, 승인할 사람이 누르면 resolve() 를 부른다.
timeout 안에 응답이 없으면 "timeout" 을 돌려준다.

누가 승인하는가 (R4, 결재선):
  route(call) 이 사람을 돌려주면 그 사람(예: 요청자의 상급자)만 승인할 수 있다. 요청자 본인은 누를 수 없다.
  route 가 없거나 None 이면 요청자 본인이 승인한다 (예: 본인 메일 계정으로 보내는 메일).
  다른 사람 승인은 기다리는 시간이 길다 (routed_timeout_seconds). 채팅 실행은 백그라운드라 요청자가 화면을 떠나도 된다.
대기 중인 요청은 메모리에만 있다. 서버가 다시 켜지면 사라진다 (실행도 같이 끝난다).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from contracts.permission import ApprovalOutcome, PermissionResult, Principal, ToolCall

OnRequest = Callable[["PendingApproval"], Awaitable[None]]
Route = Callable[[ToolCall], Principal | None]


@dataclass(frozen=True)
class PendingApproval:
    call: ToolCall
    result: PermissionResult
    approver: Principal | None = None  # None 이면 요청자 본인이 승인한다
    created_at: float = field(default_factory=time.time)

    @property
    def approver_id(self) -> str:
        return self.approver.user_id if self.approver is not None else self.call.principal.user_id

    @property
    def routed(self) -> bool:
        """요청자가 아닌 다른 사람이 승인하는 요청인가."""
        return self.approver is not None


class FutureApprovalHandler:
    def __init__(self, timeout_seconds: float, on_request: OnRequest | None = None, *,
                 route: Route | None = None, routed_timeout_seconds: float | None = None) -> None:
        self._timeout = timeout_seconds
        self._routed_timeout = routed_timeout_seconds if routed_timeout_seconds is not None else timeout_seconds
        self._on_request = on_request  # 예: 스트리밍으로 승인 카드를 띄우는 콜백
        self._route = route
        self._waiting: dict[str, tuple[PendingApproval, asyncio.Future[bool]]] = {}
        self._decided: dict[str, str] = {}  # call_id → 승인·반려를 누른 사람 (하네스가 감사 기록에 옮긴다)

    def pending(self, session_id: str | None = None) -> list[PendingApproval]:
        items = [p for p, _ in self._waiting.values()]
        return [p for p in items if session_id is None or p.call.session_id == session_id]

    def get(self, call_id: str) -> PendingApproval | None:
        entry = self._waiting.get(call_id)
        return entry[0] if entry else None

    def resolve(self, call_id: str, approved: bool, *, user_id: str | None = None) -> bool:
        """승인/거절을 전달한다. 대기 중인 요청이 없거나 누를 수 없는 사람이면 False.

        user_id 를 주면 정해진 승인자만 응답할 수 있다 (다른 사람 승인이면 그 사람, 아니면 요청자 본인).
        """
        entry = self._waiting.get(call_id)
        if entry is None:
            return False
        pending, fut = entry
        if user_id is not None and pending.approver_id != user_id:
            return False
        if not fut.done():
            self._decided[call_id] = user_id or pending.approver_id
            fut.set_result(bool(approved))
        return True

    def pop_decider(self, call_id: str) -> str | None:
        """그 호출을 승인·반려한 사람 (시간 초과면 None)."""
        return self._decided.pop(call_id, None)

    def approver_for(self, call: ToolCall) -> Principal | None:
        """이 호출을 승인할 다른 사람. None 이면 요청자 본인."""
        if self._route is None:
            return None
        person = self._route(call)
        if person is None or person.user_id == call.principal.user_id:
            return None  # 상급자가 없는 사람(관리자)은 본인이 승인한다
        return person

    async def request_approval(self, call: ToolCall, result: PermissionResult) -> ApprovalOutcome:
        if call.call_id in self._waiting:
            raise ValueError(f"call_id '{call.call_id}' 승인 요청이 이미 대기 중")
        fut: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        pending = PendingApproval(call, result, self.approver_for(call))
        self._waiting[call.call_id] = (pending, fut)
        try:
            if self._on_request is not None:
                await self._on_request(pending)
            approved = await asyncio.wait_for(fut, timeout=self._routed_timeout if pending.routed else self._timeout)
        except TimeoutError:
            self._decided.pop(call.call_id, None)
            return "timeout"
        finally:
            self._waiting.pop(call.call_id, None)
        return "approved" if approved else "rejected"
