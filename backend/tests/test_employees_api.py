"""직원 관리 API: 계정 추가·첫 비밀번호·고치기·부서장·퇴사 처리, 전사 문서 삭제와 알림, 템플릿 감사 기록, 공유 상세."""

from contextlib import AsyncExitStack
from hashlib import sha256
from secrets import token_urlsafe

from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select, update

from app.main import app
from app.services.auth import hash_password, principal_for
from db.engine import get_session
from db.models import (Agent, AgentShareRequest, AgentVersion, AuditLog, Dept, Doc, DocVersion, Notification, User,
                       UserRole)
from db.seed_department_policy import seed_department_policy
from db.seed_org import roster_login_ids, seed_org
from permission.contracts import Decision, ToolCall
from permission.store import build_permission_stores, load_permission_config
from tests.conftest import needs_db

PASSWORD = token_urlsafe(24)


async def _clients(stack, db_sessions, *logins):
    """시험용 비밀번호를 넣고 로그인한 클라이언트들. DB 는 시험이 끝나면 되돌린다."""
    async with db_sessions() as session:
        await seed_org(session)
        await session.execute(update(User).where(User.login_id.in_(logins)).values(
            password_hash=hash_password(PASSWORD), failed_login_count=0, locked_until=None, is_active=True))
        await session.commit()

    async def test_session():
        async with db_sessions() as session:
            yield session

    app.dependency_overrides[get_session] = test_session
    stack.callback(app.dependency_overrides.pop, get_session, None)
    clients = []
    for login in logins:
        client = await stack.enter_async_context(AsyncClient(transport=ASGITransport(app=app), base_url="https://test"))
        assert (await client.post("/api/auth/login", json={"login_id": login, "password": PASSWORD})).status_code == 200
        clients.append(client)
    return clients


async def _person(db_sessions, login: str) -> User:
    async with db_sessions() as session:
        return await session.scalar(select(User).where(User.login_id == login))


@needs_db
async def test_account_from_creation_to_leaving(db_sessions):
    async with AsyncExitStack() as stack:
        admin, member = await _clients(stack, db_sessions, "admin", "G1003")
        assert (await member.get("/api/admin/users")).status_code == 403
        depts = (await admin.get("/api/admin/departments")).json()
        login = f"T{token_urlsafe(6)}".replace("_", "x").replace("-", "x")
        new = {"login_id": login, "name": "시험직원", "dept_id": depts[0]["id"], "position": " ", "security_grade": 2}
        assert (await admin.post("/api/admin/users", json={**new, "login_id": "한글 사번"})).status_code == 422
        assert (await admin.post("/api/admin/users", json={**new, "dept_id": 10**9})).status_code == 422
        response = await admin.post("/api/admin/users", json=new)
        assert response.status_code == 201 and response.headers["cache-control"] == "no-store"
        made = response.json()
        user, url = made["user"], f"/api/admin/users/{made['user']['id']}"
        assert user["roles"] == ["member"] and user["position"] is None and user["has_password"] is False
        assert (await admin.post("/api/admin/users", json=new)).status_code == 409

        # 받은 코드로 첫 비밀번호를 정해야 들어온다
        guest = await stack.enter_async_context(AsyncClient(transport=ASGITransport(app=app), base_url="https://test"))
        signin = {"login_id": login, "password": PASSWORD}
        assert (await guest.post("/api/auth/login", json=signin)).status_code == 401
        assert (await guest.post("/api/auth/password-reset", json={"token": made["token"], "password": PASSWORD})).status_code == 204
        assert (await guest.post("/api/auth/login", json=signin)).status_code == 200

        assert (await admin.patch(url, json={"name": None})).status_code == 422
        changed = (await admin.patch(url, json={"dept_id": depts[1]["id"], "position": "대리", "is_admin": True})).json()
        assert (changed["dept_id"], changed["position"], changed["roles"]) == (depts[1]["id"], "대리", ["admin", "member"])
        assert login in {u["login_id"] for u in (await admin.get("/api/admin/users", params={"role": "admin", "limit": 200})).json()["items"]}

        # 퇴사: 세션이 바로 끊기고, 권한이 거둬지고, 목록에서는 '비활성' 에만 보인다
        left = (await admin.patch(url, json={"is_active": False})).json()
        assert left["is_active"] is False and left["roles"] == ["member"]
        assert (await guest.get("/api/auth/me")).status_code == 401
        assert (await guest.post("/api/auth/login", json=signin)).status_code == 401
        found = {status: (await admin.get("/api/admin/users", params={"q": login, "status": status})).json()["total_count"]
                 for status in ("active", "inactive", "all")}
        assert found == {"active": 0, "inactive": 1, "all": 1}
        assert (await admin.patch(url, json={"name": "바꿈"})).status_code == 409
        assert (await admin.patch(url, json={"is_active": True})).json()["roles"] == ["member"]  # 관리자 권한은 돌아오지 않는다

        async with db_sessions() as session:
            logs = list(await session.scalars(select(AuditLog).where(AuditLog.target_type == "user",
                                                                     AuditLog.target_id == user["id"]).order_by(AuditLog.id)))
        assert [log.event_type for log in logs] == ["user_created", "login_failed", "user_changed", "user_deactivated", "user_reactivated"]
        assert logs[2].context["changes"]["is_admin"] == [False, True]
        assert not any(made["token"] in str(log.context) for log in logs)


@needs_db
async def test_guards_and_department_head_handover(db_sessions):
    async with AsyncExitStack() as stack:
        (admin,) = await _clients(stack, db_sessions, "admin")
        me = (await admin.get("/api/auth/me")).json()["id"]
        for change in ({"is_admin": False}, {"is_active": False}, {"is_dept_head": True},
                       {"security_grade": 1 if (await _person(db_sessions, "admin")).security_grade != 1 else 2}):
            assert (await admin.patch(f"/api/admin/users/{me}", json=change)).status_code == 403

        old, new, asker = [await _person(db_sessions, login) for login in ("G1001", "G1002", "G1003")]
        async with db_sessions() as session:  # 전 부서장 앞으로 대기 중인 부서 공유 요청
            agent = Agent(owner_user_id=asker.id, name="시험 공유", draft_spec={"name": "시험 공유"})
            session.add(agent)
            await session.flush()
            session.add(AgentVersion(agent_id=agent.id, version_no=1, spec={"name": "시험 공유", "system_prompt": "제출한 지시문",
                                                                           "tools": [], "knowledge": [10**9]}))
            share = AgentShareRequest(agent_id=agent.id, requester_id=asker.id, approver_id=old.id, requested_scope="dept",
                                      version_no=1)
            session.add(share)
            # 예전 시드로 들어간 부서장은 '직원' 역할이 없다
            await session.execute(delete(UserRole).where(UserRole.user_id == old.id, UserRole.role == "member"))
            await seed_department_policy(session)
            await session.commit()
        other = next(d["id"] for d in (await admin.get("/api/admin/departments")).json() if d["id"] != old.dept_id)
        assert (await admin.patch(f"/api/admin/users/{old.id}", json={"dept_id": other})).status_code == 409
        assert "dept_head" in (await admin.patch(f"/api/admin/users/{new.id}", json={"is_dept_head": True})).json()["roles"]
        async with db_sessions() as session:
            assert (await session.get(Dept, new.dept_id)).head_user_id == new.id
            assert await session.get(UserRole, ("dept_head", old.id)) is None
            principal = await principal_for(session, await session.get(User, old.id))
        assert principal.roles == ("member",)  # 내려온 부서장도 직원이라 기본 도구를 쓴다
        call = ToolCall(call_id="c", tool_name="calculate", arguments={}, principal=principal, session_id="",
                        context={"tool": {"effect": "read", "domain": "계산"}, "agent": {"effects": None}})
        assert (await build_permission_stores(load_permission_config(), db_sessions).checker.check(call)).decision == Decision.ALLOW
        async with db_sessions() as session:
            assert (await session.get(AgentShareRequest, share.id)).approver_id == new.id
        detail = (await admin.get(f"/api/share-requests/{share.id}")).json()
        assert detail["submitted_spec"]["system_prompt"] == "제출한 지시문"
        assert detail["knowledge"] == [] and detail["missing_knowledge"] == 1

        before = (await admin.get(f"/api/admin/users/{new.id}")).json()["impact"]
        assert len(before["headed_departments"]) == 1
        assert (await admin.patch(f"/api/admin/users/{new.id}", json={"is_active": False})).status_code == 200
        async with db_sessions() as session:
            assert (await session.get(Dept, new.dept_id)).head_user_id is None
        assert (await admin.get(f"/api/admin/users/{new.id}")).json()["roles"] == ["member"]

        # 관리자로 지정했다가 풀어도 직원으로 남는다
        for on, roles in ((True, ["admin", "member"]), (False, ["member"])):
            assert (await admin.patch(f"/api/admin/users/{asker.id}", json={"is_admin": on})).json()["roles"] == roles


@needs_db
async def test_seed_gives_everyone_the_member_role(db_sessions):
    async with db_sessions() as session:
        await seed_org(session)
        people = dict((await session.execute(select(User.login_id, User.id).where(User.login_id.in_(roster_login_ids())))).all())
        members = set(await session.scalars(select(UserRole.user_id).where(UserRole.role == "member")))
    assert set(people.values()) <= members


@needs_db
async def test_company_document_delete_tells_agent_owners(db_sessions):
    async with AsyncExitStack() as stack:
        admin, member = await _clients(stack, db_sessions, "admin", "G1003")
        owner, title = await _person(db_sessions, "G1003"), f"시험 규정 {token_urlsafe(6)}"
        async with db_sessions() as session:
            docs = [Doc(owner_user_id=owner.id, owner_dept_id=owner.dept_id, title=f"{title} {scope}", category="내규",
                        security_grade=1, scope=scope) for scope in ("company", "dept")]
            session.add_all(docs)
            await session.flush()
            session.add_all(DocVersion(doc_id=doc.id, version=1, file_name="a.pdf", mime_type="application/pdf",
                                       storage_path="x/a.pdf", status="ready", sha256=sha256(doc.title.encode()).hexdigest())
                            for doc in docs)
            session.add_all([Agent(owner_user_id=owner.id, name="규정 도우미", draft_spec={"knowledge": [docs[0].id]}),
                             Agent(owner_user_id=owner.id, name="상관없는 에이전트", draft_spec={"knowledge": [docs[1].id]})])
            await session.commit()
        listed = (await admin.get("/api/admin/knowledge/documents", params={"q": title, "scope": "company"})).json()
        assert [d["id"] for d in listed["items"]] == [docs[0].id] and listed["total_count"] == 1
        # 상태별 개수는 고른 상태와 불러온 쪽에 상관없이 센다
        failed = (await admin.get("/api/admin/knowledge/documents", params={"q": title, "scope": "company", "status": "failed"})).json()
        assert not failed["items"] and failed["counts"] == [{"category": "내규", "enabled": True, "status": "ready", "count": 1}]
        url = f"/api/admin/knowledge/documents/{docs[0].id}"
        usage = (await admin.get(f"{url}/usage")).json()
        assert [(a["name"], a["owner"]["id"]) for a in usage["agents"]] == [("규정 도우미", owner.id)]
        assert (await member.delete(url)).status_code == 403
        assert (await admin.delete(f"/api/admin/knowledge/documents/{docs[1].id}")).status_code == 409
        picked = {"ids": [docs[0].id, docs[1].id]}  # 빌더가 고른 문서를 다시 확인한다
        assert {d["id"] for d in (await member.get("/api/knowledge/documents", params=picked)).json()} == {d.id for d in docs}
        assert (await admin.delete(url)).status_code == 204
        assert (await admin.get(url)).status_code == 404
        assert [d["id"] for d in (await member.get("/api/knowledge/documents", params=picked)).json()] == [docs[1].id]
        async with db_sessions() as session:
            assert await session.scalar(select(DocVersion.id).where(DocVersion.doc_id == docs[0].id)) is None
            (note,) = await session.scalars(select(Notification).where(
                Notification.user_id == owner.id, Notification.title.contains(title)))
            assert "규정 도우미" in note.body and "상관없는" not in note.body
            log = await session.scalar(select(AuditLog).where(AuditLog.event_type == "knowledge_deleted",
                                                              AuditLog.target_id == docs[0].id))
        assert log.context["name"] == docs[0].title and len(log.context["agent_ids"]) == 1


@needs_db
async def test_template_changes_are_audited(db_sessions):
    async with AsyncExitStack() as stack:
        (admin,) = await _clients(stack, db_sessions, "admin")
        body = {"name": "시험 템플릿", "spec": {"name": "시험 템플릿", "system_prompt": "답한다", "tools": []}, "enabled": False}
        made = (await admin.post("/api/admin/templates", json=body)).json()
        url = f"/api/admin/templates/{made['id']}"
        assert (await admin.put(url, json={**body, "enabled": True})).status_code == 200
        assert (await admin.delete(url)).status_code == 204
        async with db_sessions() as session:
            logs = list(await session.scalars(select(AuditLog).where(
                AuditLog.target_type == "agent_template", AuditLog.target_id == made["id"]).order_by(AuditLog.id)))
        assert [(log.event_type, log.context["enabled"]) for log in logs] == [
            ("template_created", False), ("template_changed", True), ("template_deleted", True)]
