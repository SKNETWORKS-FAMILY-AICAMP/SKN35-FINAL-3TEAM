"""대화 첨부 연결 기록의 DB 저장소 (STORE=db, work_file 표). DB 가 없으면 건너뜀.

tests/db/test_db_stores.py 의 db 픽스처를 쓴다 (바깥 트랜잭션 안에서 하고 끝에 되돌림). 실제 파일은 tmp_path 에.
"""

from __future__ import annotations

import hashlib

from sqlalchemy import text

from services.uploads import DbUploadStore
from tests.db.test_db_stores import db  # noqa: F401

DAY = 86400
DATA = "# 규정\n\n제1조 목적".encode("utf-8")


def _files(store: DbUploadStore) -> list:
    return sorted(p.name for p in (store.directory / "files").glob("*") if p.is_file())


async def test_same_file_is_stored_once_and_deleted_after_last_link(db, tmp_path):  # noqa: F811
    store = DbUploadStore(db["sessions"], tmp_path)
    kim, park = db["p"]["kim"].user_id, db["p"]["park"].user_id
    a = await store.create(kim, "규정.md", DATA)
    b = await store.create(park, "규정 사본.md", DATA)
    assert a["file_id"] != b["file_id"] and a["file_id"].endswith(".md")
    assert _files(store) == [hashlib.sha256(DATA).hexdigest() + ".md"]          # 실제 파일은 하나
    assert await store.get_owned(a["file_id"], park) is None                       # 남의 번호로는 못 읽음
    _, path = await store.locate(b["file_id"], park)
    DbUploadStore.parsed_path(path).parent.mkdir()
    DbUploadStore.parsed_path(path).write_text("{}", encoding="utf-8")

    assert await store.release([a["file_id"]], kim) == {"released": 1, "files_deleted": 0}   # park 이 아직 씀
    assert await store.get_owned(a["file_id"], kim) is None and path.is_file()
    assert await store.release([b["file_id"]], park) == {"released": 1, "files_deleted": 1}  # 마지막 연결
    assert not path.exists() and not DbUploadStore.parsed_path(path).exists()

    row = (await db["conn"].execute(text("""
        SELECT u.login_id, w.file_name, w.sha256, w.status, w.deleted_at, w.original_deleted_at
        FROM work_file w JOIN users u ON u.id = w.user_id WHERE w.id = :i"""),
        {"i": int(a["file_id"].removesuffix(".md"))})).one()            # 기록 줄은 남는다
    assert row.login_id == kim and row.file_name == "규정.md" and row.sha256 == hashlib.sha256(DATA).hexdigest()
    assert row.status == "expired" and row.deleted_at and row.original_deleted_at


async def test_unused_links_expire_and_use_resets_the_clock(db, tmp_path):  # noqa: F811
    store = DbUploadStore(db["sessions"], tmp_path)
    kim, park = db["p"]["kim"].user_id, db["p"]["park"].user_id
    a = await store.create(kim, "규정.md", DATA, now=0)
    b = await store.create(park, "규정.md", DATA, now=0)
    await store.touch(a["file_id"], kim, now=20 * DAY)       # kim 은 20일째에 답에 썼다
    await store.touch(b["file_id"], kim, now=20 * DAY)       # 남의 연결은 못 건드린다
    first = await store.expire(now=31 * DAY)
    assert first["released"] >= 1 and await store.get_owned(b["file_id"], park) is None
    assert await store.get_owned(a["file_id"], kim) is not None and _files(store)
    await store.expire(now=51 * DAY)
    assert await store.get_owned(a["file_id"], kim) is None and _files(store) == []


async def test_bad_or_foreign_ids_are_ignored(db, tmp_path):  # noqa: F811
    store = DbUploadStore(db["sessions"], tmp_path)
    kim, park = db["p"]["kim"].user_id, db["p"]["park"].user_id
    a = await store.create(kim, "규정.md", DATA)
    for bad in ("", "abc.md", "../x.md", a["file_id"].replace(".md", ".pdf")):
        assert await store.get_owned(bad, kim) is None
    assert await store.release([a["file_id"], "x"], park) == {"released": 0, "files_deleted": 0}
    assert await store.get_owned(a["file_id"], kim) is not None


async def test_original_dropped_after_parse_and_restored_by_upload(db, tmp_path):  # noqa: F811
    store = DbUploadStore(db["sessions"], tmp_path)
    kim, park = db["p"]["kim"].user_id, db["p"]["park"].user_id
    a = await store.create(kim, "규정.md", DATA)
    _, path = await store.locate(a["file_id"], kim)
    assert await store.discard_original(path) is False                          # 파싱본이 없으면 안 지운다
    DbUploadStore.parsed_path(path).parent.mkdir()
    DbUploadStore.parsed_path(path).write_text("{}", encoding="utf-8")
    assert await store.discard_original(path) is True and not path.exists()
    assert await store.get_owned(a["file_id"], kim) is not None                 # 파싱본으로 계속 읽힌다

    def original_deleted(file_id):
        return db["conn"].execute(text("SELECT original_deleted_at FROM work_file WHERE id = :i"),
                                  {"i": int(file_id.removesuffix(".md"))})
    assert (await original_deleted(a["file_id"])).scalar()
    await store.create(park, "규정.md", DATA)                                   # 같은 파일을 다시 올림 → 원본이 생김
    assert path.is_file() and (await original_deleted(a["file_id"])).scalar() is None
