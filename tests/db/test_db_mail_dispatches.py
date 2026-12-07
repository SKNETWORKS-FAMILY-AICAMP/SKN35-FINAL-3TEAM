""""메일로 보내기" 요청 키의 DB 저장소 (STORE=db, mail_dispatch 표 0026). DB 가 없으면 건너뜀.

tests/db/test_db_stores.py 의 db 픽스처를 쓴다 (바깥 트랜잭션 안에서 하고 끝에 되돌림).
아직 0026 을 올리지 않은 DB 면 표를 이 트랜잭션 안에서만 만들고 되돌린다 (DB 에 남지 않음).
"""

from __future__ import annotations

import pytest

from db.models import MailDispatch
from services.mail_dispatches import DbMailDispatchStore
from tests.db.test_db_stores import db  # noqa: F401


@pytest.fixture
def store(db):  # noqa: F811
    async def make():
        await db["conn"].run_sync(lambda c: MailDispatch.__table__.create(c, checkfirst=True))
        return DbMailDispatchStore(db["sessions"])
    return make


async def test_same_request_key_is_reserved_once(db, store):  # noqa: F811
    dispatches = await store()
    kim, park = db["p"]["kim"].user_id, db["p"]["park"].user_id
    assert await dispatches.reserve(kim, "req-1", "a" * 64)
    assert not await dispatches.reserve(kim, "req-1", "a" * 64)            # 다시 눌러도 다시 안 보냄
    with pytest.raises(ValueError):
        await dispatches.reserve(kim, "req-1", "b" * 64)                     # 같은 키로 내용 바꾸기 금지
    assert await dispatches.reserve(park, "req-1", "b" * 64)                 # 사람마다 따로
    assert await dispatches.result(kim, "req-1") is None                     # 아직 결과 없음
    await dispatches.finish(kim, "req-1", {"status": "sent", "message": "보냈습니다"})
    assert await dispatches.result(kim, "req-1") == {"status": "sent", "message": "보냈습니다"}
    assert await dispatches.result(park, "req-1") is None


async def test_unknown_user_is_refused(db, store):  # noqa: F811
    dispatches = await store()
    with pytest.raises(ValueError):
        await dispatches.reserve("없는-사람", "req-1", "a" * 64)
