"""내 비밀번호 바꾸기: 지금 비밀번호 확인, 다른 기기 로그아웃, 여러 번 틀리면 잠금, 감사 기록."""

from contextlib import AsyncExitStack
from secrets import token_urlsafe

from sqlalchemy import func, select

from app.settings import settings
from db.models import AuditLog
from tests.conftest import needs_db
from tests.test_employees_api import PASSWORD, _clients, _person

URL = "/api/auth/password"


@needs_db
async def test_change_my_password(db_sessions):
    async with AsyncExitStack() as stack:
        here, other = await _clients(stack, db_sessions, "G1002", "G1002")
        user = await _person(db_sessions, "G1002")
        fresh = token_urlsafe(24)

        assert (await here.post(URL, json={"current_password": PASSWORD, "new_password": "short"})).status_code == 422
        assert (await here.post(URL, json={"current_password": PASSWORD, "new_password": PASSWORD})).status_code == 400
        assert (await here.post(URL, json={"current_password": "wrong", "new_password": fresh})).status_code == 400
        assert (await other.get("/api/auth/me")).status_code == 200  # 실패하면 아무 세션도 끊기지 않는다

        assert (await here.post(URL, json={"current_password": PASSWORD, "new_password": fresh})).status_code == 204
        assert (await here.get("/api/auth/me")).status_code == 200  # 바꾼 기기는 그대로
        assert (await other.get("/api/auth/me")).status_code == 401  # 다른 기기는 로그아웃
        assert (await other.post(URL, json={"current_password": fresh, "new_password": PASSWORD})).status_code == 401
        assert (await other.post("/api/auth/login", json={"login_id": "G1002", "password": PASSWORD})).status_code == 401
        assert (await other.post("/api/auth/login", json={"login_id": "G1002", "password": fresh})).status_code == 200
        async with db_sessions() as session:
            assert await session.scalar(select(func.count()).select_from(AuditLog).where(
                AuditLog.event_type == "password_changed", AuditLog.target_id == user.id)) >= 1
            [failed] = (await session.scalars(select(AuditLog).where(  # 옛 비밀번호로 로그인한 것
                AuditLog.event_type == "login_failed", AuditLog.user_id == user.id))).all()
            assert failed.context == {"failures": 1, "locked": False}

        # 계속 틀리면 로그인과 같은 한도로 잠기고, 그동안은 맞는 비밀번호로도 바꾸지 못한다
        for _ in range(settings().auth.max_failed_logins):
            assert (await here.post(URL, json={"current_password": "wrong", "new_password": PASSWORD})).status_code == 400
        assert (await here.post(URL, json={"current_password": fresh, "new_password": PASSWORD})).status_code == 429
