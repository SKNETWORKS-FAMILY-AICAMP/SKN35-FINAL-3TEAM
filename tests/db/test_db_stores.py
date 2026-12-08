"""DB 저장소 (STORE=db) — 실제 DB, 마이그레이션 0018 필요. DB 가 없으면 건너뜀.

저장소는 안에서 commit 하므로 바깥 트랜잭션 하나 안에서 commit 을 savepoint 로 돌리고 끝에 되돌린다
(DB 에 테스트 데이터가 남지 않는다). "서버를 다시 켠 것" 은 저장소 객체를 새로 만들어 확인한다.
"""

from __future__ import annotations

import os
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from contracts.harness import Denial, LLMToolCall, Message
from contracts.permission import Decision, PolicyRule, Principal
from services.db_stores import REMOVED_AGENT, DbAgentStore, DbSessionStore, DbShareRequestStore, UnknownUser

ROOT = Path(__file__).resolve().parents[2]


def _url() -> str | None:
    if os.environ.get("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8-sig").splitlines():
            if line.startswith("DATABASE_URL="):
                return line.split("=", 1)[1].strip() or None
    return None


@pytest_asyncio.fixture
async def db():
    url = _url()
    if not url:
        pytest.skip("DATABASE_URL 없음")
    engine = create_async_engine(url)
    try:
        async with engine.connect() as c:
            if not await c.scalar(text("""
                SELECT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = to_regclass('audit_log')
                               AND conname = 'audit_log_event_type_check'
                               AND pg_get_constraintdef(oid) LIKE '%agent_create%')
            """)):
                pytest.skip("마이그레이션 0018 전 DB")
            await c.rollback()
            tx = await c.begin()

            @asynccontextmanager
            async def sessions():
                async with AsyncSession(bind=c, expire_on_commit=False,
                                        join_transaction_mode="create_savepoint") as s:
                    yield s

            tag = uuid.uuid4().hex[:6]
            dept = await c.scalar(text("INSERT INTO dept (name) VALUES (:n) RETURNING id"), {"n": f"부서-{tag}"})
            other = await c.scalar(text("INSERT INTO dept (name) VALUES (:n) RETURNING id"), {"n": f"다른-{tag}"})
            people: dict[str, Principal] = {}

            async def person(name: str, role: str, dept_id: int) -> Principal:
                login = f"{name}-{tag}"
                grade = {"member": 2, "dept_head": 3, "admin": 5}[role]
                uid = await c.scalar(text("INSERT INTO users (login_id, name, dept_id, security_grade) "
                                          "VALUES (:l, :l, :d, :g) RETURNING id"), {"l": login, "d": dept_id, "g": grade})
                await c.execute(text("INSERT INTO user_role (user_id, role) VALUES (:u, :r)"), {"u": uid, "r": role})
                people[name] = Principal(login, (role,), {"dept_id": dept_id, "security_grade": grade})
                return people[name]

            await person("kim", "member", dept)
            await person("lee", "dept_head", dept)
            await person("park", "member", other)
            await person("boss", "admin", other)
            yield {"sessions": sessions, "conn": c, "p": people}
            await tx.rollback()
    except (OSError, DBAPIError) as e:
        pytest.skip(f"DB 에 붙을 수 없음: {type(e).__name__}")
    finally:
        await engine.dispose()


async def test_agent_crud_and_visibility(db):
    agents, p = DbAgentStore(db["sessions"]), db["p"]
    a = await agents.create(p["kim"], name="규정 도우미", system_prompt="규정을 찾는다", tools=("search_doc", "today"),
                            description="설명")
    assert a.agent_id.isdigit() and a.owner_user_id == p["kim"].user_id and a.scope == "personal"
    assert set(a.tools) == {"search_doc", "today"}

    a = await agents.update(a, tools=("today",), name="새 이름")
    again = await DbAgentStore(db["sessions"]).get(a.agent_id)          # 서버를 다시 켠 것처럼 새 저장소로
    assert again.name == "새 이름" and again.tools == ("today",)

    assert a.agent_id not in [x.agent_id for x in await agents.visible_to(p["lee"])]  # 부서장 목록엔 부서원 개인 것이 없고
    assert a.agent_id in [x.agent_id for x in await agents.managed_by(p["lee"])]       # 부서 에이전트 관리에는 있다
    assert a.agent_id not in [x.agent_id for x in await agents.managed_by(p["park"])]
    a = await agents.update(a, scope="dept")
    assert a.agent_id in [x.agent_id for x in await agents.visible_to(p["lee"])]   # 부서 공유가 되면 같은 부서 부서장이 봄
    assert a.agent_id not in [x.agent_id for x in await agents.managed_by(p["lee"])]  # 그때는 부서 에이전트 관리에서 빠진다
    assert a.agent_id not in [x.agent_id for x in await agents.visible_to(p["park"])]  # 다른 부서 팀원

    a = await agents.update(a, status="disabled", disabled_by=p["lee"].user_id)
    assert (await agents.get(a.agent_id)).disabled_by == p["lee"].user_id
    assert await agents.get("없는-id") is None and await agents.get("999999999") is None


async def test_tool_access_persists_across_store_instances(db):
    from services.tool_access import DbToolAccess, ToolAccess

    name = "test-tool-" + uuid.uuid4().hex
    store = DbToolAccess(db["sessions"])
    assert await store.get(name) == ToolAccess()
    await store.save(name, ToolAccess(enabled=False))
    fresh = DbToolAccess(db["sessions"])
    assert await fresh.get(name) == ToolAccess(enabled=False)
    await fresh.save(name, ToolAccess(enabled=True))
    assert (await fresh.all())[name] == ToolAccess(enabled=True)


async def test_workflow_save_updates_agent_identity_and_releases(db, monkeypatch):
    from types import SimpleNamespace
    from db import engine
    from routers import agents as agents_router, workflows
    from tools.registry import SimpleToolRegistry

    monkeypatch.setattr(workflows, "session_scope", db["sessions"])
    monkeypatch.setattr(engine, "session_scope", db["sessions"])
    member = db["p"]["kim"]
    owner = await db["conn"].scalar(text("SELECT id FROM users WHERE login_id = :id"), {"id": member.user_id})
    agents = DbAgentStore(db["sessions"])
    svc = SimpleNamespace(agents=agents, tools=SimpleToolRegistry([]), share_requests=DbShareRequestStore(db["sessions"]))
    original = await agents.create(member, name="원본", system_prompt="요약")
    graph = {
        "nodes": [{"id": str(i), "position": {"x": i * 100, "y": 0}, "data": {"kind": kind, "name": kind}}
                  for i, kind in enumerate(("start", "agent", "agent", "end"), 1)],
        "edges": [{"source": str(i), "target": str(i + 1), "sourceHandle": "out", "targetHandle": "in"}
                  for i in range(1, 4)],
    }
    request = workflows.AgentWorkflowIn.model_validate({"name": "수정본", "description": "수정한 설명", "graph": graph})
    saved = await workflows._save_agent_workflow(request, owner, svc, int(original.agent_id))
    assert saved["agent_id"] == original.agent_id
    updated = await agents.get(original.agent_id)
    assert updated.name == "수정본"
    assert updated.description == "수정한 설명"
    assert (await agents_router.to_out(updated, member, svc)).is_workflow
    fresh = await workflows._save_agent_workflow(request, owner, svc, None)
    assert fresh["agent_id"] != original.agent_id
    assert (await agents.get(fresh["agent_id"])).workflow_id != updated.workflow_id


async def test_copy_workflow_uses_latest_release_and_separate_identity(db):
    import json
    from db.models import PrivateWorkflow, PrivateWorkflowRelease
    from sqlalchemy import select

    users = db["p"]
    sessions = db["sessions"]
    agents = DbAgentStore(sessions)
    source = await agents.create(users["kim"], name="공유 워크플로", system_prompt="요약", tools=("today",))
    async with sessions() as session:
        owner = await session.scalar(text("SELECT id FROM users WHERE login_id = :login"),
                                     {"login": users["kim"].user_id})
        workflow = PrivateWorkflow(owner_user_id=owner, name="원본", graph={"draft": True})
        session.add(workflow)
        await session.flush()
        workflow_id = workflow.id
        session.add_all([
            PrivateWorkflowRelease(workflow_id=workflow_id, release_no=1, name="이전 게시본", graph={"nodes": []}),
            PrivateWorkflowRelease(workflow_id=workflow_id, release_no=2, name="최신 게시본", graph={"nodes": [{"id": "1"}]}),
        ])
        await session.commit()
    source = await agents.update(source, scope="company", workflow_id=workflow_id)

    duplicate = await agents.copy(users["park"], source.agent_id, "내 수정본")
    assert duplicate.agent_id != source.agent_id and duplicate.workflow_id != source.workflow_id
    assert duplicate.scope == "personal" and duplicate.owner_user_id == users["park"].user_id
    assert duplicate.tools == ("today",)
    own = await agents.copy(users["kim"], source.agent_id, None)
    assert own.workflow_id not in {source.workflow_id, duplicate.workflow_id}
    async with sessions() as session:
        original = await session.get(PrivateWorkflow, workflow_id)
        copy_workflow = await session.get(PrivateWorkflow, uuid.UUID(duplicate.workflow_id))
        releases = (await session.scalars(select(PrivateWorkflowRelease).where(
            PrivateWorkflowRelease.workflow_id == copy_workflow.id))).all()
        assert original.graph == {"draft": True}
        assert copy_workflow.version == 1 and copy_workflow.graph == {"nodes": [{"id": "1"}]}
        assert [(r.release_no, r.graph) for r in releases] == [(1, copy_workflow.graph)]
        copied_from = await session.scalar(text("""
            SELECT arguments FROM audit_log WHERE event_type = 'agent_create' AND target_id = :id
        """), {"id": int(duplicate.agent_id)})
        if isinstance(copied_from, str):
            copied_from = json.loads(copied_from)
        assert copied_from["source"] == "copy" and copied_from["source_agent_id"] == int(source.agent_id)


async def _ready_doc(c, owner_login: str, *, scope="company", grade=1, domain=None) -> int:
    """현재 버전이 ready 인 가상 문서 하나 (doc + doc_version)."""
    uid, dept = (await c.execute(text("SELECT id, dept_id FROM users WHERE login_id = :l"), {"l": owner_login})).one()
    doc_id = await c.scalar(text(
        "INSERT INTO doc (owner_user_id, owner_dept_id, title, category, scope, security_grade, domain) "
        "VALUES (:u, :d, :t, '내규', :s, :g, :m) RETURNING id"),
        {"u": uid, "d": dept, "t": f"가상 문서 {uuid.uuid4().hex[:6]}", "s": scope, "g": grade, "m": domain})
    await c.execute(text(
        "INSERT INTO doc_version (doc_id, version, is_current, status, file_name, mime_type, storage_path, sha256) "
        "VALUES (:d, 1, true, 'ready', '가상.hwpx', 'application/hwp+zip', 'docs/가상.hwpx', :h)"),
        {"d": doc_id, "h": "0" * 64})
    return doc_id


async def test_agent_doc_pins_and_catalog(db):
    """문서 고정(agent_knowledge) 저장·복사, 고정할 수 있는 문서 목록 (마이그레이션 0024)."""
    from knowledge.catalog import DbDocCatalog

    c, p = db["conn"], db["p"]
    if not await c.scalar(text("SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                               "WHERE table_name = 'doc' AND column_name = 'domain')")):
        pytest.skip("마이그레이션 0024 전 DB")
    public = await _ready_doc(c, p["kim"].user_id)
    loan_only = await _ready_doc(c, p["kim"].user_id, scope="job", grade=2, domain="여신")
    secret = await _ready_doc(c, p["kim"].user_id, grade=4)
    agents = DbAgentStore(db["sessions"])
    a = await agents.create(p["kim"], name="여신 도우미", system_prompt="x", doc_ids=(str(loan_only), str(public)))
    assert (await DbAgentStore(db["sessions"]).get(a.agent_id)).doc_ids == tuple(sorted((str(public), str(loan_only)), key=int))
    a = await agents.update(a, doc_ids=(str(public),), scope="company")
    assert (await agents.get(a.agent_id)).doc_ids == (str(public),)
    copied = await agents.copy(p["park"], a.agent_id, None)
    assert copied.doc_ids == (str(public),)
    assert (await agents.update(a, doc_ids=())).doc_ids == ()

    catalog = DbDocCatalog(db["sessions"])
    ids = [str(public), str(loan_only), str(secret)]
    loan = Principal("x", ("member",), {"dept_id": None, "security_grade": 2, "job": "여신"})
    deposit = Principal("y", ("member",), {"dept_id": None, "security_grade": 2, "job": "수신"})
    assert {d["doc_id"] for d in await catalog.readable(loan, ids)} == {str(public), str(loan_only)}
    assert {d["doc_id"] for d in await catalog.readable(deposit, ids)} == {str(public)}  # 직무 한정 문서는 안 보임
    assert await catalog.grades(ids) == {str(public): 1, str(loan_only): 2, str(secret): 4}


async def test_share_request_flow(db, monkeypatch):
    agents, requests, p = DbAgentStore(db["sessions"]), DbShareRequestStore(db["sessions"]), db["p"]
    a = await agents.create(p["kim"], name="공유할 것", system_prompt="x")
    r = await requests.create(a, p["kim"], p["lee"].user_id, "dept", "같이 쓰고 싶어요")
    assert r.status == "pending" and r.approver_id == p["lee"].user_id
    assert (await requests.pending_for_agent(a.agent_id)).request_id == r.request_id
    assert [x.request_id for x in await requests.visible_to(p["lee"])] == [r.request_id]
    assert await requests.visible_to(p["park"]) == []

    r = await requests.decide(r, p["lee"], approved=True, comment="좋아요")
    fresh = await DbShareRequestStore(db["sessions"]).get(r.request_id)
    assert (fresh.status, fresh.decided_by, fresh.decision_comment) == ("approved", p["lee"].user_id, "좋아요")
    assert fresh.decided_at is not None
    assert await requests.pending_for_agent(a.agent_id) is None

    company = await requests.create(a, p["kim"], p["lee"].user_id, "company", "")
    await requests.decide(company, p["lee"], approved=False)
    await requests.decide(company, p["lee"], approved=False)
    await agents.update(a, name="삭제할 때 이름")
    await agents.delete(a.agent_id, actor=p["kim"])

    from routers import activity_logs

    monkeypatch.setattr(activity_logs, "session_scope", db["sessions"])
    owner_logs = await activity_logs.list_activity(user_id=p["kim"].user_id)
    approver_logs = await activity_logs.list_activity(user_id=p["lee"].user_id)
    assert {(row.event, row.target, row.scope, row.result) for row in owner_logs.items} == {
        ("agent_create", "공유할 것", None, "success"),
        ("agent_share", "공유할 것", "dept", "requested"),
        ("agent_share", "공유할 것", "company", "requested"),
        ("agent_delete", "삭제할 때 이름", None, "success"),
    }
    assert sorted((row.scope, row.result) for row in approver_logs.items) == [
        ("company", "rejected"), ("dept", "approved"),
    ]


async def test_chat_history_survives_restart(db):
    store, p = DbSessionStore(db["sessions"]), db["p"]
    chat = await store.create(p["kim"].user_id)
    turn = [
        Message("user", "3 더하기 4\n두 번째 줄"),
        Message("assistant", "", tool_calls=(LLMToolCall("c1", "add", {"a": 3, "b": 4}),)),
        Message("tool", "7", tool_call_id="c1"),
        Message("assistant", "7입니다"),
    ]
    await store.record_turn(chat, str(uuid.uuid4()), "completed", 2, turn)

    reopened = await DbSessionStore(db["sessions"]).get_owned(chat.session_id, p["kim"].user_id)
    assert reopened.messages == turn
    assert await DbSessionStore(db["sessions"]).get_owned(chat.session_id, p["park"].user_id) is None  # 남의 대화
    assert await store.get_owned("not-a-uuid", p["kim"].user_id) is None

    c = db["conn"]
    title = await c.scalar(text("SELECT title FROM chat_session WHERE id = :i"), {"i": uuid.UUID(chat.session_id)})
    assert title == "3 더하기 4"
    row = (await c.execute(text("SELECT ok, result_content FROM tool_call WHERE call_id = 'c1'"))).first()
    assert tuple(row) == (True, "7")
    run = (await c.execute(text("SELECT llm_calls, stop_reason FROM agent_run WHERE session_id = :i"),
                           {"i": uuid.UUID(chat.session_id)})).first()
    assert tuple(run) == (2, "completed")

    # 권한 거부로 멈춘 두 번째 질문: 거부 내용이 저장되고 다시 열면 몇 번째 질문인지까지 맞다
    denied = Denial("d1", "send_mail", "rejected", "사용자가 거절했습니다", "메일 발송")
    second = [Message("user", "메일 보내 줘"), Message("assistant", "메일은 보내지 않았습니다")]
    chat.messages = [*turn, *second]   # 실제로는 services/chat.py 가 기록 전에 session.messages 를 갱신한다
    await store.record_turn(chat, str(uuid.uuid4()), "denied", 1, second, denial=denied)
    assert chat.denials == {1: denied}
    assert (await DbSessionStore(db["sessions"]).get_owned(chat.session_id, p["kim"].user_id)).denials == {1: denied}

    # 다른 대화에서 같은 call_id 가 와도 저장되고, 다시 읽으면 짝이 맞는다
    other = await store.create(p["kim"].user_id)
    await store.record_turn(other, str(uuid.uuid4()), "completed", 2, turn)
    back = await DbSessionStore(db["sessions"]).get_owned(other.session_id, p["kim"].user_id)
    assert back.messages[1].tool_calls[0].call_id == back.messages[2].tool_call_id != "c1"


async def test_deleted_agent_session_is_not_default_agent(db):
    """에이전트를 지워도 그 대화가 '기본 에이전트(모든 툴)' 로 바뀌면 안 된다."""
    agents, store, p = DbAgentStore(db["sessions"]), DbSessionStore(db["sessions"]), db["p"]
    a = await agents.create(p["kim"], name="잠깐", system_prompt="x")
    chat = await store.create(p["kim"].user_id, a.agent_id)
    await agents.delete(a.agent_id)
    reopened = await DbSessionStore(db["sessions"]).get_owned(chat.session_id, p["kim"].user_id)
    assert reopened.agent_id == REMOVED_AGENT and await agents.get(REMOVED_AGENT) is None


async def test_unknown_user_is_clear_error(db):
    with pytest.raises(UnknownUser):
        await DbAgentStore(db["sessions"]).create(Principal("nobody-xyz"), name="x", system_prompt="y")


async def test_api_with_db_stores(db, tmp_path):
    """API 로 에이전트 만들기 → 공유 요청·승인 → 그 에이전트로 채팅 → 새 저장소(재시작)로 기록 읽기."""
    from main import create_app
    from permission import create_checker
    from permission.approval import FutureApprovalHandler
    from permission.audit import JsonlAuditLogger
    from services.container import AppServices
    from services.users import UserDirectory
    from tests.fakes import ScriptedLLM
    from tools.arithmetic import arithmetic_tools
    from tools.registry import SimpleToolRegistry

    p = db["p"]
    llm = ScriptedLLM([{"tool_calls": [{"id": "x1", "name": "add", "arguments": {"a": 1, "b": 2}}]},
                       {"content": "3입니다"}])
    svc = AppServices(
        llm=llm, tools=SimpleToolRegistry(arithmetic_tools()),
        checker=create_checker(rules=[PolicyRule("math", "add", Decision.ALLOW)], default=Decision.DENY),
        approvals=FutureApprovalHandler(5), audit=JsonlAuditLogger(tmp_path / "a.jsonl"),
        users=UserDirectory({x.user_id: x for x in p.values()}),
        agents=DbAgentStore(db["sessions"]), share_requests=DbShareRequestStore(db["sessions"]),
        sessions=DbSessionStore(db["sessions"]),
    )
    app = create_app(build=lambda: svc)
    app.state.services = svc
    kim, lee = {"X-User-Id": p["kim"].user_id}, {"X-User-Id": p["lee"].user_id}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        made = await client.post("/api/agents", headers=kim,
                                 json={"name": "계산", "system_prompt": "계산한다", "tools": ["add"]})
        assert made.status_code == 201, made.text
        agent_id = made.json()["agent_id"]

        req = await client.post(f"/api/agents/{agent_id}/share-requests", headers=kim, json={"scope": "dept"})
        assert req.status_code == 201 and req.json()["approver_id"] == p["lee"].user_id
        ok = await client.post(f"/api/share-requests/{req.json()['request_id']}/approve", headers=lee,
                               json={"comment": "승인"})
        assert ok.status_code == 200, ok.text
        assert ok.json()["status"] == "approved"
        assert (await client.get(f"/api/agents/{agent_id}", headers=lee)).json()["scope"] == "dept"

        chat = await client.post("/api/chat/messages", headers=kim, json={"content": "1+2", "agent_id": agent_id})
        assert chat.status_code == 200 and chat.json()["message"] == "3입니다"
        session_id = chat.json()["session_id"]

    svc.sessions = DbSessionStore(db["sessions"])   # 서버 재시작: 메모리 캐시 없이 DB 에서 읽는다
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        history = (await client.get(f"/api/chat/sessions/{session_id}/messages", headers=kim)).json()
        assert [m["role"] for m in history] == ["user", "assistant", "tool", "assistant"]
        assert history[-1]["content"] == "3입니다"
        assert (await client.get(f"/api/chat/sessions/{session_id}/messages", headers=lee)).status_code == 404

        # 최근 대화 목록과 다시 열기 (화면 왼쪽 목록)
        listed = (await client.get("/api/chat/sessions", headers=kim)).json()
        assert [(x["session_id"], x["title"], x["agent_id"]) for x in listed] == [(session_id, "1+2", agent_id)]
        assert listed[0]["updated_at"]
        assert (await client.get("/api/chat/sessions", headers=lee)).json() == []
        turns = (await client.get(f"/api/chat/sessions/{session_id}/turns", headers=kim)).json()
        assert [(t["question"], t["message"]) for t in turns] == [("1+2", "3입니다")]
        assert [(e["tool_name"], e["result"], e["ok"]) for e in turns[0]["tool_events"]] == [("add", "3", True)]


async def test_delete_session_keeps_outputs_and_alerts(db):
    """대화를 지우면 메시지·도구 호출은 같이 지워지고, 그 대화로 만든 문서·알림은 대화 연결만 끊겨 남는다."""
    store, p, c = DbSessionStore(db["sessions"]), db["p"], db["conn"]
    chat = await store.create(p["kim"].user_id)
    run = str(uuid.uuid4())
    await store.record_turn(chat, run, "completed", 1, [Message("user", "정리표 만들어 줘"), Message("assistant", "만들었습니다")])
    sid = uuid.UUID(chat.session_id)
    uid = await c.scalar(text("SELECT id FROM users WHERE login_id = :l"), {"l": p["kim"].user_id})
    out = await c.scalar(text("""INSERT INTO output_file (owner_user_id, session_id, run_id, title, file_name, mime_type,
        storage_path, sha256, public_id, kind) VALUES (:u, :s, :r, '정리표', 'a.json', 'application/json', 'outputs/a.json',
        :h, :p, 'form') RETURNING id"""), {"u": uid, "s": sid, "r": uuid.UUID(run), "h": "0" * 64, "p": uuid.uuid4().hex})

    assert not await store.delete_owned(chat.session_id, p["park"].user_id)   # 남의 대화
    assert not await store.delete_owned("not-a-uuid", p["kim"].user_id)
    assert await store.delete_owned(chat.session_id, p["kim"].user_id)
    assert await c.scalar(text("SELECT count(*) FROM chat_session WHERE id = :i"), {"i": sid}) == 0
    assert await c.scalar(text("SELECT count(*) FROM message WHERE session_id = :i"), {"i": sid}) == 0
    row = (await c.execute(text("SELECT session_id, run_id FROM output_file WHERE id = :i"), {"i": out})).first()
    assert tuple(row) == (None, None)   # 문서는 남고 대화 연결만 끊김
    assert await DbSessionStore(db["sessions"]).get_owned(chat.session_id, p["kim"].user_id) is None
