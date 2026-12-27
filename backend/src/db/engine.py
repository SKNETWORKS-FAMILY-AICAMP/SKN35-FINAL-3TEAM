"""Shared async SQLAlchemy sessions using the final project's psycopg driver."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from core.config import load_yaml

_engine: AsyncEngine | None = None
_sessions: async_sessionmaker[AsyncSession] | None = None


def database_url() -> str:
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError("DATABASE_URL 이 없습니다. .env.example 을 참고해 .env 에 넣으세요.")
    for prefix in ("postgresql://", "postgresql+asyncpg://"):
        if url.startswith(prefix):
            url = "postgresql+psycopg://" + url[len(prefix):]
            break
    parsed = make_url(url)
    if "ssl" in parsed.query:  # asyncpg 식 ssl=require → psycopg(libpq) 의 sslmode=require
        query = dict(parsed.query)
        query.setdefault("sslmode", query.pop("ssl"))
        query.pop("ssl", None)
        url = parsed.set(query=query).render_as_string(hide_password=False)
    return url


def connection_options() -> dict[str, int]:
    """끊긴 연결을 빨리 알아채는 설정 (config/app.yaml 의 database). 체크포인터 풀도 같은 값을 쓴다."""
    return load_yaml("app.yaml")["database"]


def get_engine() -> AsyncEngine:
    """처음 부를 때 한 번 만든다 (연결 풀 공유)."""
    global _engine, _sessions
    if _engine is None:
        # pool_pre_ping: DB 를 껐다 켠 뒤 끊긴 연결을 쓰지 않도록 쓰기 전에 확인
        _engine = create_async_engine(database_url(), pool_pre_ping=True, connect_args=connection_options())
        # expire_on_commit=False: 커밋 뒤에도 객체 값을 읽을 수 있게 (비동기에선 지연 로딩이 안 됨)
        _sessions = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI 의존성: `session: AsyncSession = Depends(get_session)`. 요청이 끝나면 닫는다.
    커밋은 쓰는 쪽이 명시적으로 한다 (오류가 나면 커밋 안 된 변경은 버려진다)."""
    get_engine()
    assert _sessions is not None
    async with _sessions() as session:
        yield session


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """요청 밖(툴·스크립트)에서 세션 하나를 열고 닫는다. 커밋은 쓰는 쪽이 한다."""
    get_engine()
    assert _sessions is not None
    async with _sessions() as session:
        yield session


async def dispose_engine() -> None:
    """앱 종료 때 연결 풀 정리."""
    global _engine, _sessions
    if _engine is not None:
        await _engine.dispose()
    _engine = _sessions = None
