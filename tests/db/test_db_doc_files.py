"""사내 문서 원본·파싱본 표(doc_file, 0027). DB 가 없으면 건너뜀. 바깥 트랜잭션 안에서 하고 되돌린다."""

from __future__ import annotations

import hashlib
import json

from sqlalchemy import text

from db.models import DocFile
from knowledge.doc_files import has_doc_file, load_doc_file, save_doc_files
from tests.db.test_db_stores import _ready_doc, db  # noqa: F401


async def test_original_and_parsed_round_trip_and_overwrite(db):  # noqa: F811
    c = db["conn"]
    await c.run_sync(lambda conn: DocFile.__table__.create(conn, checkfirst=True))   # 0027 전 DB 면 이 트랜잭션 안에서만
    doc_id = await _ready_doc(c, db["p"]["kim"].user_id)
    version = await c.scalar(text("SELECT id FROM doc_version WHERE doc_id = :d"), {"d": doc_id})
    async with db["sessions"]() as s:
        assert not await has_doc_file(s, version, "original")
        await save_doc_files(s, version, file_name="규정.hwp", mime_type="application/x-hwp", original=b"HWP1",
                             parsed={"elements": [{"type": "text", "text": "본문"}]})
        await save_doc_files(s, version, file_name="규정.hwp", mime_type="application/x-hwp", original=b"HWP2",
                             parsed=None)                                           # 다시 넣으면 원본만 덮어쓴다
        original = await load_doc_file(s, version, "original")
        parsed = await load_doc_file(s, version, "parsed")
    assert original.content == b"HWP2" and original.size_bytes == 4
    assert original.sha256 == hashlib.sha256(b"HWP2").hexdigest()
    assert json.loads(parsed.content)["elements"][0]["text"] == "본문" and parsed.mime_type == "application/json"
