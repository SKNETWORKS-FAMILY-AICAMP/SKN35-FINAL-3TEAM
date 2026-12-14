"""실행을 요청 밖(뒤)에서 돌리고 진행을 스레드 이벤트로 흘린다. 화면은 GET /api/threads/:id/events (SSE) 로 받는다.

- 스레드 = chat_session.id 또는 workflow_run.id. 이벤트 모양은 프론트 src/api/types.ts 의 StreamEvent.
- 새 실행을 시작하면 그 스레드의 이벤트 기록을 비우고, 승인 뒤 이어 가면 이어 붙인다. 도는 중에 늦게 연결한 화면은 기록을 처음부터 받고,
  끊겼다 다시 붙은 화면은 마지막으로 받은 id 뒤의 것만 받는다 (SSE id 줄, ?after=).
- 기록과 구독은 이 서버 프로세스 메모리에 있다. 워커를 여럿 띄우면 Redis 같은 공용 큐로 바꿔야 한다.
- 지금 실행기(Runner)는 끝난 뒤 결과만 주므로 답은 한 번에(message_delta 하나), 워크플로 노드는 끝난 것만 알린다.
"""

from __future__ import annotations

import asyncio
import contextvars
import itertools
import logging
import time
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph.state import CompiledStateGraph
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.agent_execution import AgentExecution
from app.services.agent_sharing import ShareNotFound
from app.services.auth import principal_for
from app.services.runs import Runner, RunOutcome, SessionFactory
from app.services.workflow_execution import PreparedRun, finish_workflow_run, reopen_workflow_run
from core.run_context import RunContext
from db.engine import session_scope
from db.models import Agent, AgentVersion, ApprovalRequest, ChatSession, Dept, User, Workflow, WorkflowRun

logger = logging.getLogger(__name__)

MAX_EVENTS = 500  # 스레드마다 남겨 둘 이벤트 수 (늦게 연결한 화면에 다시 보낼 것)
KEEPALIVE_SECONDS = 15  # 이 시간 동안 이벤트가 없으면 빈 줄을 보내 연결을 살려 둔다

Event = dict[str, Any]


class ThreadEvents:
    """스레드마다 이벤트 기록과 구독. 이벤트마다 id 를 붙여, 끊겼다 다시 붙은 화면은 놓친 것만 받는다."""

    def __init__(self) -> None:
        self._log: dict[str, list[tuple[int, Event]]] = {}
        self._subs: dict[str, set[asyncio.Queue[tuple[int, Event]]]] = defaultdict(set)
        # 서버를 다시 켜도 앞서 준 id 보다 커지게 시각(마이크로초)에서 시작한다
        self._ids = itertools.count(time.time_ns() // 1000)

    def publish(self, thread_id: str, event: Event, *, reset: bool = False) -> None:
        log = self._log.setdefault(thread_id, [])
        if reset:
            log.clear()
        item = (next(self._ids), event)
        log.append(item)
        del log[:-MAX_EVENTS]
        for queue in self._subs[thread_id]:
            queue.put_nowait(item)

    async def stream(self, thread_id: str, after: int | None = None) -> AsyncIterator[tuple[int, Event] | None]:
        """기록 → 새 이벤트 순으로 준다. None 은 연결 유지용 (보낼 이벤트 없음).

        after 가 없으면(처음 연결) 아직 도는 실행의 기록만 다시 준다: 끝난 실행은 대화 내용 API 가 이미 갖고 있다.
        after 가 있으면(다시 연결) 그 id 뒤의 기록을 모두 준다.
        """
        queue: asyncio.Queue[tuple[int, Event]] = asyncio.Queue()
        log = self._log.get(thread_id, [])
        if after is None:
            backlog = list(log) if log and log[-1][1]["type"] != "run_finished" else []
        else:
            backlog = [item for item in log if item[0] > after]
        self._subs[thread_id].add(queue)  # 기록 복사와 구독 사이에 await 가 없어 빠지거나 겹치는 이벤트가 없다
        try:
            for item in backlog:
                yield item
            while True:
                try:
                    yield await asyncio.wait_for(queue.get(), KEEPALIVE_SECONDS)
                except TimeoutError:
                    yield None
        finally:
            self._subs[thread_id].discard(queue)
            if not self._subs[thread_id]:
                del self._subs[thread_id]


# ── 화면에 보낼 모양 ──

def as_uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


async def approvals_out(session: AsyncSession, approvals: Sequence[ApprovalRequest]) -> list[dict]:
    """approval_request → 프론트 Approval (요청자·승인자 이름, 어디서 멈췄는지)."""
    user_ids = {uid for a in approvals for uid in (a.requester_user_id, a.approver_user_id, a.decided_by) if uid}
    rows = await session.execute(select(User.id, User.name, Dept.name).outerjoin(Dept, Dept.id == User.dept_id)
                                 .where(User.id.in_(user_ids)))
    users = {uid: {"id": uid, "name": name, "dept_name": dept} for uid, name, dept in rows}
    threads = {t for t in (as_uuid(a.thread_id) for a in approvals) if t}
    chats = {str(sid): title or agent or "대화" for sid, title, agent in await session.execute(
        select(ChatSession.id, ChatSession.title, Agent.name).outerjoin(Agent, Agent.id == ChatSession.agent_id)
        .where(ChatSession.id.in_(threads)))}
    runs = {str(rid): name for rid, name in await session.execute(
        select(WorkflowRun.id, Workflow.name).join(Workflow, Workflow.id == WorkflowRun.workflow_id)
        .where(WorkflowRun.id.in_(threads)))}

    def source(thread_id: str) -> dict:
        if thread_id in runs:
            return {"type": "workflow", "name": runs[thread_id]}
        return {"type": "chat", "name": chats.get(thread_id, "대화")}

    return [{
        "id": a.id, "kind": a.kind, "thread_id": a.thread_id, "source": source(a.thread_id),
        "requester": users.get(a.requester_user_id), "approver": users.get(a.approver_user_id),
        "tool_name": a.tool_name, "title": a.title, "payload": a.payload, "reason": a.reason, "status": a.status,
        "created_at": a.created_at, "decided_at": a.decided_at, "decided_by": users.get(a.decided_by),
    } for a in approvals]


async def chat_history(graph: CompiledStateGraph, session_id: str) -> list[dict]:
    """대화 그래프 상태(체크포인터) → 프론트 ChatMessage (사람 말과 도구 호출이 없는 AI 답만)."""
    snapshot = await graph.aget_state(Runner.config(session_id))
    messages = (snapshot.values or {}).get("messages") or []
    at = snapshot.created_at  # 메시지마다 시각이 없어 마지막 저장 시각을 쓴다
    out = []
    for index, message in enumerate(messages):
        if isinstance(message, HumanMessage):
            role = "user"
        elif isinstance(message, AIMessage) and not message.tool_calls and message.text:
            role = "assistant"
        else:
            continue
        out.append({"id": message.id or f"{session_id}:{index}", "role": role, "content": message.text, "created_at": at})
    return out


# ── 뒤에서 실행 ──

Kind = Literal["chat", "workflow"]


@dataclass
class LiveRuns:
    execution: AgentExecution
    events: ThreadEvents = field(default_factory=ThreadEvents)
    sessions: SessionFactory = session_scope
    _tasks: set[asyncio.Task] = field(default_factory=set)

    def _spawn(self, work: Coroutine[Any, Any, None]) -> None:
        # 요청이 끝나도 도는 실행이라 요청의 컨텍스트(요청 DB 세션 등)를 물려받지 않게 빈 컨텍스트로 띄운다
        task = asyncio.get_running_loop().create_task(work, context=contextvars.Context())
        self._tasks.add(task)  # 끝나기 전에 가비지 수거되지 않게 잡아 둔다
        task.add_done_callback(self._tasks.discard)

    def start_chat(self, session_id: str, graph, ctx: RunContext, text: str) -> None:
        go = lambda: self.execution.runner.start(graph, thread_id=session_id, ctx=ctx,  # noqa: E731
                                                 inputs={"messages": [("user", text)]})
        self._spawn(self._drive(session_id, "chat", go, reset=True))

    def start_workflow(self, prepared: PreparedRun, message: str) -> None:
        thread_id = str(prepared.run_id)
        go = lambda: self.execution.runner.start(prepared.graph, thread_id=thread_id, ctx=prepared.ctx,  # noqa: E731
                                                 inputs={"message": message})
        self._spawn(self._drive(thread_id, "workflow", go, reset=True, starts=prepared.starts, ends=prepared.ends))

    def resume(self, thread_id: str, decisions: dict) -> None:
        self._spawn(self._resume(thread_id, decisions))

    async def _resume(self, thread_id: str, decisions: dict) -> None:
        try:
            kind, graph, ctx, ends = await self._reopen(thread_id)
        except Exception:
            logger.exception("이어 갈 실행을 다시 만들지 못했습니다: %s", thread_id)
            self.events.publish(thread_id, {"type": "run_finished", "status": "failed", "error": "이어 갈 실행을 찾지 못했습니다."})
            return
        go = lambda: self.execution.runner.resume(graph, thread_id=thread_id, ctx=ctx, decisions=decisions)  # noqa: E731
        await self._drive(thread_id, kind, go, ends=ends)

    async def _reopen(self, thread_id: str) -> tuple[Kind, Any, RunContext, tuple[str, ...]]:
        key = as_uuid(thread_id)
        async with self.sessions() as session:
            is_run = key is not None and await session.get(WorkflowRun, key) is not None
        if is_run:
            prepared = await reopen_workflow_run(key, self.execution, sessions=self.sessions)
            return "workflow", prepared.graph, prepared.ctx, prepared.ends
        graph, ctx = await reopen_chat(thread_id, self.execution, sessions=self.sessions)
        return "chat", graph, ctx, ()

    async def _drive(self, thread_id: str, kind: Kind, go: Callable[[], Awaitable[RunOutcome]], *, reset: bool = False,
                     starts: Sequence[str] = (), ends: Sequence[str] = ()) -> None:
        publish = lambda event: self.events.publish(thread_id, event)  # noqa: E731
        self.events.publish(thread_id, {"type": "run_started", "thread_id": thread_id}, reset=reset)
        for node_id in starts:
            publish({"type": "node", "node_id": node_id, "status": "done"})
        try:
            outcome = await go()
        except Exception:
            logger.exception("실행 실패: %s", thread_id)
            if kind == "workflow":
                await finish_workflow_run(uuid.UUID(thread_id), None, sessions=self.sessions)
            publish({"type": "run_finished", "status": "failed", "error": "실행에 실패했습니다."})
            return

        message_id = uuid.uuid4().hex
        if kind == "chat" and outcome.reply:
            publish({"type": "message_delta", "message_id": message_id, "text": outcome.reply})
        if kind == "workflow":
            for node_id, reply in (outcome.state.get("outputs") or {}).items():
                publish({"type": "node", "node_id": node_id, "status": "done", "output": {"reply": reply}})
        async with self.sessions() as session:
            approvals = (await session.scalars(select(ApprovalRequest).where(
                ApprovalRequest.id.in_(outcome.approvals)))).all() if outcome.approvals else []
            for approval in await approvals_out(session, approvals):
                publish({"type": "approval_required", "message_id": message_id if kind == "chat" else None,
                         "approval": approval})
            if kind == "chat" and (chat := await session.get(ChatSession, as_uuid(thread_id))):
                chat.updated_at = datetime.now(timezone.utc)
                await session.commit()
        if kind == "workflow":
            await finish_workflow_run(uuid.UUID(thread_id), outcome, sessions=self.sessions)
        if outcome.status == "completed":
            for node_id in ends:
                publish({"type": "node", "node_id": node_id, "status": "done"})
        publish({"type": "run_finished", "status": outcome.status})


async def reopen_chat(session_id: str, execution: AgentExecution, *, sessions: SessionFactory = session_scope):
    """대화가 시작할 때 고정한 게시 버전으로 그래프를 만들고, 대화한 사람 권한의 RunContext 를 만든다."""
    async with sessions() as session:
        chat = await session.get(ChatSession, as_uuid(session_id))
        if chat is None or chat.agent_id is None:
            raise ShareNotFound("대화를 찾을 수 없거나 에이전트가 지워졌습니다.")
        spec = await session.scalar(select(AgentVersion.spec).where(
            AgentVersion.agent_id == chat.agent_id, AgentVersion.version_no == chat.agent_version_no))
        if spec is None:
            raise ShareNotFound("대화에 쓴 에이전트 게시 버전이 없습니다.")
        principal = await principal_for(session, await session.get(User, chat.user_id))
        agent_id = chat.agent_id
    ctx = RunContext(principal, session_id=session_id, agent_id=str(agent_id), run_id=session_id)
    return execution.build(spec), ctx
