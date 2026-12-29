"""DB 주소를 psycopg 드라이버용으로 바꾸기, 끊긴 연결을 빨리 알아채는 설정."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import db.engine
from core import checkpoint
from db.engine import connection_options, database_url


@pytest.mark.parametrize(("raw", "expected"), [
    ("postgresql://u:p@h/db", "postgresql+psycopg://u:p@h/db"),
    ("postgresql+asyncpg://u:p@h/db?ssl=require", "postgresql+psycopg://u:p@h/db?sslmode=require"),
    ("postgresql+psycopg://u:p@h/db?sslmode=verify-full", "postgresql+psycopg://u:p@h/db?sslmode=verify-full"),
])
def test_database_url(monkeypatch, raw, expected):
    monkeypatch.setenv("DATABASE_URL", raw)
    assert database_url() == expected


async def test_both_connection_pools_notice_dropped_connections(monkeypatch):
    """오래 쉰 연결이 말없이 끊기면 첫 대화가 몇 분씩 멈추던 것: 두 연결 풀 모두 확인 설정을 받아야 한다."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@h/db")
    seen = {}

    class Stop(Exception):
        pass

    def pool(_conninfo, **options):
        seen["checkpoints"] = options["kwargs"]
        raise Stop

    monkeypatch.setattr(checkpoint, "AsyncConnectionPool", type("Pool", (), {"__new__": lambda cls, *a, **k: pool(*a, **k), "check_connection": None}))
    monkeypatch.setattr(db.engine, "create_async_engine", lambda _url, **options: seen.update(engine=options["connect_args"]))
    monkeypatch.setattr(db.engine, "async_sessionmaker", lambda *_args, **_options: None)
    monkeypatch.setattr(db.engine, "_engine", None)
    monkeypatch.setattr(db.engine, "_sessions", None)
    db.engine.get_engine()
    with pytest.raises(Stop):
        async with checkpoint.open_checkpointer(min_size=1, max_size=1):
            pass
    expected = connection_options()
    assert {"keepalives_idle", "tcp_user_timeout"} <= expected.keys()
    assert seen["engine"] == expected
    assert expected.items() <= seen["checkpoints"].items()


def test_db_commands_choose_the_event_loop():
    """윈도우 기본 이벤트 루프로는 psycopg 가 DB 에 붙지 못한다: DB 를 쓰는 명령은 loop_factory 를 직접 넘긴다."""
    backend = Path(__file__).resolve().parents[1]
    missing = [f"{file.relative_to(backend)}:{call.lineno}"
               for folder in ("src", "alembic", "mcp-servers/market/src") for file in (backend / folder).rglob("*.py")
               for call in ast.walk(ast.parse(file.read_text(encoding="utf-8")))
               if isinstance(call, ast.Call) and ast.unparse(call.func) in ("asyncio.run", "asyncio.Runner")
               and "loop_factory" not in {keyword.arg for keyword in call.keywords}]
    assert missing == []
