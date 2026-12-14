"""Password hashing and database-backed login sessions."""

import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import LoginSession, User, UserRole
from permission.contracts import Principal

SESSION_LIFETIME = timedelta(hours=8)
COOKIE = "argus_session"
SCRYPT_PREFIX = "scrypt$32768$8$1"


def _derive(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=1, maxmem=64 * 1024**2, dklen=32)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return "$".join((SCRYPT_PREFIX, base64.b64encode(salt).decode(),
                     base64.b64encode(_derive(password, salt)).decode()))


_DUMMY_HASH = hash_password(secrets.token_urlsafe())


def verify_password(password: str, stored: str | None) -> bool:
    value = stored or _DUMMY_HASH
    try:
        prefix, salt, expected = value.rsplit("$", 2)
        if prefix != SCRYPT_PREFIX:
            return False
        actual = _derive(password, base64.b64decode(salt, validate=True))
        matches = hmac.compare_digest(actual, base64.b64decode(expected, validate=True))
        return stored is not None and matches
    except ValueError:
        return False


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def user_for_session(session: AsyncSession, token: str) -> User | None:
    return await session.scalar(
        select(User).join(LoginSession, LoginSession.user_id == User.id).where(
            LoginSession.token_hash == token_digest(token),
            LoginSession.revoked_at.is_(None),
            LoginSession.expires_at > datetime.now(timezone.utc),
            User.is_active,
        )
    )


async def principal_for(session: AsyncSession, user: User) -> Principal:
    """권한 검사에 쓰는 실행자 정보. 실행·이어 가기 모두 처음 실행한 사람 것으로 만든다."""
    roles = tuple((await session.scalars(select(UserRole.role).where(UserRole.user_id == user.id))).all())
    return Principal(user.login_id, roles, {"dept_id": user.dept_id, "position": user.position,
                                            "security_grade": user.security_grade, "job": user.job})
