"""공용 실행기: 채팅(딥에이전트)과 워크플로가 같은 흐름으로 돈다.

  start()  그래프 실행 → interrupt 로 멈추면 승인 대기함(approval_request)에 한 건씩 쌓고 waiting 을 돌려준다
  decide() (승인 대기함) 사람이 승인·거절한다. 그 실행의 대기 건이 모두 결정되면 이어 갈 값을 돌려준다
  resume() 결정을 모아 Command(resume={interrupt_id: 값}) 으로 이어 간다

- thread_id 는 chat_session.id 또는 workflow_run.id 다. 대화·멈춘 자리는 체크포인터에 있다.
- 이어 갈 때의 RunContext 는 처음 실행한 사람 것이어야 한다 (툴은 요청자 권한으로 돈다). 승인한 사람은 감사 로그에 남는다.
- 같은 실행에서 승인 여러 건이 동시에 결정돼도 resumed_at 으로 한 번만 이어 간다.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, NamedTuple, Protocol

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, Interrupt
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.model_usage import Kind, Measured, UsageStore, measure
from core.middleware.call_limit import hit_call_limit
from core.run_context import RunContext
from core.usage import Failure
from db.models import AuditLog
from permission.contracts import ApprovalOutcome
from permission.store import as_uuid, audit_text

logger = logging.getLogger(__name__)

# 실행 중 조각을 받는 함수 (namespace, mode, data). mode 는 "tasks"(노드 시작·끝) 또는 "updates"(노드 결과).
# 서브그래프(서브에이전트) 안이면 namespace 가 비어 있지 않다.
OnUpdate = Callable[[tuple[str, ...], str, Any], None]

APPROVAL_OUTCOMES: frozenset[str] = frozenset(ApprovalOutcome.__args__)  # type: ignore[attr-defined]


# ── 승인 대기함 ─────────────────────────────────────────

@dataclass(frozen=True)
class ApprovalTicket:
    """interrupt 하나 → 승인 대기 한 건."""

    kind: Literal["tool", "workflow_step", "wait"]
    thread_id: str
    interrupt_id: str
    requester: str  # 로그인 ID
    title: str
    payload: Mapping[str, Any]
    approver: str | None = None  # 비우면 요청자 본인
    call_id: str | None = None
    tool_name: str | None = None
    reason: str | None = None
    due_at: datetime | None = None  # 이때까지 결정이 없으면 timeout (대기 칸은 이때 이어 간다)


@dataclass(frozen=True)
class Decided:
    thread_id: str
    resume: Mapping[str, Mapping[str, Any]] | None  # 모두 결정됐으면 {interrupt_id: {"outcome": …}}, 아직이면 None


class ApprovalError(Exception):
    """없거나, 이미 결정됐거나, 결정할 권한이 없는 승인."""


class ApprovalEditError(ApprovalError):
    """승인하면서 고친 값을 쓸 수 없음 (고칠 수 없는 칸, 빈 값, 너무 긴 글)."""


def _checked_edits(payload: Mapping[str, Any], edits: Mapping[str, str] | None, outcome: str) -> dict[str, str]:
    """고친 값 중 실제로 달라진 것. 결정할 사람(요청자 본인 또는 지정 승인자)이 승인할 때만 고칠 수 있다."""
    before = payload.get("arguments") or {}
    changed = {name: value for name, value in (edits or {}).items() if value != before.get(name)}
    if not changed:
        return {}
    editable = payload.get("editable") or {}
    if outcome != "approved" or not set(changed) <= set(editable):
        raise ApprovalEditError("이 요청에서는 고칠 수 없는 내용입니다.")
    for name, value in changed.items():
        limit = editable[name].get("max_length")
        if not value.strip():
            raise ApprovalEditError("고친 내용이 비어 있습니다.")
        if limit and len(value) > limit:
            raise ApprovalEditError(f"고친 내용이 너무 깁니다. {limit}자까지 쓸 수 있습니다.")
    return changed


class ApprovalStore(Protocol):
    async def open(self, ticket: ApprovalTicket) -> int: ...
    async def decide(self, approval_id: int, decider: str, outcome: ApprovalOutcome,
                     edits: Mapping[str, str] | None = None, comment: str | None = None) -> Decided: ...
    async def expire_due(self) -> list[Decided]: ...


def _title(value: Mapping[str, Any]) -> str:
    """툴 승인 제목. 서브에이전트가 요청했으면 누가 요청했는지 붙인다 (actor: core/middleware/permission.py)."""
    title = f"{value.get('display_name') or value.get('tool')} 실행 승인"
    actor = value.get("actor") or {}
    return f"{title} ({actor['name']})" if actor.get("kind") not in (None, "main") and actor.get("name") else title


def ticket_from_interrupt(item: Interrupt, thread_id: str, ctx: RunContext) -> ApprovalTicket:
    """interrupt 값 → 승인 대기 한 건. 값의 모양은 core/middleware/permission.py 의 _approval_request 를 따른다."""
    value = item.value if isinstance(item.value, Mapping) else {}
    kind = value.get("type")
    if kind == "approval":  # 툴 승인 (권한 미들웨어)
        return ApprovalTicket(
            kind="tool", thread_id=thread_id, interrupt_id=item.id, requester=ctx.principal.user_id,
            title=_title(value), payload=dict(value),
            call_id=value.get("call_id"), tool_name=value.get("tool"), reason=value.get("reason"),
            approver=value.get("approver"),
        )
    if kind == "workflow_approval":  # 워크플로 승인 칸
        hours = value.get("timeout_hours")
        return ApprovalTicket(
            kind="workflow_step", thread_id=thread_id, interrupt_id=item.id, requester=ctx.principal.user_id,
            title=str(value.get("title") or "워크플로 승인"), payload=dict(value),
            approver=value.get("approver"), reason=value.get("reason"),
            due_at=datetime.now(timezone.utc) + timedelta(hours=float(hours)) if hours else None,
        )
    if kind == "workflow_wait":  # 워크플로 대기 칸: 사람이 아니라 시각이 이어 간다
        return ApprovalTicket(
            kind="wait", thread_id=thread_id, interrupt_id=item.id, requester=ctx.principal.user_id,
            title=str(value.get("title") or "대기"), payload=dict(value),
            due_at=datetime.fromisoformat(value["due_at"]),
        )
    raise ValueError(f"승인 대기함에 넣을 수 없는 interrupt 입니다: {kind!r}")


SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


def _default_sessions() -> AbstractAsyncContextManager[AsyncSession]:
    from db.engine import session_scope

    return session_scope()


class DbApprovalStore:
    def __init__(self, sessions: SessionFactory = _default_sessions) -> None:
        self.sessions = sessions

    async def open(self, ticket: ApprovalTicket) -> int:
        async with self.sessions() as s:
            row_id = await s.scalar(text("""
                INSERT INTO approval_request (kind, thread_id, interrupt_id, requester_user_id, approver_user_id,
                                              call_id, tool_name, title, payload, reason, due_at)
                SELECT :kind, :thread, :iid, r.id, a.id, :call, :tool, :title, CAST(:payload AS JSONB), :reason, :due
                FROM users r LEFT JOIN users a ON a.login_id = :approver
                WHERE r.login_id = :requester
                ON CONFLICT (thread_id, interrupt_id) DO UPDATE SET thread_id = EXCLUDED.thread_id
                RETURNING id"""), {
                "kind": ticket.kind, "thread": ticket.thread_id, "iid": ticket.interrupt_id,
                "requester": ticket.requester, "approver": ticket.approver, "call": ticket.call_id,
                "tool": ticket.tool_name, "title": ticket.title, "reason": ticket.reason, "due": ticket.due_at,
                "payload": json.dumps(dict(ticket.payload), ensure_ascii=False, default=str)})
            if row_id is None:
                raise ApprovalError(f"승인을 요청한 사용자를 찾을 수 없습니다: {ticket.requester}")
            if ticket.approver and await s.scalar(
                    text("SELECT approver_user_id IS NULL FROM approval_request WHERE id = :i"), {"i": row_id}):
                raise ApprovalError(f"승인자를 찾을 수 없습니다: {ticket.approver}")
            await s.commit()
            return row_id

    async def decide(self, approval_id: int, decider: str, outcome: ApprovalOutcome,
                     edits: Mapping[str, str] | None = None, comment: str | None = None) -> Decided:
        """edits: 승인하면서 고친 글 인자. 처음 값은 payload.arguments 에 그대로 두고 payload.edits 에 따로 남긴다.
        comment: 결정한 사유 (payload.decision_comment). 요청한 사람도 본다.
        승인 요청은 대화·워크플로를 지우면 같이 지워지므로, 누가 어떻게 결정했는지는 감사 로그에도 같이 남긴다."""
        if outcome not in APPROVAL_OUTCOMES:
            raise ApprovalError(f"알 수 없는 결정입니다: {outcome}")
        async with self.sessions() as s:
            row = (await s.execute(text("""
                SELECT a.thread_id, a.status, a.kind, a.payload, a.title, a.call_id, a.tool_name,
                       rq.id AS requester_id, rq.name AS requester_name,
                       coalesce(ap.id, rq.id) AS decider_id, coalesce(ap.login_id, rq.login_id) AS allowed
                FROM approval_request a JOIN users rq ON rq.id = a.requester_user_id
                LEFT JOIN users ap ON ap.id = a.approver_user_id
                WHERE a.id = :i""").columns(payload=JSONB), {"i": approval_id})).one_or_none()
            if row is None or row.kind == "wait":
                raise ApprovalError("승인 요청을 찾을 수 없습니다")
            if row.allowed != decider:
                raise ApprovalError("이 승인을 결정할 권한이 없습니다")
            changed = _checked_edits(row.payload, edits, outcome)
            comment = (comment or "").strip() or None
            # 같은 실행의 대기 건을 잠가서 동시에 결정해도 한 번만 이어 가게 한다
            await s.execute(text("SELECT id FROM approval_request WHERE thread_id = :t FOR UPDATE"), {"t": row.thread_id})
            updated = await s.execute(text("""
                UPDATE approval_request SET status = :o, decided_at = now(), decided_by = :d,
                       payload = payload || CAST(:added AS JSONB)
                WHERE id = :i AND status = 'pending'"""), {
                "o": outcome, "d": row.decider_id, "i": approval_id,
                "added": json.dumps({**({"edits": changed} if changed else {}),
                                     **({"decision_comment": comment} if comment else {})}, ensure_ascii=False)})
            if updated.rowcount == 0:
                raise ApprovalError("이미 결정된 승인입니다")
            s.add(AuditLog(  # decision(정책 판정)은 비운다. 대시보드가 이 칸으로 허용·승인·거부를 센다
                event_type="approval_decided", user_id=row.decider_id, run_id=as_uuid(row.thread_id), call_id=row.call_id,
                tool_name=row.tool_name, approval=outcome, reason=audit_text(comment),
                target_type="approval_request", target_id=approval_id,
                context={"name": row.title, "requester": {"id": row.requester_id, "name": row.requester_name},
                         **({"approval_edits": sorted(changed)} if changed else {})}))
            decided = await self._collect(s, row.thread_id)
            await s.commit()
            return decided

    async def expire_due(self) -> list[Decided]:
        """기한(due_at)이 지난 대기 건을 timeout 으로 닫고, 대기 건이 다 닫힌 실행마다 이어 갈 값을 돌려준다."""
        async with self.sessions() as s:
            threads = (await s.scalars(text("""
                SELECT DISTINCT thread_id FROM approval_request
                WHERE status = 'pending' AND due_at IS NOT NULL AND due_at <= clock_timestamp()"""))).all()
            out = []
            for thread in threads:
                await s.execute(text("SELECT id FROM approval_request WHERE thread_id = :t FOR UPDATE"), {"t": thread})
                await s.execute(text("""
                    UPDATE approval_request SET status = 'timeout', decided_at = now()
                    WHERE thread_id = :t AND status = 'pending' AND due_at <= clock_timestamp()"""), {"t": thread})
                if (decided := await self._collect(s, thread)).resume:
                    out.append(decided)
            await s.commit()
            return out

    @staticmethod
    async def _collect(s: AsyncSession, thread: str) -> Decided:
        """그 실행에 남은 대기 건이 없으면 아직 이어 가지 않은 결정을 모두 모아 표시한다 (한 번만 이어 가게)."""
        waiting = await s.scalar(text(
            "SELECT count(*) FROM approval_request WHERE thread_id = :t AND status = 'pending'"), {"t": thread})
        if waiting:
            return Decided(thread_id=thread, resume=None)
        rows = await s.execute(text("""
            UPDATE approval_request SET resumed_at = now()
            WHERE thread_id = :t AND resumed_at IS NULL AND status <> 'pending'
            RETURNING interrupt_id, status, payload -> 'edits' AS edits""").columns(edits=JSONB), {"t": thread})
        return Decided(thread_id=thread, resume={
            iid: {"outcome": status, **({"edits": edits} if edits else {})} for iid, status, edits in rows} or None)


# ── 실행 ────────────────────────────────────────────────

class Ending(NamedTuple):
    """실행이 어떻게 끝났는지. reason·node_id 는 멈추거나 실패한 이유와 그 칸."""

    status: Literal["completed", "waiting", "failed", "cancelled"]
    reason: str | None = None
    node_id: str | None = None


@dataclass(frozen=True)
class RunOutcome:
    status: Literal["completed", "waiting"]
    reply: str | None = None  # 마지막 AI 답
    structured: Any = None  # response_format 을 쓴 에이전트의 구조화 결과
    approvals: Sequence[int] = field(default_factory=tuple)  # 이번에 새로 쌓인 승인 대기 id
    state: Mapping[str, Any] = field(default_factory=dict, repr=False)

    def ending(self) -> Ending:
        """그래프가 끝까지 돌았어도, 반려로 멈췄으면 cancelled, 보내지 못한 알림·메일이 있으면 failed 다."""
        if stopped := self.state.get("stopped"):
            return Ending("cancelled" if self.status == "completed" else self.status, stopped.get("reason"), stopped.get("node_id"))
        missed = {node_id: reason for node_id, reason in (self.state.get("undelivered") or {}).items() if reason}
        if missed and self.status == "completed":
            return Ending("failed", " / ".join(dict.fromkeys(missed.values())), next(iter(missed)))
        return Ending(self.status)


def run_usage(state: Mapping[str, Any]) -> dict[str, Any]:
    """이번 요청(마지막 사람 말 뒤, 승인 뒤 이어 간 부분 포함)에서 서브에이전트에 맡긴 것 → 실행 감사 기록의 context.
    맡길 때마다 하나씩 (같은 서브에이전트에 두 번 맡기면 두 번). 대시보드의 서브에이전트 활용이 이것을 센다."""
    messages = list(state.get("messages") or [])
    start = next((i for i in range(len(messages) - 1, -1, -1) if isinstance(messages[i], HumanMessage)), -1)
    subagents = [str((call.get("args") or {}).get("subagent_type") or "")
                 for message in messages[start + 1:] if isinstance(message, AIMessage)
                 for call in message.tool_calls if call.get("name") == "task"]
    return {"subagents": [name for name in subagents if name]}


def _reply(state: Mapping[str, Any]) -> str | None:
    """이번 질문의 답. 아직 답이 없으면(승인 대기) None — 앞 질문의 답을 이번 답처럼 내보내지 않는다."""
    for message in reversed(state.get("messages") or []):
        if isinstance(message, HumanMessage):
            return None
        if isinstance(message, AIMessage) and not message.tool_calls:
            return message.text if hasattr(message, "text") else str(message.content)
    return None


TEST_PREFIX = "test-"  # 빌더 시험 대화의 스레드 id 앞머리 (services/live_runs.new_test_thread)


def _run_kind(thread_id: str, ctx: RunContext) -> Kind:
    if thread_id.startswith(TEST_PREFIX):
        return "test"
    return "chat" if ctx.agent_id is not None else "workflow"


def _measured(outcome: RunOutcome, result: Measured) -> None:
    """예외 없이 끝난 실행의 상태를 사용량 기록에 옮긴다."""
    result.status = outcome.ending().status
    if result.status == "failed":
        result.failure = Failure("undelivered")
    last = (outcome.state.get("messages") or [None])[-1]
    if outcome.status == "completed" and hit_call_limit(last):  # 한도 안내 문장으로 끝난 것은 답을 못 낸 것이다
        result.status, result.failure = "failed", Failure("call_limit")


class Runner:
    def __init__(self, approvals: ApprovalStore, usage: UsageStore | None = None) -> None:
        self.approvals = approvals
        self.usage = usage  # 모델 사용량을 남길 곳. 없으면 남기지 않는다

    def measure(self, kind: Kind, login_id: str, **where: Any) -> AbstractAsyncContextManager[Measured]:
        """그래프 밖에서 모델을 부르는 곳(AI 초안·아이콘)도 같은 곳에 사용량을 남긴다."""
        return measure(self.usage, kind, login_id, **where)

    @staticmethod
    def config(thread_id: str) -> dict:
        return {"configurable": {"thread_id": thread_id}}

    async def start(self, graph: CompiledStateGraph, *, thread_id: str, ctx: RunContext,
                    inputs: Mapping[str, Any], on_update: OnUpdate | None = None) -> RunOutcome:
        """새 메시지(또는 워크플로 입력)로 실행한다. on_update 를 주면 도는 중의 조각을 넘긴다 (진행 단계 표시)."""
        return await self._measured_run(graph, dict(inputs), thread_id, ctx, on_update)

    async def resume(self, graph: CompiledStateGraph, *, thread_id: str, ctx: RunContext,
                     decisions: Mapping[str, Mapping[str, Any]], on_update: OnUpdate | None = None) -> RunOutcome:
        """decide() 가 돌려준 결정으로 멈춘 자리에서 이어 간다."""
        return await self._measured_run(graph, Command(resume=dict(decisions)), thread_id, ctx, on_update)

    async def _measured_run(self, graph: CompiledStateGraph, payload: Any, thread_id: str, ctx: RunContext,
                            on_update: OnUpdate | None) -> RunOutcome:
        async with self.measure(_run_kind(thread_id, ctx), ctx.principal.user_id, thread_id=thread_id,
                                agent_id=ctx.agent_id) as result:
            await self._run(graph, payload, thread_id, ctx, on_update)
            outcome = await self._settle(graph, thread_id, ctx)
            _measured(outcome, result)
        return outcome

    async def _run(self, graph: CompiledStateGraph, payload: Any, thread_id: str, ctx: RunContext,
                   on_update: OnUpdate | None) -> None:
        """그래프를 끝까지(또는 interrupt 까지) 돌린다. 같은 그래프·체크포인터라 승인으로 멈추고 이어 가는 흐름은 같다.

        on_update 가 있으면 stream(tasks·updates, 서브그래프 포함)으로 돌리며 조각을 넘긴다. 넘기다 실패해도 실행은 계속한다.
        """
        config = self.config(thread_id)
        if on_update is None:
            await graph.ainvoke(payload, config=config, context=ctx)
            return
        async for namespace, mode, data in graph.astream(payload, config=config, context=ctx,
                                                         stream_mode=["tasks", "updates"], subgraphs=True):
            try:
                on_update(tuple(namespace), mode, data)
            except Exception:
                logger.exception("진행 단계를 보내지 못했습니다: %s", thread_id)

    async def _settle(self, graph: CompiledStateGraph, thread_id: str, ctx: RunContext) -> RunOutcome:
        snapshot = await graph.aget_state(self.config(thread_id))
        state = snapshot.values or {}
        if snapshot.interrupts:
            ids = [await self.approvals.open(ticket_from_interrupt(i, thread_id, ctx)) for i in snapshot.interrupts]
            return RunOutcome("waiting", reply=_reply(state), approvals=tuple(ids), state=state)
        return RunOutcome("completed", reply=_reply(state), structured=state.get("structured_response"), state=state)

