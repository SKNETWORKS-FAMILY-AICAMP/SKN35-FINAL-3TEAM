"""Set a login password without passing it on the command line.

    cd backend && PYTHONPATH=src uv run python -m db.set_password <login_id>   # 한 명
    cd backend && PYTHONPATH=src uv run python -m db.set_password --all        # 조직 명단 전체
"""

import argparse
import asyncio
import sys
from datetime import datetime, timezone
from getpass import getpass
from collections.abc import Sequence
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import select, update

from app.services.auth import hash_password
from db.engine import dispose_engine, session_scope
from db.models import LoginSession, User
from db.seed_org import roster_login_ids


async def set_passwords(login_ids: Sequence[str], password: str) -> None:
    load_dotenv(Path(__file__).resolve().parents[3] / ".env")
    try:
        async with session_scope() as session, session.begin():
            users = (await session.scalars(
                select(User).where(User.login_id.in_(login_ids)).order_by(User.id).with_for_update()
            )).all()
            if len(users) != len(login_ids):
                raise SystemExit("일부 계정을 찾을 수 없습니다. 사용자 시드를 먼저 적용해 주세요.")
            for user in users:
                user.password_hash = hash_password(password)
                user.failed_login_count = 0
                user.locked_until = None
            await session.execute(update(LoginSession).where(
                LoginSession.user_id.in_([user.id for user in users]), LoginSession.revoked_at.is_(None),
            ).values(revoked_at=datetime.now(timezone.utc)))
    finally:
        await dispose_engine()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("login_id", nargs="?")
    target.add_argument("--all", action="store_true", help="조직 명단(seed_org)의 모든 계정")
    args = parser.parse_args()
    password = getpass("새 비밀번호: ")
    minimum = 8 if args.all else 12
    if not minimum <= len(password) <= 1024 or password != getpass("비밀번호 확인: "):
        raise SystemExit(f"{minimum}자 이상 1024자 이하인 같은 비밀번호를 입력해 주세요.")
    loop = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=loop) as runner:
        runner.run(set_passwords(roster_login_ids() if args.all else (args.login_id,), password))
