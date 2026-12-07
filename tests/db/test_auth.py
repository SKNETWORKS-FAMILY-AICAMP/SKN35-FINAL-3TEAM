"""로그인 — 실제 DB (마이그레이션 0007 까지). DB 가 없으면 건너뜀.

AuthService 는 안에서 commit 하므로, 바깥 트랜잭션 하나 안에서 commit 을 savepoint 로 바꿔 돌리고
끝에 바깥 트랜잭션을 되돌린다 → DB 에 사용자·세션·감사 기록이 남지 않는다.
"""

from __future__ import annotations

import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from main import create_app
from services.auth import AuthService, AuthSettings, DbUserDirectory, LoginError, hash_password

ROOT = Path(__file__).resolve().parents[2]
PASSWORD = "test-pass-1234"


def _url() -> str | None:
    if os.environ.get("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8-sig").splitlines():
            if line.startswith("DATABASE_URL="):
                return line.split("=", 1)[1].strip() or None
    return None


class Clock:
    def __init__(self) -> None:
        self.t = datetime(2026, 11, 23, 9, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.t


@pytest_asyncio.fixture
async def env():
    url = _url()
    if not url:
        pytest.skip("DATABASE_URL 없음")
    engine = create_async_engine(url)
    try:
        async with engine.connect() as c:
            if not await c.scalar(text("SELECT to_regclass('login_session') IS NOT NULL")):
                pytest.skip("마이그레이션 0007 전 DB")
            await c.rollback()
            tx = await c.begin()

            @asynccontextmanager
            async def sessions():
                async with AsyncSession(bind=c, expire_on_commit=False,
                                        join_transaction_mode="create_savepoint") as s:
                    yield s

            tag = uuid.uuid4().hex[:8]
            dept = await c.scalar(text("INSERT INTO dept (name) VALUES (:n) RETURNING id"), {"n": f"테스트부서-{tag}"})

            async def add_user(login: str, roles=("member",), grade=2, password=PASSWORD, active=True) -> str:
                login = f"{login}-{tag}"
                uid = await c.scalar(text("""
                    INSERT INTO users (login_id, name, dept_id, position, security_grade, password_hash, is_active)
                    VALUES (:l, :n, :d, '사원', :g, :h, :a) RETURNING id"""),
                    {"l": login, "n": f"이름-{login}", "d": dept, "g": grade,
                     "h": hash_password(password) if password else None, "a": active})
                for r in roles:
                    await c.execute(text("INSERT INTO user_role (user_id, role) VALUES (:u, :r)"), {"u": uid, "r": r})
                return login

            clock = Clock()
            users = DbUserDirectory(sessions)
            auth = AuthService(sessions, users, AuthSettings(max_fails=3, lock_minutes=10, session_hours=12), now=clock)
            yield {"conn": c, "auth": auth, "add_user": add_user, "clock": clock, "dept": dept}
            await tx.rollback()
    except (OSError, DBAPIError) as e:
        pytest.skip(f"DB 에 붙을 수 없음: {type(e).__name__}")
    finally:
        await engine.dispose()


async def _audit(c, login: str) -> list[str]:
    rows = await c.execute(text("""
        SELECT a.event_type FROM audit_log a JOIN users u ON u.id = a.user_id
        WHERE u.login_id = :l ORDER BY a.id"""), {"l": login})
    return [r[0] for r in rows]


async def test_login_resolve_logout(env):
    auth, c = env["auth"], env["conn"]
    kim = await env["add_user"]("kim", grade=3)
    token, p = await auth.login(kim, PASSWORD, client_ip="10.0.0.5", user_agent="pytest")
    assert p.user_id == kim and p.roles == ("member",)
    assert p.attributes["dept_id"] == env["dept"] and p.attributes["security_grade"] == 3

    stored = await c.scalar(text("SELECT count(*) FROM login_session WHERE token_hash = :t"), {"t": token})
    assert stored == 0                               # 토큰 원문은 DB 에 없다 (해시만)
    assert (await auth.resolve(token)).user_id == kim

    await auth.logout(token)
    assert await auth.resolve(token) is None         # 로그아웃한 토큰은 못 쓴다
    assert await _audit(c, kim) == ["login", "logout"]


async def test_attribute_change_applies_on_next_request(env):
    auth, c = env["auth"], env["conn"]
    kim = await env["add_user"]("kim", grade=2)
    token, _ = await auth.login(kim, PASSWORD)
    await c.execute(text("UPDATE users SET security_grade = 4 WHERE login_id = :l"), {"l": kim})
    assert (await auth.resolve(token)).attributes["security_grade"] == 4


async def test_wrong_password_and_unknown_user_same_message(env):
    auth = env["auth"]
    kim = await env["add_user"]("kim")
    with pytest.raises(LoginError) as wrong:
        await auth.login(kim, "nope")
    with pytest.raises(LoginError) as unknown:
        await auth.login(f"ghost-{uuid.uuid4().hex[:6]}", "nope")
    assert str(wrong.value) == str(unknown.value) and wrong.value.status == unknown.value.status == 401


async def test_lock_after_repeated_failures_then_unlock(env):
    auth, c, clock = env["auth"], env["conn"], env["clock"]
    kim = await env["add_user"]("kim")
    for _ in range(2):
        with pytest.raises(LoginError):
            await auth.login(kim, "nope")
    with pytest.raises(LoginError) as locked:        # 3번째 실패 → 잠김
        await auth.login(kim, "nope")
    assert locked.value.status == 429
    with pytest.raises(LoginError) as still:         # 맞는 비밀번호라도 잠긴 동안 거부
        await auth.login(kim, PASSWORD)
    assert still.value.status == 429

    clock.t += timedelta(minutes=11)                 # 잠금 시간이 지나면 다시 된다
    token, _ = await auth.login(kim, PASSWORD)
    assert await auth.resolve(token) is not None
    fails = await c.scalar(text("SELECT failed_login_count FROM users WHERE login_id = :l"), {"l": kim})
    assert fails == 0
    assert (await _audit(c, kim)).count("login_failed") == 4


async def test_inactive_or_passwordless_user_cannot_login(env):
    auth = env["auth"]
    gone = await env["add_user"]("gone", active=False)
    sso = await env["add_user"]("sso", password=None)
    for login in (gone, sso):
        with pytest.raises(LoginError):
            await auth.login(login, PASSWORD)


async def test_deactivation_and_expiry_end_sessions(env):
    auth, c, clock = env["auth"], env["conn"], env["clock"]
    kim = await env["add_user"]("kim")
    lee = await env["add_user"]("lee")
    t_kim, _ = await auth.login(kim, PASSWORD)
    t_lee, _ = await auth.login(lee, PASSWORD)

    await c.execute(text("UPDATE users SET is_active = FALSE WHERE login_id = :l"), {"l": kim})
    assert await auth.resolve(t_kim) is None         # 정지되면 이미 로그인한 세션도 끊긴다

    clock.t += timedelta(hours=13)                   # 12시간 지나면 만료
    assert await auth.resolve(t_lee) is None


async def test_revoke_all(env):
    auth = env["auth"]
    kim = await env["add_user"]("kim")
    t1, _ = await auth.login(kim, PASSWORD)
    t2, _ = await auth.login(kim, PASSWORD)
    assert await auth.revoke_all(kim) == 2
    assert await auth.resolve(t1) is None and await auth.resolve(t2) is None


async def test_superior_lookup_from_db(env):
    auth = env["auth"]
    kim = await env["add_user"]("kim")
    head = await env["add_user"]("head", roles=("dept_head",))
    await auth.users.reload()
    assert auth.users.superior_of(auth.users.get(kim)).user_id == head


async def test_api_session_mode(env, tmp_path, monkeypatch):
    """API 로: 로그인 → 쿠키 → /api/me, X-User-Id 무시, 개발용 목록 막힘, 로그아웃 → 401."""
    from contracts.permission import Decision
    from permission import create_checker
    from permission.approval import FutureApprovalHandler
    from permission.audit import JsonlAuditLogger
    from routers import activity_logs, page_permissions, workflows
    from services.container import AppServices
    from tests.fakes import ScriptedLLM
    from tools.registry import SimpleToolRegistry

    auth = env["auth"]
    monkeypatch.setattr(page_permissions, "session_scope", auth._sessions)
    monkeypatch.setattr(activity_logs, "session_scope", auth._sessions)
    monkeypatch.setattr(workflows, "session_scope", auth._sessions)
    kim = await env["add_user"]("kim", grade=3)
    svc = AppServices(llm=ScriptedLLM([]), tools=SimpleToolRegistry([]), checker=create_checker(rules=[], default=Decision.DENY),
                      approvals=FutureApprovalHandler(5), audit=JsonlAuditLogger(tmp_path / "a.jsonl"),
                      users=auth.users, auth=auth)
    app = create_app(build=lambda: svc)
    app.state.services = svc
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/auth/mode")).json() == {"mode": "session"}
        assert (await client.get("/api/me", headers={"X-User-Id": "admin"})).status_code == 401  # 헤더로는 못 들어옴
        assert (await client.get("/api/dev/users")).status_code == 404
        assert (await client.get("/api/admin/members")).status_code == 401
        logs_path = "/api/admin/activity-logs"
        assert (await client.get(logs_path)).status_code == 401

        bad = await client.post("/api/auth/login", json={"login_id": kim, "password": "nope"})
        assert bad.status_code == 401

        ok = await client.post("/api/auth/login", json={"login_id": kim, "password": PASSWORD})
        assert ok.status_code == 200 and ok.json()["user_id"] == kim
        assert "user_pk" not in ok.json()["attributes"]
        cookie = ok.headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=lax" in cookie

        me = await client.get("/api/me")
        assert me.status_code == 200 and me.json()["attributes"]["security_grade"] == 3
        assert (await client.get("/api/admin/members")).status_code == 403
        assert (await client.get(logs_path)).status_code == 403
        member_path = f"/api/admin/members/{kim}"
        changes = {"dept_id": env["dept"], "position": "대리", "security_grade": 2}
        assert (await client.patch(member_path, json=changes)).status_code == 403
        assert (await client.get("/api/admin/departments")).status_code == 403
        member_cookie = client.cookies.get(auth.cookie_name)
        workflows_path = "/api/workflows"
        if not await env["conn"].scalar(text("SELECT to_regclass('private_workflow') IS NOT NULL")):
            from runpy import run_path
            from alembic.migration import MigrationContext
            from alembic.operations import Operations

            migration = run_path(str(ROOT / "alembic/versions/0019_private_workflows.py"))

            def upgrade_workflows(connection):
                with Operations.context(MigrationContext.configure(connection)):
                    migration["upgrade"]()

            await env["conn"].run_sync(upgrade_workflows)
        graph = {
            "nodes": [
                {"id": "1", "position": {"x": 28, "y": 120}, "data": {"kind": "start", "name": "시작", "variable": "input"}},
                {"id": "2", "position": {"x": 100, "y": 180}, "data": {"kind": "agent", "name": "요약", "systemPrompt": "요약하세요."}},
            ],
            "edges": [{"source": "1", "target": "2", "sourceHandle": "out", "targetHandle": "in"}],
        }
        saved_workflow = await client.post(workflows_path, json={"name": " 개인 초안 ", "graph": graph})
        assert saved_workflow.status_code == 201, saved_workflow.text
        saved_graph = saved_workflow.json()["graph"]
        workflow_path = f"{workflows_path}/{saved_workflow.json()['id']}"
        assert [item["name"] for item in (await client.get(workflows_path)).json()] == ["개인 초안"]
        assert (await client.get(workflow_path)).json()["graph"] == saved_graph
        updated_workflow = await client.put(workflow_path, json={"name": "수정 초안", "graph": graph, "version": 1})
        assert updated_workflow.status_code == 200 and updated_workflow.json()["version"] == 2
        assert (await client.put(workflow_path, json={"name": "오래된 편집", "graph": graph, "version": 1})).status_code == 409
        invalid = {**graph, "edges": [{"source": "1", "target": "5", "sourceHandle": "out", "targetHandle": "in"}]}
        assert (await client.post(workflows_path, json={"name": "끊긴 연결", "graph": invalid})).status_code == 422
        override_path = f"{member_path}/permissions"
        assert (await client.get(override_path)).status_code == 403
        assert (await client.put(f"{override_path}/shares.received", json={"mode": "allow"})).status_code == 403

        admin = await env["add_user"]("admin", roles=("admin",))
        assert (await client.post("/api/auth/login", json={"login_id": admin, "password": PASSWORD})).status_code == 200
        assert (await client.get(workflows_path)).json() == []
        assert (await client.get(workflow_path)).status_code == 404
        assert (await client.put(workflow_path, json={"name": "다른 사람의 초안", "graph": graph, "version": 2})).status_code == 404
        members = await client.get("/api/admin/members")
        assert members.status_code == 200
        by_id = {member["user_id"]: member for member in members.json()}
        assert by_id[kim]["security_grade"] == 3
        assert by_id[kim]["dept_id"] == env["dept"]
        assert by_id[kim]["dept_name"].startswith("테스트부서-")
        assert by_id[kim]["dept_ids"] == [env["dept"]]
        assert by_id[kim]["dept_names"] == [by_id[kim]["dept_name"]]

        dept_name = f"이동부서-{uuid.uuid4().hex[:8]}"
        dept_id = await env["conn"].scalar(text("INSERT INTO dept (name) VALUES (:name) RETURNING id"), {"name": dept_name})
        departments = await client.get("/api/admin/departments")
        assert departments.status_code == 200 and {"dept_id": dept_id, "dept_name": dept_name} in departments.json()
        assert (await client.patch(member_path, json={**changes, "security_grade": 6})).status_code == 422
        assert (await client.patch(member_path, json={**changes, "dept_id": 2**63 - 1})).status_code == 422
        saved = await client.patch(member_path, json={**changes, "dept_id": dept_id, "position": " 대리 "})
        assert saved.status_code == 200
        assert saved.json() == {**by_id[kim], **changes, "dept_id": dept_id, "dept_name": dept_name,
                                "dept_ids": [dept_id], "dept_names": [dept_name]}
        assert auth.users.get(kim).attributes["dept_id"] == dept_id
        multi = await client.patch(member_path, json={"dept_ids": [env["dept"], dept_id]})
        assert multi.status_code == 200
        assert multi.json()["dept_ids"] == [dept_id, env["dept"]]
        assert multi.json()["dept_names"] == [dept_name, by_id[kim]["dept_name"]]
        assert (await client.patch(member_path, json={"dept_ids": []})).status_code == 422
        assert (await client.patch(member_path, json={"dept_ids": [dept_id, 2**63 - 1]})).status_code == 422
        partial = await client.patch(member_path, json={"position": "과장"})
        assert partial.status_code == 200 and partial.json() == {**multi.json(), "position": "과장"}
        assert (await client.patch(member_path, json={})).status_code == 422
        session_id = await env["conn"].scalar(text("""
            INSERT INTO chat_session (user_id) SELECT id FROM users WHERE login_id = :login_id RETURNING id
        """), {"login_id": kim})
        await env["conn"].execute(text("""
            INSERT INTO agent_run (session_id, stop_reason, started_at)
            VALUES (:session_id, 'completed', TIMESTAMPTZ '2026-11-25 15:00:00+00')
        """), {"session_id": session_id})
        old_dept_logs = await client.get(logs_path, params={"dept_id": env["dept"], "user_id": kim})
        assert old_dept_logs.status_code == 200
        assert {row["event"] for row in old_dept_logs.json()["items"]} == {"login", "login_failed"}
        filters = {"dept_id": dept_id, "user_id": kim, "start": "2026-11-26", "end": "2026-11-26"}
        chat_logs = await client.get(logs_path, params=filters)
        assert chat_logs.status_code == 200
        assert [row["event"] for row in chat_logs.json()["items"]] == ["chat_run"]
        assert (await client.get(logs_path, params={**filters, "user_id": admin})).json()["items"] == []
        assert (await client.get(logs_path, params={**filters, "end": "2026-11-25"})).status_code == 422
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                     cookies={auth.cookie_name: member_cookie}) as member_client:
            updated = (await member_client.get("/api/me")).json()
            assert updated["attributes"]["security_grade"] == 2
            assert updated["attributes"]["dept_id"] == dept_id
            assert updated["attributes"]["position"] == "과장"
            assert updated["roles"] == ["member"]
            # Set explicit fixture defaults in the rollback transaction, independent of the local workspace's choices.
            for key, grades in {"shares": [2], "shares.received": [], "shares.approve": [], "chat": [2]}.items():
                assert (await client.put(f"/api/admin/page-permissions/{key}", json={"grades": grades})).status_code == 200
            panel = (await client.get(override_path)).json()
            assert panel["permissions"]["shares.received"] == {
                "default_allowed": False, "mode": "inherit", "allowed": False,
            }
            assert (await client.put(f"{override_path}/shares.approve", json={"mode": "allow"})).status_code == 200
            assert not (await member_client.get("/api/page-permissions")).json()["shares.approve"]
            assert (await client.put(f"{override_path}/shares.received", json={"mode": "allow"})).status_code == 200
            assert (await member_client.get("/api/page-permissions")).json()["shares.approve"]
            assert (await client.put(f"{override_path}/chat", json={"mode": "deny"})).status_code == 200
            assert (await member_client.get("/api/chat/sessions")).status_code == 403
            assert (await client.put(f"{override_path}/chat", json={"mode": "inherit"})).status_code == 200
            assert (await member_client.get("/api/chat/sessions")).status_code == 200
            assert (await client.put(f"/api/admin/members/{admin}/permissions/chat", json={"mode": "deny"})).status_code == 403

        assert (await client.post("/api/auth/logout")).status_code == 204
        assert (await client.get("/api/me")).status_code == 401
