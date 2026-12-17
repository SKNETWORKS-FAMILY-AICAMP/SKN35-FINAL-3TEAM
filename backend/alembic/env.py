"""Alembic 실행 환경 (비동기, psycopg). backend 폴더에서 `uv run alembic upgrade head`.

- 접속 주소: 환경변수 DATABASE_URL, 없으면 저장소 맨 위 .env 에서 읽는다 (db/engine.py 와 같은 변환).
- target_metadata: src/db/models.py. 트리거는 autogenerate 가 비교하지 못하므로 마이그레이션 파일에 직접 쓴다.
- LangGraph 체크포인터 표(checkpoints …)는 체크포인터가 직접 만들므로 비교에서 뺀다.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import create_async_engine

from alembic import context
from db.engine import database_url
from db.models import Base

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

config = context.config
target_metadata = Base.metadata
CHECKPOINTER_TABLES = frozenset({"checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations"})


def include_object(obj, name, type_, reflected, compare_to) -> bool:
    return not (type_ == "table" and name in CHECKPOINTER_TABLES)


def _configure(**kwargs) -> None:
    context.configure(target_metadata=target_metadata, include_object=include_object, compare_type=True, **kwargs)


def run_migrations_offline() -> None:
    """DB 에 붙지 않고 SQL 만 출력 (`alembic upgrade head --sql`)."""
    _configure(url=database_url(), literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def _run(connection) -> None:
    _configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    engine = create_async_engine(database_url(), poolclass=pool.NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(_run)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    # psycopg 는 윈도의 기본 이벤트 루프에서 돌지 않는다
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None) as runner:
        runner.run(run_migrations_online())
