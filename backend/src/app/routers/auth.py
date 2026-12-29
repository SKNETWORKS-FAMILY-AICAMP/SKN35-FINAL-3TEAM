import asyncio
import secrets
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.auth import COOKIE, hash_password, token_digest, user_for_session, verify_password
from app.services.screen_access import ADMIN_READ_SCREENS, screen_permissions
from app.settings import settings
from db.engine import get_session
from db.models import AuditLog, Dept, LoginSession, PasswordReset, User, UserRole
from permission.contracts import ADMIN

router = APIRouter(prefix="/api/auth", tags=["auth"])
users_router = APIRouter(prefix="/api/users", tags=["auth"])  # 로그인한 직원 누구나 (화면 권한과 무관)
Database = Annotated[AsyncSession, Depends(get_session)]


class LoginIn(BaseModel):
    login_id: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=1024)
    remember_me: bool | None = None


class ResetIn(BaseModel):
    token: str = Field(min_length=32, max_length=128)
    password: str = Field(min_length=12, max_length=1024)


class PasswordChangeIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=12, max_length=1024)


async def current_user(request: Request, session: Database) -> User:
    token = request.cookies.get(COOKIE)
    user = await user_for_session(session, token) if token else None
    if user is None:
        raise HTTPException(401, "로그인이 필요합니다.")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


@router.post("/login")
async def login(body: LoginIn, request: Request, response: Response, session: Database):
    return await _login(body, request, response, session)


@router.post("/admin/login")
async def admin_login(body: LoginIn, request: Request, response: Response, session: Database):
    return await _login(body, request, response, session, admin_only=True)


async def _login(body: LoginIn, request: Request, response: Response, session: Database, *, admin_only: bool = False):
    user = await session.scalar(select(User).where(User.login_id == body.login_id).with_for_update())
    now = datetime.now(timezone.utc)
    matches = await asyncio.to_thread(verify_password, body.password, user.password_hash if user else None)
    if user is None or not user.is_active or (user.locked_until and user.locked_until > now):
        raise HTTPException(401, "로그인 정보를 확인해 주세요.")
    if not matches:
        _count_failure(user, now)
        # 없는 계정은 남길 직원 번호가 없고, 잠긴 뒤의 시도는 남기지 않는다 (틀린 횟수 한도까지만 쌓인다)
        session.add(AuditLog(event_type="login_failed", user_id=user.id, target_type="user", target_id=user.id,
                             context={"failures": user.failed_login_count, "locked": user.locked_until is not None}))
        await session.commit()
        raise HTTPException(401, "로그인 정보를 확인해 주세요.")

    if admin_only and await session.get(UserRole, (ADMIN, user.id)) is None:
        permissions = await screen_permissions(session, user.id)
        if not any(permissions.get(screen) in ("read", "write") for screen in ADMIN_READ_SCREENS):
            raise HTTPException(403, "관리자만 사용할 수 있습니다.")

    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = now
    if previous := request.cookies.get(COOKIE):
        await session.execute(update(LoginSession).where(
            LoginSession.token_hash == token_digest(previous),
            LoginSession.revoked_at.is_(None),
        ).values(revoked_at=now))
    token = secrets.token_urlsafe(32)
    lifetime = settings().auth.remember if body.remember_me else settings().auth.session
    session.add(LoginSession(token_hash=token_digest(token), user_id=user.id, expires_at=now + lifetime))
    result = {"login_id": user.login_id, "name": user.name}
    await session.commit()
    response.set_cookie(COOKIE, token, max_age=None if body.remember_me is False else int(lifetime.total_seconds()),
                        httponly=True, secure=request.url.scheme == "https", samesite="strict")
    return result


def _count_failure(user: User, now: datetime) -> None:
    """비밀번호를 틀린 횟수를 세고, 한도에 닿으면 잠근다."""
    auth = settings().auth
    user.failed_login_count = 1 if user.locked_until else user.failed_login_count + 1
    user.locked_until = now + auth.lock if user.failed_login_count >= auth.max_failed_logins else None


async def _set_password(session: AsyncSession, user: User, password: str, now: datetime, *, keep: str | None = None) -> None:
    """새 비밀번호를 저장하고 남은 재설정 코드와 로그인 세션을 끊는다. keep: 끊지 않을 세션의 token_hash. 커밋은 부른 쪽이."""
    user.password_hash = await asyncio.to_thread(hash_password, password)
    user.failed_login_count = 0
    user.locked_until = None
    await session.execute(delete(PasswordReset).where(PasswordReset.user_id == user.id))
    ended = update(LoginSession).where(LoginSession.user_id == user.id, LoginSession.revoked_at.is_(None))
    if keep is not None:
        ended = ended.where(LoginSession.token_hash != keep)
    await session.execute(ended.values(revoked_at=now))


@router.post("/password", status_code=204)
async def change_password(body: PasswordChangeIn, request: Request, me: CurrentUser, session: Database):
    """로그인한 사람이 자기 비밀번호를 바꾼다. 지금 쓰는 기기만 남기고 다른 기기는 로그아웃된다."""
    user = await session.get(User, me.id, with_for_update=True, populate_existing=True)
    now = datetime.now(timezone.utc)
    if user.locked_until and user.locked_until > now:
        raise HTTPException(429, "비밀번호를 여러 번 틀려 잠시 잠겼어요. 나중에 다시 해 주세요.")
    if not await asyncio.to_thread(verify_password, body.current_password, user.password_hash):
        _count_failure(user, now)
        await session.commit()
        raise HTTPException(400, "지금 비밀번호가 맞지 않아요.")
    if body.new_password == body.current_password:
        raise HTTPException(400, "지금과 다른 비밀번호로 정해 주세요.")
    await _set_password(session, user, body.new_password, now, keep=token_digest(request.cookies[COOKIE]))
    session.add(AuditLog(event_type="password_changed", user_id=user.id, target_type="user", target_id=user.id))
    await session.commit()


@router.post("/password-reset", status_code=204)
async def reset_password(body: ResetIn, session: Database):
    digest = token_digest(body.token)
    user_id = await session.scalar(select(PasswordReset.user_id).where(PasswordReset.token_hash == digest))
    user = await session.get(User, user_id, with_for_update=True) if user_id is not None else None
    now = datetime.now(timezone.utc)
    reset = await session.get(PasswordReset, digest, populate_existing=True)
    if not user or not user.is_active or not reset or reset.expires_at <= now:
        raise HTTPException(400, "유효한 비밀번호 재설정 코드가 아닙니다.")
    await _set_password(session, user, body.password, now)
    await session.commit()


@router.get("/me")
async def me(user: CurrentUser, session: Database):
    roles = (await session.scalars(select(UserRole.role).where(UserRole.user_id == user.id))).all()
    dept = await session.get(Dept, user.dept_id)
    return {"id": user.id, "login_id": user.login_id, "name": user.name, "dept_id": user.dept_id,
            "dept_name": dept.name if dept else None, "security_grade": user.security_grade,
            "is_admin": ADMIN in roles, "roles": roles, "screen_permissions": await screen_permissions(session, user.id)}


@router.post("/logout", status_code=204)
async def logout(request: Request, session: Database):
    if token := request.cookies.get(COOKIE):
        await session.execute(update(LoginSession).where(
            LoginSession.token_hash == token_digest(token), LoginSession.revoked_at.is_(None)
        ).values(revoked_at=datetime.now(timezone.utc)))
        await session.commit()
    response = Response(status_code=204)
    response.delete_cookie(COOKIE, httponly=True, secure=request.url.scheme == "https", samesite="strict")
    return response


@users_router.get("")
async def list_users(_user: CurrentUser, session: Database, q: Annotated[str, Query(max_length=100)] = ""):
    """사람 찾기: 워크플로 승인자·알림 받는 사람 고르기, 감사 로그 거르기."""
    users = await session.execute(select(User.id, User.name, Dept.name).join(Dept, Dept.id == User.dept_id).where(
        User.is_active, or_(User.name.contains(q, autoescape=True), User.login_id.contains(q, autoescape=True)),
    ).order_by(User.id).limit(100))
    return [{"id": user_id, "name": name, "dept_name": department} for user_id, name, department in users]
