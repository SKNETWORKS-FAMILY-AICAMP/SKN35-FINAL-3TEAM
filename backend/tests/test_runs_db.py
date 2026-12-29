"""공용 실행기: 실행 → 승인 대기함 → 결정 → 이어 가기. 실제 DB 의 되돌리는 트랜잭션 안에서 돈다.

마지막 시험은 실제 Postgres 체크포인터를 쓰고, 다른 그래프 인스턴스로 이어 가서 서버 재시작을 흉내 낸다.
체크포인터 표는 트랜잭션 밖이라 시험이 끝나면 그 thread 를 지운다.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Interrupt
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import JSONB

from agents.deep.builder import AgentSpec, SubAgentSpec, build_agent
from app.services.runs import ApprovalEditError, ApprovalError, DbApprovalStore, Runner, ticket_from_interrupt
from core.middleware.permission import _as_executed
from core.middleware.stack import GuardDeps, load_middleware_config, middleware_factory
from core.run_context import RunContext
from permission.contracts import Principal
from permission.store import build_permission_stores, load_permission_config
from tests.conftest import needs_db
from tests.fakes import make_tools, scripted, test_catalog

ALICE = RunContext(principal=Principal(user_id="t-alice", attributes={"security_grade": 2}), session_id="s")


def test_workflow_approval_ticket():
    ticket = ticket_from_interrupt(Interrupt(value={"type": "workflow_approval", "title": "송금 확인", "approver": "boss"},
                                             id="i1"), "th", ALICE)
    assert (ticket.kind, ticket.title, ticket.approver, ticket.requester) == ("workflow_step", "송금 확인", "boss", "t-alice")
    with pytest.raises(ValueError):
        ticket_from_interrupt(Interrupt(value={"type": "other"}, id="i2"), "th", ALICE)


@pytest.fixture
async def sessions(db_sessions):
    async with db_sessions() as s:
        dept = await s.scalar(text("INSERT INTO dept (name) VALUES ('시험부') RETURNING id"))
        for login in ("t-alice", "t-eve"):
            await s.execute(text("INSERT INTO users (login_id, name, dept_id) VALUES (:l, :l, :d)"), {"l": login, "d": dept})
        await s.execute(text("""INSERT INTO policy_rule (policy_rule_id, priority, tool, decision, reason)
            VALUES ('ask-send', 10, 'send_mail', 'ask', '메일은 보내기 전에 확인합니다'),
                   ('allow-all', 20, '*', 'allow', NULL)"""))
        await s.commit()
    return db_sessions


def ai_calls(*calls):
    """AI 메시지 하나에 툴 호출 여러 개 (병렬 호출)."""
    return AIMessage(content="", tool_calls=[{"name": n, "args": a, "id": i, "type": "tool_call"} for n, a, i in calls])


def setup_agent(sessions, model, executed, *, spec=None, checkpointer=None, tools=None):
    stores = build_permission_stores(load_permission_config(), sessions)
    tools = tools or make_tools(executed)
    deps = GuardDeps(checker=stores.checker, audit=stores.audit, tools=tools, doc_grades=stores.doc_grades)
    graph = build_agent(spec or AgentSpec(name="m", system_prompt="", tools=("send_mail",)), tools=tools,
                        resolve_model=lambda _: model,
                        middleware=middleware_factory(load_middleware_config(), deps, test_catalog()),
                        checkpointer=checkpointer or InMemorySaver())
    return graph, Runner(DbApprovalStore(sessions)), DbApprovalStore(sessions)


async def approval_rows(sessions, thread):
    async with sessions() as s:
        return (await s.execute(text("SELECT id, kind, status, title, tool_name, resumed_at IS NOT NULL "
                                     "FROM approval_request WHERE thread_id = :t ORDER BY id"), {"t": thread})).all()


INPUT = {"messages": [{"role": "user", "content": "메일 보내"}]}


@needs_db
@pytest.mark.parametrize(("outcome", "sent", "reply"), [("approved", ["send_mail"], "보냈어요"), ("rejected", [], "안 보냈어요")])
async def test_approve_or_reject_then_resume(sessions, outcome, sent, reply):
    executed: list[str] = []
    model = scripted(ai_calls(("send_mail", {"to": "x"}, "c1")), AIMessage(content=reply))
    graph, runner, store = setup_agent(sessions, model, executed)

    first = await runner.start(graph, thread_id="th-1", ctx=ALICE, inputs=INPUT)
    assert first.status == "waiting" and len(first.approvals) == 1 and executed == []
    [(approval_id, kind, status, title, tool, resumed)] = await approval_rows(sessions, "th-1")
    assert (kind, status, title, tool, resumed) == ("tool", "pending", "메일 보내기 실행 승인", "send_mail", False)

    with pytest.raises(ApprovalError, match="권한"):
        await store.decide(approval_id, "t-eve", "approved")  # 요청자가 아닌 사람
    decided = await store.decide(approval_id, "t-alice", outcome)
    assert decided.thread_id == "th-1" and list(decided.resume.values()) == [{"outcome": outcome}]
    with pytest.raises(ApprovalError, match="이미"):
        await store.decide(approval_id, "t-alice", outcome)

    done = await runner.resume(graph, thread_id="th-1", ctx=ALICE, decisions=decided.resume)
    assert (done.status, done.reply, executed) == ("completed", reply, sent)
    assert (await approval_rows(sessions, "th-1"))[0][2:] == (outcome, "메일 보내기 실행 승인", "send_mail", True)
    async with sessions() as s:
        audit = (await s.execute(text("SELECT event_type, approval, executed FROM audit_log WHERE tool_name = 'send_mail' "
                                    "AND user_id = (SELECT id FROM users WHERE login_id = 't-alice') ORDER BY id"))).all()
    assert [tuple(r) for r in audit] == [("approval_decided", outcome, False), ("tool_call", outcome, outcome == "approved")]


@needs_db
async def test_decision_and_reason_outlive_the_approval_request(sessions):
    """승인 요청이 지워져도 누가·무엇을·왜 결정했는지 감사 로그에 남는다. 사유의 개인정보는 가리고, 실패한 결정은 남기지 않는다."""
    store = DbApprovalStore(sessions)
    thread = str(uuid.uuid4())
    ids = [await store.open(ticket_from_interrupt(Interrupt(value={
        "type": "approval", "tool": "send_mail", "display_name": "메일 보내기", "call_id": f"c{n}", "approver": "t-eve",
        "arguments": {"subject": "초안"}, "editable": {"subject": {"max_length": 10}}}, id=f"i-{n}"), thread, ALICE)) for n in (1, 2)]
    with pytest.raises(ApprovalError):
        await store.decide(ids[0], "t-alice", "rejected", comment="권한 없는 사람")
    await store.decide(ids[0], "t-eve", "rejected", comment="  받는 사람이 틀렸어요. 010-1234-5678 로 연락 주세요  ")
    with pytest.raises(ApprovalError, match="이미"):
        await store.decide(ids[0], "t-eve", "approved")
    await store.decide(ids[1], "t-eve", "approved", {"subject": "고친 제목"}, comment="  ")

    async with sessions() as s:
        payloads = (await s.scalars(text("SELECT payload FROM approval_request WHERE thread_id = :t ORDER BY id")
                                    .columns(payload=JSONB), {"t": thread})).all()
        await s.execute(text("DELETE FROM approval_request WHERE thread_id = :t"), {"t": thread})
        await s.commit()
        logs = (await s.execute(text("""
            SELECT u.login_id, a.tool_name, a.call_id, a.approval, a.reason, a.decision, a.executed, a.target_id, a.context
            FROM audit_log a JOIN users u ON u.id = a.user_id WHERE a.run_id = CAST(:t AS UUID) ORDER BY a.id""")
                                .columns(context=JSONB), {"t": thread})).all()
        alice = (await s.execute(text("SELECT id, name FROM users WHERE login_id = 't-alice'"))).one()
    assert payloads[0]["decision_comment"] == "받는 사람이 틀렸어요. 010-1234-5678 로 연락 주세요"  # 요청한 사람에게는 그대로
    assert "decision_comment" not in payloads[1]
    about = {"name": "메일 보내기 실행 승인", "requester": {"id": alice.id, "name": alice.name}}
    assert [tuple(log) for log in logs] == [
        ("t-eve", "send_mail", "c1", "rejected", "받는 사람이 틀렸어요. [가림] 로 연락 주세요", None, False, ids[0], about),
        ("t-eve", "send_mail", "c2", "approved", None, None, False, ids[1], {**about, "approval_edits": ["subject"]})]


@needs_db
async def test_text_can_be_fixed_while_approving(sessions):
    """승인하면서 고친 제목으로 보내고, 처음 값은 승인 기록에 남는다. 받는 사람처럼 고칠 수 없는 칸·빈 값·긴 글은 막는다."""
    sent: list[dict] = []
    tools = make_tools([])

    @tool
    def send_mail(to: str, subject: str) -> str:
        """메일을 보낸다."""
        sent.append({"to": to, "subject": subject})
        return "보냄"

    send_mail.metadata = {**tools["send_mail"].metadata, "editable": {"subject": {"max_length": 10}}}
    model = scripted(ai_calls(("send_mail", {"to": "x", "subject": "초안"}, "c1")), AIMessage(content="끝"))
    graph, runner, store = setup_agent(sessions, model, [], tools={**tools, "send_mail": send_mail})

    [approval_id] = (await runner.start(graph, thread_id="th-edit", ctx=ALICE, inputs=INPUT)).approvals
    for outcome, bad in (("approved", {"to": "y"}), ("approved", {"subject": "  "}), ("approved", {"subject": "가" * 11}),
                         ("rejected", {"subject": "고침"})):
        with pytest.raises(ApprovalEditError):
            await store.decide(approval_id, "t-alice", outcome, bad)
    decided = await store.decide(approval_id, "t-alice", "approved", {"subject": "고친 제목"})
    assert list(decided.resume.values()) == [{"outcome": "approved", "edits": {"subject": "고친 제목"}}]
    done = await runner.resume(graph, thread_id="th-edit", ctx=ALICE, decisions=decided.resume)

    assert sent == [{"to": "x", "subject": "고친 제목"}]
    messages = done.state["messages"]  # 대화 기록은 처음 값 그대로, 모델에는 실제로 보낸 값으로 보인다
    before, seen = (next(m for m in ms if m.type == "ai" and m.tool_calls).tool_calls[0]["args"] for ms in (messages, _as_executed(messages)))
    assert (before["subject"], seen) == ("초안", {"to": "x", "subject": "고친 제목"})
    async with sessions() as s:
        payload = await s.scalar(text("SELECT payload FROM approval_request WHERE id = :i").columns(payload=JSONB), {"i": approval_id})
        logged = (await s.execute(text("SELECT arguments, context FROM audit_log WHERE tool_name = 'send_mail' AND executed "
                                       "AND user_id = (SELECT id FROM users WHERE login_id = 't-alice')")
                                  .columns(arguments=JSONB, context=JSONB))).all()
    assert payload["arguments"]["subject"] == "초안" and payload["edits"] == {"subject": "고친 제목"}
    assert [r.context["approval_edits"] for r in logged] == [["subject"]]


@needs_db
async def test_named_approver_fixes_the_text_and_requester_cannot(sessions):
    """승인자가 따로 있으면 그 사람만 고쳐서 승인한다. 그대로 승인하면 고친 것으로 남지 않는다."""
    store = DbApprovalStore(sessions)
    for n, subject, resumed in ((1, "고친 제목", {"outcome": "approved", "edits": {"subject": "고친 제목"}}),
                                (2, "초안", {"outcome": "approved"})):
        approval_id = await store.open(ticket_from_interrupt(Interrupt(value={
            "type": "approval", "tool": "send_mail", "approver": "t-eve", "arguments": {"subject": "초안"},
            "editable": {"subject": {"max_length": 10}}}, id=f"i-{n}"), f"th-eve-{n}", ALICE))
        with pytest.raises(ApprovalError, match="권한"):
            await store.decide(approval_id, "t-alice", "approved", {"subject": subject})
        assert list((await store.decide(approval_id, "t-eve", "approved", {"subject": subject})).resume.values()) == [resumed]


@needs_db
async def test_parallel_approvals_resume_once_after_all_decided(sessions):
    executed: list[str] = []
    model = scripted(ai_calls(("send_mail", {"to": "a"}, "c1"), ("send_mail", {"to": "b"}, "c2")), AIMessage(content="끝"))
    graph, runner, store = setup_agent(sessions, model, executed)

    first = await runner.start(graph, thread_id="th-2", ctx=ALICE, inputs=INPUT)
    assert first.status == "waiting" and len(first.approvals) == 2
    a, b = first.approvals
    assert (await store.decide(a, "t-alice", "approved")).resume is None  # 하나 남음 → 아직 이어 가지 않음
    decided = await store.decide(b, "t-alice", "rejected")
    assert sorted(v["outcome"] for v in decided.resume.values()) == ["approved", "rejected"]

    done = await runner.resume(graph, thread_id="th-2", ctx=ALICE, decisions=decided.resume)
    assert done.status == "completed" and executed == ["send_mail"]


@needs_db
async def test_subagent_approval_goes_through_inbox(sessions):
    executed: list[str] = []
    spec = AgentSpec(name="m", system_prompt="", tools=(), subagents=(
        SubAgentSpec(name="mailer", description="메일 담당", system_prompt="", tools=("send_mail",)),))
    model = scripted(ai_calls(("task", {"subagent_type": "mailer", "description": "x 에게 메일"}, "c1")),
                     ai_calls(("send_mail", {"to": "x"}, "c2")), AIMessage(content="보냄"), AIMessage(content="끝"))
    graph, runner, store = setup_agent(sessions, model, executed, spec=spec)

    first = await runner.start(graph, thread_id="th-3", ctx=ALICE, inputs=INPUT)
    assert first.status == "waiting" and len(first.approvals) == 1
    decided = await store.decide(first.approvals[0], "t-alice", "approved")
    done = await runner.resume(graph, thread_id="th-3", ctx=ALICE, decisions=decided.resume)
    assert (done.status, done.reply, executed) == ("completed", "끝", ["send_mail"])


@needs_db
async def test_postgres_checkpointer_resumes_on_new_graph_instance(sessions):
    """멈춘 뒤 서버가 다시 떠도(새 그래프 인스턴스) 체크포인터에서 이어 간다."""
    from core.checkpoint import open_checkpointer

    thread = f"t-{uuid.uuid4()}"
    executed: list[str] = []
    model = scripted(ai_calls(("send_mail", {"to": "x"}, "c1")), AIMessage(content="보냈어요"))
    async with open_checkpointer(min_size=1, max_size=2) as saver:
        try:
            graph, runner, store = setup_agent(sessions, model, executed, checkpointer=saver)
            first = await runner.start(graph, thread_id=thread, ctx=ALICE, inputs=INPUT)
            decided = await store.decide(first.approvals[0], "t-alice", "approved")

            restarted, runner2, _ = setup_agent(sessions, model, executed, checkpointer=saver)
            done = await runner2.resume(restarted, thread_id=thread, ctx=ALICE, decisions=decided.resume)
            assert (done.status, done.reply, executed) == ("completed", "보냈어요", ["send_mail"])
            assert [m.type for m in done.state["messages"]] == ["human", "ai", "tool", "ai"]
        finally:
            await saver.adelete_thread(thread)


@needs_db
async def test_wait_and_approval_deadline_expire_and_resume(sessions):
    """대기 칸은 시각이 되면, 승인 칸은 기한이 지나면(반려 갈래) 서버가 이어 간다. 대기는 사람이 결정할 수 없다."""
    from agents.workflow.compiler import EditorGraph, Parts, WorkflowConfig, compile_workflow

    def node(node_id, kind, **data):
        return {"id": node_id, "type": kind, "data": {"label": node_id, **data}}

    raw = {"inputs": [], "nodes": [
        node("s", "start"), node("w", "wait", mode="duration", minutes=0),
        node("ap", "approval", message="확인", timeout_hours=1),
        node("ok", "transform", assignments=[{"key": "v", "value": "ok"}]),
        node("no", "transform", assignments=[{"key": "v", "value": "no"}])],
        "edges": [{"source": "s", "target": "w"}, {"source": "w", "target": "ap"},
                  {"source": "ap", "target": "ok", "branch": "approved"},
                  {"source": "ap", "target": "no", "branch": "rejected"}]}
    config = WorkflowConfig(recursion_limit=50, max_subworkflow_depth=1, max_loop_items=1, sweep_seconds=1, schedule_seconds=1, mail_seconds=1, mail_overlap_seconds=1,
                        agent_timeout_seconds=30)
    graph = compile_workflow(EditorGraph.parse(raw), Parts(), config=config, checkpointer=InMemorySaver())
    store = DbApprovalStore(sessions)
    runner = Runner(store)

    first = await runner.start(graph, thread_id="wf-1", ctx=ALICE, inputs={"inputs": {}})
    [wait_id] = first.approvals
    with pytest.raises(ApprovalError, match="찾을 수 없습니다"):
        await store.decide(wait_id, "t-alice", "approved")  # 대기는 사람이 결정하지 않는다
    # 대기 시각은 앱 시계로 정하고 지났는지는 DB 시계로 본다. 두 시계가 몇 초 어긋날 수 있어 (서버의 sweep 처럼) 다시 본다
    for _ in range(20):
        if found := await store.expire_due():
            break
        await asyncio.sleep(0.5)
    [due] = found
    second = await runner.resume(graph, thread_id="wf-1", ctx=ALICE, decisions=due.resume)
    [approval_id] = second.approvals
    assert second.status == "waiting" and await store.expire_due() == []  # 기한(1시간) 전

    async with sessions() as s:
        kind, due_at = (await s.execute(text("SELECT kind, due_at FROM approval_request WHERE id = :i"),
                                        {"i": approval_id})).one()
        assert kind == "workflow_step" and due_at is not None
        await s.execute(text("UPDATE approval_request SET due_at = clock_timestamp() - interval '1 minute' WHERE id = :i"),
                        {"i": approval_id})
        await s.commit()
    [due] = await store.expire_due()
    assert list(due.resume.values()) == [{"outcome": "timeout"}]
    done = await runner.resume(graph, thread_id="wf-1", ctx=ALICE, decisions=due.resume)
    assert done.status == "completed" and "no" in done.state["values"] and "ok" not in done.state["values"]
    assert [row[2] for row in await approval_rows(sessions, "wf-1")] == ["timeout", "timeout"]
