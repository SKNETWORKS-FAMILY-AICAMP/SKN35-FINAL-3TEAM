"""화면의 발송 요청 키를 영구 예약해 중복 클릭·응답 유실 후 재발송을 막는다.

STORE=db 면 PostgreSQL mail_dispatch 표 (DbMailDispatchStore), 아니면 data/mail_dispatches.sqlite3 (MailDispatchStore).
"""

import json
import sqlite3
from pathlib import Path

from sqlalchemy import text


class MailDispatchStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def reserve(self, owner: str, key: str, fingerprint: str) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS mail_dispatch (owner TEXT, request_key TEXT, fingerprint TEXT, result TEXT, PRIMARY KEY(owner, request_key))")
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT fingerprint FROM mail_dispatch WHERE owner=? AND request_key=?", (owner, key)).fetchone()
            if row:
                if row[0] != fingerprint:
                    raise ValueError("이미 사용한 발송 요청의 내용을 변경할 수 없습니다.")
                return False
            db.execute("INSERT INTO mail_dispatch VALUES (?, ?, ?, NULL)", (owner, key, fingerprint))
            return True

    def finish(self, owner: str, key: str, result: dict):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE mail_dispatch SET result=? WHERE owner=? AND request_key=?", (json.dumps(result, ensure_ascii=False), owner, key))

    def result(self, owner: str, key: str) -> dict | None:
        with sqlite3.connect(self.path) as db:
            row = db.execute("SELECT result FROM mail_dispatch WHERE owner=? AND request_key=?", (owner, key)).fetchone()
            return json.loads(row[0]) if row and row[0] else None


class DbMailDispatchStore:
    """같은 일을 PostgreSQL mail_dispatch 표(마이그레이션 0026)에서 한다. STORE=db 일 때.

    예약은 INSERT … ON CONFLICT DO NOTHING 한 번이라, 두 요청이 동시에 와도 하나만 True 를 받는다.
    """

    def __init__(self, sessions) -> None:
        self._sessions = sessions

    async def reserve(self, owner: str, key: str, fingerprint: str) -> bool:
        from services.db_stores import _user_pk

        async with self._sessions() as s:
            user = await _user_pk(s, owner)
            inserted = await s.scalar(text("""
                INSERT INTO mail_dispatch (user_id, request_key, fingerprint) VALUES (:u, :k, :f)
                ON CONFLICT (user_id, request_key) DO NOTHING RETURNING 1"""), {"u": user, "k": key, "f": fingerprint})
            if inserted:
                await s.commit()
                return True
            previous = await s.scalar(text("SELECT fingerprint FROM mail_dispatch WHERE user_id = :u AND request_key = :k"),
                                      {"u": user, "k": key})
            if previous != fingerprint:
                raise ValueError("이미 사용한 발송 요청의 내용을 변경할 수 없습니다.")
            return False

    async def finish(self, owner: str, key: str, result: dict) -> None:
        async with self._sessions() as s:
            await s.execute(text("""
                UPDATE mail_dispatch SET result = CAST(:r AS JSONB), finished_at = now()
                WHERE request_key = :k AND user_id = (SELECT id FROM users WHERE login_id = :l)"""),
                {"r": json.dumps(result, ensure_ascii=False), "k": key, "l": owner})
            await s.commit()

    async def result(self, owner: str, key: str) -> dict | None:
        async with self._sessions() as s:
            value = await s.scalar(text("""
                SELECT d.result FROM mail_dispatch d JOIN users u ON u.id = d.user_id
                WHERE u.login_id = :l AND d.request_key = :k"""), {"l": owner, "k": key})
        return value if isinstance(value, dict) else None
