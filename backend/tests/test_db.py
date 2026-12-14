"""DB 주소를 psycopg 드라이버용으로 바꾸기."""

from __future__ import annotations

import pytest

from db.engine import database_url


@pytest.mark.parametrize(("raw", "expected"), [
    ("postgresql://u:p@h/db", "postgresql+psycopg://u:p@h/db"),
    ("postgresql+asyncpg://u:p@h/db?ssl=require", "postgresql+psycopg://u:p@h/db?sslmode=require"),
    ("postgresql+psycopg://u:p@h/db?sslmode=verify-full", "postgresql+psycopg://u:p@h/db?sslmode=verify-full"),
])
def test_database_url(monkeypatch, raw, expected):
    monkeypatch.setenv("DATABASE_URL", raw)
    assert database_url() == expected
