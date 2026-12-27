"""Postgres 체크포인터 (승인 대기 뒤 이어 하기, 대화 기록).

대화 메시지·툴 결과·멈춘 자리는 모두 체크포인터 표(checkpoints …)에 thread_id 별로 저장된다.
표는 setup() 이 만든다 (alembic 이 관리하지 않음). 서버가 뜰 때 open_checkpointer() 를 한 번 연다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from db.engine import connection_options, database_url

SQLALCHEMY_PREFIX = "postgresql+psycopg://"


def conninfo() -> str:
    """SQLAlchemy 주소(postgresql+psycopg://…) → psycopg 가 받는 주소(postgresql://…)."""
    url = database_url()
    return "postgresql://" + url[len(SQLALCHEMY_PREFIX):] if url.startswith(SQLALCHEMY_PREFIX) else url


@asynccontextmanager
async def open_checkpointer(*, min_size: int, max_size: int, setup: bool = True) -> AsyncIterator[AsyncPostgresSaver]:
    """커넥션 풀 위의 체크포인터. setup=True 면 체크포인터 표가 없을 때 만든다 (이미 있으면 그대로)."""
    pool = AsyncConnectionPool(
        conninfo(),
        min_size=min_size,
        max_size=max_size,
        open=False,
        # 내주기 전에 살아 있는지 확인: Neon 처럼 쉬는 연결을 끊는 DB 에서 끊긴 연결을 쓰지 않게 (engine 의 pool_pre_ping 과 같은 일)
        check=AsyncConnectionPool.check_connection,
        # 체크포인터가 요구하는 연결 설정. prepare_threshold=0: Neon 같은 연결 풀러 뒤에서도 안전하게
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row, **connection_options()},
    )
    await pool.open()
    try:
        saver = AsyncPostgresSaver(pool)
        if setup:
            await saver.setup()
        yield saver
    finally:
        await pool.close()
