import asyncio
import secrets
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.auth import COOKIE, SESSION_LIFETIME, token_digest, user_for_session, verify_password
from db.engine import get_session
from db.models import Dept, LoginSession, User, UserRole

router = APIRouter(prefix="/api/auth", tags=["auth"])
Database = Annotated[AsyncSession, Depends(get_session)]


class LoginIn(BaseModel):
    login_id: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=1024)


async def current_user(request: Request, session: Database) -> User:
    token = request.cookies.get(COOKIE)
    user = await user_for_session(session, token) if token else None
    if user is None:
        raise HTTPException(401, "로그인이 필요합니다.")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


@router.post("/login")
async def login(body: LoginIn, request: Request, response: Response, session: Database):
    user = await session.scalar(select(User).where(User.login_id == body.login_id).with_for_update())
    now = datetime.now(timezone.utc)
    matches = await asyncio.to_thread(verify_password, body.password, user.password_hash if user else None)
    if user is None or not user.is_active or (user.locked_until and user.locked_until > now):
        raise HTTPException(401, "로그인 정보를 확인해 주세요.")
    if not matches:
        user.failed_login_count = 1 if user.locked_until else user.failed_login_count + 1
        user.locked_until = now + timedelta(minutes=15) if user.failed_login_count >= 5 else None
        await session.commit()
        raise HTTPException(401, "로그인 정보를 확인해 주세요.")

    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = now
    if previous := request.cookies.get(COOKIE):
        await session.execute(update(LoginSession).where(
            LoginSession.token_hash == token_digest(previous),
            LoginSession.revoked_at.is_(None),
        ).values(revoked_at=now))
    token = secrets.token_urlsafe(32)
    session.add(LoginSession(token_hash=token_digest(token), user_id=user.id, expires_at=now + SESSION_LIFETIME))
    result = {"login_id": user.login_id, "name": user.name}
    await session.commit()
    response.set_cookie(COOKIE, token, max_age=int(SESSION_LIFETIME.total_seconds()),
                        httponly=True, secure=request.url.scheme == "https", samesite="strict")
    return result


@router.get("/me")
async def me(user: CurrentUser, session: Database):
    roles = (await session.scalars(select(UserRole.role).where(UserRole.user_id == user.id))).all()
    dept = await session.get(Dept, user.dept_id)
    return {"id": user.id, "login_id": user.login_id, "name": user.name, "dept_id": user.dept_id,
            "dept_name": dept.name if dept else None, "job": user.job, "security_grade": user.security_grade,
            "is_admin": "admin" in roles, "roles": roles}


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
