"""실제 DB 시험 준비. .env 의 DATABASE_URL 이 있을 때만 쓴다.

공용 DB 를 더럽히지 않도록 연결 하나에 바깥 트랜잭션을 열고, 코드의 commit 은 savepoint 로 받은 뒤 끝에 모두 되돌린다.
"""

from __future__ import annotations

import asyncio
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from dotenv import load_dotenv
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
# 시험은 은행 업무 도구·서식을 쓰므로 .env 에 없으면 은행 프로필로 돈다 (core/config.py)
os.environ.setdefault("CONFIG_PROFILE", "bank")
needs_db = pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="DATABASE_URL 없음 (실제 DB 시험 건너뜀)")


if sys.platform == "win32":  # psycopg 는 윈도의 기본 이벤트 루프에서 돌지 않는다
    @pytest.fixture(scope="session")
    def event_loop_policy():
        return asyncio.WindowsSelectorEventLoopPolicy()


@pytest.fixture
async def db_sessions():
    """session_factory 처럼 쓰는 함수. 시험이 끝나면 그 안에서 한 일을 모두 되돌린다."""
    from db.engine import database_url

    engine = create_async_engine(database_url())
    async with engine.connect() as conn:
        outer = await conn.begin()
        one_at_a_time = asyncio.Lock()  # 연결이 하나라 병렬 툴 호출의 세션이 savepoint 를 섞지 않게 차례로 쓴다

        @asynccontextmanager
        async def factory():
            async with one_at_a_time, AsyncSession(bind=conn, join_transaction_mode="create_savepoint",
                                                   expire_on_commit=False) as s:
                yield s

        try:
            yield factory
        finally:
            await outer.rollback()
    await engine.dispose()
