"""실행을 요청 밖(뒤)에서 돌리고 진행을 스레드 이벤트로 흘린다. 화면은 GET /api/threads/:id/events (SSE) 로 받는다.

- 스레드 = chat_session.id 또는 workflow_run.id, 빌더 시험 대화는 test-<에이전트 id>-<임의값> (DB 에 남기지 않음).
  이벤트 모양은 프론트 src/api/types.ts 의 StreamEvent.
- 새 실행을 시작하면 그 스레드의 이벤트 기록을 비우고, 승인 뒤 이어 가면 이어 붙인다. 도는 중에 늦게 연결한 화면은 기록을 처음부터 받고,
  끊겼다 다시 붙은 화면은 마지막으로 받은 id 뒤의 것만 받는다 (SSE id 줄, ?after=).
- 기록과 구독은 이 서버 프로세스 메모리에 있다. 워커를 여럿 띄우면 Redis 같은 공용 큐로 바꿔야 한다.
- 대화는 도는 중에 진행 단계(step: 계획·조회·서브에이전트·작업·승인·답 작성·완료)를 보내고, 답은 끝난 뒤 한 번에(message_delta 하나) 보낸다
  (services/run_steps.py). 워크플로 칸은 끝난 것만 알린다.
- sweep(): 승인 기한·대기 칸 시각이 지난 실행을 주기적으로 이어 간다.
"""

from __future__ import annotations

import asyncio
import contextvars
import itertools
import logging
import time
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Literal

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.graph.state import CompiledStateGraph
from sqlalchemy import String, cast, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.agent_drafts import resolve_agent_refs
from app.services.agent_execution import AgentExecution, with_attachment_reader
from app.services.agent_sharing import ShareError, ShareNotFound, can_use_agent
from app.services.attachments import unreadable_docs
from app.services.auth import principal_for
from agents.deep.builder import MissingTools
from agents.workflow.compiler import GraphError, loop_ids
from agents.workflow.nodes import error_text
from app.services.run_steps import StepLabels, StepTracker, WorkflowLog, steps_from_messages, workflow_progress
from app.services.runs import TEST_PREFIX, OnUpdate, Runner, RunOutcome, SessionFactory, run_usage
from app.services.uploads import split_attachment_context
from app.services.workflow_execution import PreparedRun, finish_workflow_run, reopen_workflow_run
from core.tools.registry import made_document
from core.tools.scheduled_actions import complete_scheduled_notifications
from core.run_context import RunContext, knowledge_of
from db.engine import session_scope
from db.models import (Agent, AgentVersion, ApprovalRequest, AuditLog, ChatSession, Dept, Notification, User, Workflow,
                       WorkflowRun)
from permission.store import as_uuid

logger = logging.getLogger(__name__)


async def record_agent_run(sessions, user_id: int | None, agent_id: int | None, ok: bool, *, test: bool = False,
                           usage: Mapping[str, Any] | None = None):
    """usage: 이 실행에서 맡긴 서브에이전트 (services/runs.run_usage) → context 에 남긴다."""
    if user_id is None:
        return
    async with sessions() as session:
        session.add(AuditLog(event_type="agent_test_finished" if test else "agent_run_finished",
                             user_id=user_id, agent_id=agent_id, executed=True, tool_ok=ok,
                             context=dict(usage) if usage else None))
        await session.commit()


def new_test_thread(agent_id: int) -> str:
    """빌더 시험 대화 스레드 id. UUID 가 아니라 작업 파일·감사 기록의 session_id 로는 남지 않는다."""
    return f"{TEST_PREFIX}{agent_id}-{uuid.uuid4().hex}"


def test_agent_id(thread_id: str) -> int | None:
    if not thread_id.startswith(TEST_PREFIX):
        return None
    head = thread_id[len(TEST_PREFIX):].split("-", 1)[0]
    return int(head) if head.isdigit() else None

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

async def notify_approvers(session: AsyncSession, approvals: Sequence[ApprovalRequest]) -> None:
    """워크플로 승인 단계가 열리면 결정할 사람 알림함에 남긴다. 알림을 열면 바로 승인·거절할 수 있다 (payload.approval_id).
    같은 승인으로 두 번 알리지 않는다."""
    asks = [a for a in approvals if a.kind != "wait" and a.status == "pending"]
    if not asks:
        return
    sent = set((await session.scalars(select(Notification.payload["approval_id"].as_integer()).where(
        Notification.kind == "workflow", Notification.payload["approval_id"].as_integer().in_([a.id for a in asks])))).all())
    session.add_all([Notification(
        user_id=a.approver_user_id or a.requester_user_id, kind="workflow", title=f"승인 요청 · {a.title}"[:200],
        body=a.reason or "", payload={"approval_id": a.id}, run_id=as_uuid(a.thread_id),
    ) for a in asks if a.id not in sent])
    await session.commit()


async def requester_denial(session: AsyncSession, thread_id: str) -> str | None:
    """승인이나 대기가 끝난 실행을 이어 가도 되는지. 요청한 직원의 계정이 꺼져 있으면 그 이유, 괜찮으면 None."""
    active = await session.scalar(select(User.is_active).join(ApprovalRequest, ApprovalRequest.requester_user_id == User.id)
                                  .where(ApprovalRequest.thread_id == thread_id).limit(1))
    return "요청한 직원의 계정이 꺼져 있어 이어서 실행하지 않았습니다." if active is False else None


async def notify_not_resumed(session: AsyncSession, thread_id: str, interrupt_ids: Sequence[str], reason: str) -> None:
    """승인했는데 실행을 이어 가지 못했으면 승인한 사람에게 알린다. 승인한 사람은 실행 화면을 볼 수 없어 된 줄로 안다."""
    approved = await session.scalars(select(ApprovalRequest).where(
        ApprovalRequest.thread_id == thread_id, ApprovalRequest.interrupt_id.in_(interrupt_ids),
        ApprovalRequest.status == "approved", ApprovalRequest.decided_by.is_not(None)))
    session.add_all([Notification(user_id=a.decided_by, kind="workflow", title=f"승인한 일이 실행되지 않았어요 · {a.title}"[:200],
                                  body=f"이유: {reason}", run_id=as_uuid(thread_id)) for a in approved])
    await session.commit()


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

    test_agents = {aid for aid in (test_agent_id(a.thread_id) for a in approvals) if aid}
    agents = dict((await session.execute(select(Agent.id, Agent.name).where(Agent.id.in_(test_agents)))).all())

    def source(thread_id: str) -> dict:
        if (agent_id := test_agent_id(thread_id)) is not None:
            return {"type": "test", "name": f"{agents.get(agent_id, '에이전트')} 시험"}
        if thread_id in runs:
            return {"type": "workflow", "name": runs[thread_id]}
        return {"type": "chat", "name": chats.get(thread_id, "대화")}

    return [{
        "id": a.id, "kind": a.kind, "thread_id": a.thread_id, "source": source(a.thread_id),
        "requester": users.get(a.requester_user_id), "approver": users.get(a.approver_user_id),
        "tool_name": a.tool_name, "title": a.title, "payload": a.payload, "reason": a.reason, "status": a.status,
        "created_at": a.created_at, "decided_at": a.decided_at, "decided_by": users.get(a.decided_by),
        "decision_comment": a.payload.get("decision_comment"),
    } for a in approvals]


async def chat_history(graph: CompiledStateGraph, session_id: str, labels: StepLabels | None = None, *,
                       running: bool = False) -> list[dict]:
    """대화 그래프 상태(체크포인터) → 프론트 ChatMessage (사람 말과 도구 호출이 없는 AI 답만).

    AI 답에는 그 답까지의 흐름(계획·도구·서브에이전트·답 작성·완료)을 진행 단계(steps)로 붙인다 (run_steps.steps_from_messages).
    running: 지금 도는 중인지. 돌지 않고 승인도 기다리지 않는데 마지막 질문에 답이 없으면(멈춤·실패) 그 자리를 남긴다.
    """
    snapshot = await graph.aget_state(Runner.config(session_id))
    closed = not running and not snapshot.interrupts
    return history_out((snapshot.values or {}).get("messages") or [], snapshot.created_at, session_id, labels,
                       closed=closed)


def history_graph(execution: AgentExecution) -> CompiledStateGraph:
    """지난 대화를 읽을 때 쓰는 빈 설정의 에이전트 그래프 (보기 전용, 실행하지 않는다).
    메시지 칸은 체크포인트에 변경분만 저장되는 DeltaChannel 이라 같은 모양의 그래프가 있어야 다시 조립된다.
    딥에이전트 그래프는 설정과 상관없이 messages 칸과 도구 칸(승인 대기)이 같으므로 빈 설정으로 충분하다.
    그래서 에이전트가 지워졌거나 그 도구·모델이 지금 없어도 지난 대화는 읽을 수 있다."""
    return execution.build({"name": "history", "system_prompt": ""})


UNFINISHED_TEXT = "답을 끝내기 전에 멈췄어요. 필요하면 다시 물어봐 주세요."  # 직원이 보는 말
# 모델이 읽는 말. 위의 말을 그대로 두면 새 질문에 답하고 나서 멈춘 질문을 이어서 하기도 한다
CLOSED_TEXT = "이 질문은 답하지 않은 채로 끝났습니다. 다시 요청받기 전에는 이어서 하지 않습니다."


def is_answer(message: Any) -> bool:
    """직원에게 보인 답인지 (도구를 부르며 적은 말은 빼고)."""
    return isinstance(message, AIMessage) and not message.tool_calls and bool(message.text)


def close_unanswered(messages: Sequence[Any]) -> list[AIMessage]:
    """마지막 질문이 답 없이 끝났으면(멈춤·실패) 그 자리를 닫는 답. 다음 질문 앞에 넣어 대화 기록에 남긴다.
    남기지 않으면 모델에게는 답할 질문이 둘로 보여, 새 질문 대신 멈춘 질문에 답한다."""
    if not messages or is_answer(messages[-1]):
        return []
    return [AIMessage(CLOSED_TEXT, additional_kwargs={"unfinished": True})]


def documents_made(messages: Sequence[Any]) -> list[dict]:
    """도구가 만들어 내 문서에 저장한 문서 → 채팅 답 아래 내려받기 카드 (core/tools/registry.made_document)."""
    found: dict[str, dict] = {}
    for message in messages:
        if isinstance(message, ToolMessage) and message.status != "error" and (doc := made_document(message.artifact)):
            found[doc["document_id"]] = doc
    return list(found.values())


def last_turn(messages: Sequence[Any]) -> list:
    """마지막 사람 메시지 뒤의 메시지들 (이번 차례)."""
    for index in range(len(messages) - 1, -1, -1):
        if isinstance(messages[index], HumanMessage):
            return list(messages[index + 1:])
    return list(messages)


def history_out(messages: list, at: Any, session_id: str, labels: StepLabels | None = None, *,
                closed: bool = False) -> list[dict]:
    """저장된 메시지 → 프론트 ChatMessage. at: 마지막 저장 시각 (메시지마다 시각이 없어 이것을 쓴다).
    closed: 실행이 끝났는데(멈춤·실패) 마지막 질문에 답이 없으면, 그때까지 한 단계와 함께 UNFINISHED_TEXT 를 답 자리에 둔다
    (새로 고침하면 멈춘 답이 통째로 사라져 질문만 남던 것)."""
    labels = labels or StepLabels()
    out, turn = [], []
    for index, message in enumerate(messages):
        if isinstance(message, HumanMessage):
            content, files = split_attachment_context(message.text)
            out.append({"id": message.id or f"{session_id}:{index}", "role": "user", "content": content,
                        "attachments": files, "created_at": at})
            turn = []
            continue
        if not is_answer(message):
            turn.append(message)
            continue
        if message.additional_kwargs.get("unfinished"):  # close_unanswered 가 닫은 자리
            content, steps = UNFINISHED_TEXT, steps_from_messages(turn, labels, completed=False) if turn else []
        else:
            content, steps = message.text, steps_from_messages([*turn, message], labels)
        out.append({"id": message.id or f"{session_id}:{index}", "role": "assistant", "content": content,
                    "steps": steps, "created_at": at,
                    **({"documents": docs} if (docs := documents_made(turn)) else {})})
        turn = []
    if closed and out and out[-1]["role"] == "user":
        out.append({"id": f"{session_id}:unfinished", "role": "assistant", "content": UNFINISHED_TEXT,
                    "steps": steps_from_messages(turn, labels, completed=False) if turn else [], "created_at": at})
    return out


# ── 뒤에서 실행 ──

Kind = Literal["chat", "workflow"]


@dataclass(frozen=True)
class TestThread:
    """빌더 시험 대화: 누가 어느 에이전트 초안으로 시험하는지. 서버를 다시 켜면 사라진다."""
    user_id: int
    agent_id: int
    ctx: RunContext
    spec: dict | None = None


@dataclass
class LiveRuns:
    execution: AgentExecution
    events: ThreadEvents = field(default_factory=ThreadEvents)
    sessions: SessionFactory = session_scope
    tests: dict[str, TestThread] = field(default_factory=dict)
    logs: dict[str, WorkflowLog] = field(default_factory=dict)  # 지금 도는 워크플로의 칸별 기록 (멈추면 라우터가 꺼내 저장한다)
    _tasks: set[asyncio.Task] = field(default_factory=set)
    _by_thread: dict[str, asyncio.Task] = field(default_factory=dict)

    def _spawn(self, thread_id: str, work: Coroutine[Any, Any, None]) -> None:
        # 요청이 끝나도 도는 실행이라 요청의 컨텍스트(요청 DB 세션 등)를 물려받지 않게 빈 컨텍스트로 띄운다
        task = asyncio.get_running_loop().create_task(work, name=thread_id, context=contextvars.Context())
        self._tasks.add(task)  # 끝나기 전에 가비지 수거되지 않게 잡아 둔다
        self._by_thread[thread_id] = task

        def finished(done):
            self._tasks.discard(done)
            if self._by_thread.get(thread_id) is done:
                self._by_thread.pop(thread_id)

        task.add_done_callback(finished)

    def running(self, thread_id: str) -> bool:
        return any(task.get_name() == thread_id and not task.done() for task in self._tasks)

    async def stop(self, thread_id: str) -> None:
        tasks = [task for task in self._tasks if task.get_name() == thread_id and not task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await self._complete_scheduled_notifications(thread_id, "실행이 중지되었습니다.", "cancelled")
        self.events.publish(thread_id, {"type": "run_finished", "status": "cancelled"})

    async def _complete_scheduled_notifications(self, thread_id: str, result_text: str, status: str) -> None:
        try:
            await complete_scheduled_notifications(thread_id, result_text, status, sessions=self.sessions)
        except Exception:
            logger.exception("예약 알림 완료 처리를 저장하지 못했습니다: %s", thread_id)

    def start_chat(self, session_id: str, graph, ctx: RunContext, text: str) -> None:
        ctx = replace(ctx, question=split_attachment_context(text)[0].strip() or None)

        async def go(on_update: OnUpdate | None) -> RunOutcome:
            before = (await graph.aget_state(Runner.config(session_id))).values or {}
            messages = [*close_unanswered(before.get("messages") or []), ("user", text)]
            return await self.execution.runner.start(graph, thread_id=session_id, ctx=ctx, inputs={"messages": messages},
                                                     on_update=on_update)

        self._spawn(session_id, self._drive(session_id, "chat", go, reset=True, ctx=ctx))

    def start_test(self, thread_id: str, test: TestThread, graph, text: str) -> None:
        """저장한 초안으로 시험 실행. 대화 목록에는 남기지 않고, 이어 갈 때(승인 뒤)도 그때의 초안으로 다시 만든다."""
        self.tests[thread_id] = test
        self.start_chat(thread_id, graph, test.ctx, text)

    def test_owner(self, thread_id: str) -> int | None:
        test = self.tests.get(thread_id)
        return test.user_id if test else None

    def start_workflow(self, prepared: PreparedRun, inputs: Mapping[str, Any], carried: Mapping[str, Any] | None = None) -> None:
        """carried: 한 칸만 돌릴 때 지난 실행에서 이어받은 상태 (workflow_execution.carry_over)."""
        thread_id = str(prepared.run_id)
        go = lambda on_update: self.execution.runner.start(prepared.graph, thread_id=thread_id,  # noqa: E731
                                                           ctx=prepared.ctx, inputs={**(carried or {}), "inputs": dict(inputs)},
                                                           on_update=on_update)
        self._spawn(thread_id, self._drive(thread_id, "workflow", go, reset=True, ctx=prepared.ctx, graph=prepared.graph))

    def resume(self, thread_id: str, decisions: dict) -> None:
        # An approval may be decided while the initial task publishes its final waiting event.
        previous = self._by_thread.get(thread_id)

        async def after_previous():
            if previous is not None:
                await asyncio.shield(previous)
            await self._resume(thread_id, decisions)

        self._spawn(thread_id, after_previous())

    async def sweep(self, every_seconds: float) -> None:
        """기한이 지난 승인(timeout)과 시각이 된 대기 칸을 닫고 그 실행을 이어 간다. 서버가 떠 있는 동안 돈다."""
        while True:
            try:
                for decided in await self.execution.runner.approvals.expire_due():
                    self.resume(decided.thread_id, dict(decided.resume))
            except Exception:
                logger.exception("승인 기한·대기 확인에 실패했습니다")
            await asyncio.sleep(every_seconds)

    async def close_interrupted(self) -> None:
        """서버가 꺼질 때 돌고 있던 워크플로를 '실패'로 끝낸다. 그대로 두면 계속 '실행 중'으로 남아 지울 수도 없다.
        승인·대기 칸에서 멈춘 것은 이어 갈 수 있어 두고, 결정은 났는데 이어 가던 중에 꺼진 것은 함께 끝낸다.
        서버가 켜질 때, 다른 실행을 시작하기 전에 부른다. DB 를 나눠 쓰는 다른 서버가 돌리는 것까지 끝내므로 켠 서버에서만 쓴다
        (app/main.py 의 CLOSE_INTERRUPTED_RUNS)."""
        async with self.sessions() as session:
            open_ask = select(ApprovalRequest.id).where(ApprovalRequest.thread_id == cast(WorkflowRun.id, String),
                                                        ApprovalRequest.status == "pending")
            stopped = (await session.scalars(select(WorkflowRun.id).where(
                WorkflowRun.status.in_(("running", "waiting")), ~open_ask.exists()))).all()
        for run_id in stopped:
            reason = "서버가 다시 시작돼 멈췄습니다. 다시 실행해 주세요."
            await finish_workflow_run(run_id, None, sessions=self.sessions, error=reason)
            await self._complete_scheduled_notifications(str(run_id), reason, "failed")

    async def _resume(self, thread_id: str, decisions: dict) -> None:
        try:
            async with self.sessions() as session:
                denied = await requester_denial(session, thread_id)
            if denied is None:
                kind, graph, ctx = await self._reopen(thread_id)
            if denied is None and kind == "chat":  # 승인을 기다리는 동안 공유가 끝났거나 부서를 옮겼을 수 있다
                test = self.tests.get(thread_id)
                async with self.sessions() as session:
                    denied = await (docs_denial(session, graph, thread_id, test.user_id) if test else
                                    chat_denial(session, await session.get(ChatSession, as_uuid(thread_id)), graph))
        except Exception as error:
            logger.exception("이어 갈 실행을 다시 만들지 못했습니다: %s", thread_id)
            denied = str(error) if isinstance(error, (ShareError, GraphError, MissingTools)) else "이어 갈 실행을 찾지 못했습니다."
        if denied:
            await self._not_resumed(thread_id, decisions, denied)
            return
        go = lambda on_update: self.execution.runner.resume(graph, thread_id=thread_id, ctx=ctx,  # noqa: E731
                                                            decisions=decisions, on_update=on_update)
        await self._drive(thread_id, kind, go, ctx=ctx, graph=graph if kind == "workflow" else None)

    async def _not_resumed(self, thread_id: str, decisions: dict, reason: str) -> None:
        """이어 가지 못한 실행을 '대기 중'으로 남기지 않는다: 워크플로는 '실패'로 끝내고, 승인한 사람에게 알린다."""
        if (run_id := as_uuid(thread_id)) is not None:  # 대화면 workflow_run 에 없어 아무것도 하지 않는다
            await finish_workflow_run(run_id, None, sessions=self.sessions, error=reason)
        async with self.sessions() as session:
            await notify_not_resumed(session, thread_id, list(decisions), reason)
        await self._complete_scheduled_notifications(thread_id, reason, "failed")
        self.events.publish(thread_id, {"type": "run_finished", "status": "failed", "error": reason})

    async def _reopen(self, thread_id: str) -> tuple[Kind, Any, RunContext]:
        if (test := self.tests.get(thread_id)) is not None:
            if test.spec is not None:
                return "chat", self.execution.build(test.spec), test.ctx
            async with self.sessions() as session:
                agent = await session.get(Agent, test.agent_id)
                if agent is None:
                    raise ShareNotFound("시험하던 에이전트가 지워졌습니다.")
                spec = await resolve_agent_refs(session, agent.draft_spec, test.ctx.principal.user_id)
            return "chat", self.execution.build(spec), test.ctx
        key = as_uuid(thread_id)
        async with self.sessions() as session:
            is_run = key is not None and await session.get(WorkflowRun, key) is not None
        if is_run:
            prepared = await reopen_workflow_run(key, self.execution, sessions=self.sessions)
            return "workflow", prepared.graph, prepared.ctx
        graph, ctx = await reopen_chat(thread_id, self.execution, sessions=self.sessions)
        return "chat", graph, ctx

    def step_labels(self) -> StepLabels:
        return StepLabels.load(self.execution.tools)

    async def _drive(self, thread_id: str, kind: Kind, go: Callable[[OnUpdate | None], Awaitable[RunOutcome]], *,
                     reset: bool = False,
                     ctx: RunContext | None = None,
                     graph: CompiledStateGraph | None = None) -> None:
        """graph: 워크플로일 때 도는 그래프 (어느 칸이 도는지 알릴 때 쓴다)."""
        if kind == "workflow":
            async with self.sessions() as session:
                run = await session.get(WorkflowRun, uuid.UUID(thread_id))
                if run is None or run.status == "cancelled":
                    return
        publish = lambda event: self.events.publish(thread_id, event)  # noqa: E731
        self.events.publish(thread_id, {"type": "run_started", "thread_id": thread_id}, reset=reset)
        message_id = uuid.uuid4().hex  # 진행 단계와 답이 같은 말풍선에 붙도록 먼저 정한다
        steps = StepTracker(lambda step: publish({"type": "step", "message_id": message_id, "step": step}),
                            self.step_labels()) if kind == "chat" else None
        log = self.logs.setdefault(thread_id, WorkflowLog(ctx.made if ctx else [])) if kind == "workflow" else None

        def progress(event: dict) -> None:
            log.add(event)
            publish(event)

        # 워크플로는 칸이 시작·끝날 때마다 node 이벤트를 내서 지금 어느 단계인지 보인다
        on_update = workflow_progress(progress, loop_ids(graph), self.step_labels()) if log else steps.feed if steps else None
        try:
            outcome = await go(on_update)
        except Exception as error:
            logger.exception("실행 실패: %s", thread_id)
            reason = error_text(error) if kind == "workflow" else "실행에 실패했습니다."
            if steps:
                steps.finish("failed")
            if kind == "workflow":
                await finish_workflow_run(uuid.UUID(thread_id), None, sessions=self.sessions, error=reason,
                                          log=self.logs.pop(thread_id, None))
            elif ctx is not None:
                await self._audit_chat(thread_id, ctx, False)
            await self._complete_scheduled_notifications(thread_id, "실행에 실패했습니다. 대화에서 상태를 확인해 주세요.",
                                                         "failed")
            publish({"type": "run_finished", "status": "failed", "error": reason})
            return

        if steps:
            steps.finish(outcome.status)
        messages = outcome.state.get("messages") or []
        # 답은 이미 저장됐다. 저장된 번호(chat_history 의 id)도 같이 보내, 이 순간 대화를 연 화면이 같은 답을 두 번 보이지 않게 한다
        saved = next((m.id for m in reversed(messages) if is_answer(m)), None) if kind == "chat" and outcome.reply else None
        answer = {"message_id": message_id, "saved_id": saved}
        if kind == "chat" and outcome.reply:
            publish({"type": "message_delta", **answer, "text": outcome.reply})
        if kind == "workflow":
            for node_id, value in (outcome.state.get("values") or {}).items():
                if node_id not in graph.nodes:  # 지난 실행에서 이어받은 값
                    continue
                failed = isinstance(value, Mapping) and "error" in value
                publish({"type": "node", "node_id": node_id, "status": "failed" if failed else "done", "output": value})
        async with self.sessions() as session:
            approvals = (await session.scalars(select(ApprovalRequest).where(
                ApprovalRequest.id.in_(outcome.approvals)))).all() if outcome.approvals else []
            for approval in await approvals_out(session, approvals):
                publish({"type": "approval_required", "message_id": message_id if kind == "chat" else None,
                         "approval": approval})
            if kind == "workflow":
                await notify_approvers(session, approvals)
            # 승인 대기로 멈췄으면 아직 저장 전이다 (state 에는 앞 차례 결과가 남아 있다)
            if outcome.status == "completed" and (memory := outcome.state.get("memory_result")):
                publish({"type": "memory_updated", **answer, **memory})
            if kind == "chat" and (docs := documents_made(last_turn(messages))):
                publish({"type": "documents", **answer, "documents": docs})
            if kind == "chat" and (key := as_uuid(thread_id)) and (chat := await session.get(ChatSession, key)):
                chat.updated_at = datetime.now(timezone.utc)
                await session.commit()
        status = outcome.status
        if kind == "workflow":
            await finish_workflow_run(uuid.UUID(thread_id), outcome, sessions=self.sessions, log=self.logs.pop(thread_id, None))
            ending = outcome.ending()
            if ending.status in ("failed", "cancelled"):
                await self._complete_scheduled_notifications(thread_id, ending.reason or "실행이 중지되었습니다.", ending.status)
                publish({"type": "run_finished", "status": ending.status, "error": ending.reason})
                return
        elif status == "completed" and ctx is not None:
            await self._audit_chat(thread_id, ctx, True, run_usage(outcome.state))
        if status in ("completed", "failed", "cancelled"):
            await self._complete_scheduled_notifications(thread_id, outcome.reply or "실행 결과가 없습니다.", status)
        publish({"type": "run_finished", "status": status})

    async def _audit_chat(self, thread_id: str, ctx: RunContext, ok: bool, usage: Mapping[str, Any] | None = None):
        try:
            async with self.sessions() as session:
                user_id = await session.scalar(select(User.id).where(User.login_id == ctx.principal.user_id))
            agent_id = int(ctx.agent_id) if ctx.agent_id is not None else None
            await record_agent_run(self.sessions, user_id, agent_id, ok, test=thread_id in self.tests, usage=usage)
        except Exception:
            logger.exception("Failed to record execution metrics for %s", thread_id)


async def docs_denial(session: AsyncSession, graph: CompiledStateGraph, thread_id: str, user_id: int) -> str | None:
    """대화에는 전에 찾은 문서 내용이 남아 있어 모델이 다시 읽는다. 그래서 그동안 읽은 문서(doc_sources)를 지금 권한으로 다시 본다.
    볼 수 없는 것이 있으면 이어 갈 수 없는 이유, 없으면 None."""
    read = (await graph.aget_state(Runner.config(thread_id))).values.get("doc_sources") or []
    if read and await unreadable_docs(session, user_id, read, user_id):
        return "이 대화에서 읽은 문서 중 지금 볼 수 없는 것이 있어 이어서 대화할 수 없습니다. 새 대화를 시작해 주세요."
    return None


async def chat_denial(session: AsyncSession, chat: ChatSession, graph: CompiledStateGraph) -> str | None:
    """이 대화를 이어 갈 수 없는 이유 (공유가 끝났거나 부서를 옮김, 읽은 문서를 지금 볼 수 없음). 이어 가도 되면 None."""
    login_id = await session.scalar(select(User.login_id).where(User.id == chat.user_id))
    if not await can_use_agent(session, chat.agent_id, login_id):
        return "이 에이전트의 공유가 끝나 이어서 대화할 수 없습니다."
    return await docs_denial(session, graph, str(chat.id), chat.user_id)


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
        spec = await resolve_agent_refs(session, spec, principal.user_id)  # 서브에이전트로 쓴 게시 에이전트 권한 다시 확인
        agent_id = chat.agent_id
    ctx = RunContext(principal, session_id=session_id, agent_id=str(agent_id), run_id=session_id, memory="write",
                     knowledge=knowledge_of(spec))
    return execution.build(with_attachment_reader(spec, execution.tools)), ctx
