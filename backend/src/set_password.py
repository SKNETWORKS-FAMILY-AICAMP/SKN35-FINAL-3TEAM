"""Set a login password without passing it on the command line."""

import argparse
import asyncio
import sys
from datetime import datetime, timezone
from getpass import getpass
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import select, update

from app.services.auth import hash_password
from db.engine import dispose_engine, session_scope
from db.models import LoginSession, User


async def set_password(login_id: str, password: str) -> None:
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    try:
        async with session_scope() as session, session.begin():
            user = await session.scalar(select(User).where(User.login_id == login_id).with_for_update())
            if user is None:
                raise SystemExit("계정을 찾을 수 없습니다.")
            user.password_hash = hash_password(password)
            user.failed_login_count = 0
            user.locked_until = None
            await session.execute(update(LoginSession).where(
                LoginSession.user_id == user.id, LoginSession.revoked_at.is_(None),
            ).values(revoked_at=datetime.now(timezone.utc)))
    finally:
        await dispose_engine()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("login_id")
    args = parser.parse_args()
    password = getpass("새 비밀번호: ")
    if not 12 <= len(password) <= 1024 or password != getpass("비밀번호 확인: "):
        raise SystemExit("12자 이상 1024자 이하인 같은 비밀번호를 입력해 주세요.")
    loop = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=loop) as runner:
        runner.run(set_password(args.login_id, password))
