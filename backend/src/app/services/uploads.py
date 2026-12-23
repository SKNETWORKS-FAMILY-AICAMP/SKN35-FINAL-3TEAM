"""대화에 올린 첨부 파일과 그 주인 기록.

저장 구조 (12/06 결정)
- 실제 파일: 내용(sha256)이 같으면 하나만 둔다. files/{sha256}{확장자}, 파싱본은 files/parsed/{같은 이름}.json
- 연결 기록: 올린 사람·올린 번마다 한 줄. 화면·툴이 쓰는 file_id 는 이 줄의 번호다.
  STORE=db 면 PostgreSQL work_file 표 (DbUploadStore), 아니면 data/uploads/uploads.sqlite3 (UploadStore).
  권한은 연결 기록으로 본다 → 같은 파일을 올렸어도 남의 file_id 로는 못 읽는다.
- 지우기: 연결 기록에 삭제 시각만 찍고 줄은 남긴다 (누가·언제·이름·sha256). 같은 실제 파일을 가리키는
  살아 있는 연결이 0개가 되면 그때 원본과 파싱본을 지운다.
- 지우는 때: 그 대화를 지울 때 (routers/chat.py), 연결이 30일 동안 안 쓰였을 때 (예약 작업 upload_cleanup).
  "쓰였다" = parse_doc 이 그 파일을 읽었다 (touch). 대화 기록 속 본문은 남긴다.
- 원본은 파싱본을 만들 때까지만 둔다 (12/07). parse_doc 이 지금 파서 버전의 파싱본을 저장한 뒤
  discard_original 로 원본만 지운다 → 이후 답은 파싱본으로. 파서 버전이 바뀌면 옛 파싱본을 그대로 쓰고,
  누가 같은 파일을 다시 올리면 원본이 다시 생겨 새 파서로 다시 파싱한다. (UPLOAD_KEEP_ORIGINAL=1 이면 원본도 둔다)
- 예전 방식(파일마다 {uuid}{확장자})으로 올린 파일도 그대로 읽히고, 같은 규칙으로 지워진다.
"""

import asyncio
import hashlib
import inspect
import json
import logging
import mimetypes
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import text as sql

log = logging.getLogger("uvicorn.error")

UNUSED_DAYS = 30  # 이 기간 동안 안 쓰인 연결은 지운다

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_ATTACHMENTS = 5
ALLOWED_EXTENSIONS = {
    ".hwp", ".hwpx", ".pdf", ".docx", ".xlsx", ".pptx", ".html", ".htm", ".eml",
    ".csv", ".tsv", ".txt", ".md", ".markdown", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".gif", ".bmp",
}


async def store_call(fn, *args, **kwargs):
    """저장소 메서드 부르기. DB 저장소(async)는 그대로 기다리고, SQLite 저장소(동기)는 스레드에서 돌린다."""
    if inspect.iscoroutinefunction(fn):
        return await fn(*args, **kwargs)
    return await asyncio.to_thread(fn, *args, **kwargs)


def check_upload(filename: str, data: bytes) -> tuple[str, str]:
    """올릴 수 있는 파일인지 본다 → (정리한 파일 이름, 확장자). 아니면 ValueError."""
    filename = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not filename or len(filename) > 200 or any(ord(char) < 32 for char in filename):
        raise ValueError("유효한 파일 이름을 사용해 주세요.")
    extension = Path(filename).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise ValueError("지원하는 문서·이미지 형식의 파일을 선택해 주세요.")
    if not data or len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("파일은 비어 있지 않은 20MB 이하의 문서여야 합니다.")
    return filename, extension


class BlobFiles:
    """실제 파일 (원본·파싱본) 다루기. 기록을 어디에 두든 (SQLite·PostgreSQL) 파일 규칙은 같다."""

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory).resolve()

    def _path(self, blob: str) -> Path | None:
        """실제 파일 위치. 업로드 폴더 밖을 가리키면 None."""
        path = (self.directory / blob).resolve()
        return path if path.is_relative_to(self.directory) and path != self.directory else None

    @staticmethod
    def parsed_path(original: Path) -> Path:
        """파싱본 위치 (파서 입출력 계약: 원본 옆 parsed/{원본 이름}.json)."""
        return original.parent / "parsed" / f"{original.name}.json"

    def _write_blob(self, blob: str, data: bytes, tag: str) -> bool:
        """(잠금 안에서) 같은 내용이 없을 때만 쓴다. 새로 썼으면 True."""
        path = self.directory / blob
        if path.is_file():
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f"{path.name}.{tag}.part")
        try:
            temporary.write_bytes(data)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        return True

    def _readable(self, blob: str) -> Path | None:
        """연결이 가리키는 원본 위치. 원본이나 파싱본 중 하나라도 있으면 읽을 수 있다 (원본은 파싱 뒤 지운다)."""
        path = self._path(blob)
        if path is None or not (path.is_file() or self.parsed_path(path).is_file()):
            return None
        return path

    def _blob_of(self, original: Path) -> str | None:
        """원본 위치 → 실제 파일 이름 (업로드 폴더 기준). 폴더 밖이면 None."""
        path = Path(original).resolve()
        if not path.is_relative_to(self.directory) or path == self.directory:
            return None
        return path.relative_to(self.directory).as_posix()

    def _drop_original(self, blob: str) -> bool:
        """(잠금 안에서) 파싱본이 있을 때만 원본을 지운다. 지웠으면 True."""
        path = self._path(blob)
        if path is None or not path.is_file() or not self.parsed_path(path).is_file():
            return False
        try:
            path.unlink()
            return True
        except OSError:
            log.warning("첨부 원본을 지우지 못했습니다: %s", blob, exc_info=True)
            return False

    def _remove_blob(self, blob: str) -> bool:
        """(잠금 안에서) 원본과 파싱본을 지운다. 지웠으면 True, 잠겨 있어 못 지웠으면 False (기록은 지운 것으로 둔다)."""
        path = self._path(blob)
        if path is None:
            return False
        try:
            path.unlink(missing_ok=True)
            self.parsed_path(path).unlink(missing_ok=True)
            return True
        except OSError:
            log.warning("첨부 파일을 지우지 못했습니다: %s", blob, exc_info=True)
            return False


class UploadStore(BlobFiles):
    """연결 기록을 SQLite(data/uploads/uploads.sqlite3)에 둔다. STORE=memory(DB 없이 개발·테스트)일 때."""

    def _connect(self):
        """연결을 연다. 트랜잭션은 직접 연다 (BEGIN IMMEDIATE: 올리기·지우기가 겹치지 않게 순서대로)."""
        self.directory.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.directory / "uploads.sqlite3", timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("""CREATE TABLE IF NOT EXISTS uploads (
            file_id TEXT PRIMARY KEY, owner TEXT NOT NULL,
            filename TEXT NOT NULL, size_bytes INTEGER NOT NULL
        )""")
        # 예전 표(4칸)에 칸을 더한다. 예전 줄은 실제 파일 = file_id, 사용 시각 = 지금부터 센다
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(uploads)")}
        added = False
        for name, kind in (("sha256", "TEXT"), ("blob", "TEXT"), ("uploaded_at", "REAL"),
                           ("last_used_at", "REAL"), ("deleted_at", "REAL")):
            if name not in columns:
                try:
                    connection.execute(f"ALTER TABLE uploads ADD COLUMN {name} {kind}")
                except sqlite3.OperationalError as error:  # 다른 요청이 먼저 더했다
                    if "duplicate column" not in str(error):
                        raise
                added = True
        if added:
            connection.execute("UPDATE uploads SET blob = file_id WHERE blob IS NULL")
            connection.execute("UPDATE uploads SET last_used_at = ? WHERE last_used_at IS NULL", (time.time(),))
            connection.execute("CREATE INDEX IF NOT EXISTS idx_uploads_blob ON uploads (blob) WHERE deleted_at IS NULL")
        return connection

    def create(self, owner: str, filename: str, data: bytes, *, now: float | None = None) -> dict:
        filename, extension = check_upload(filename, data)
        now = time.time() if now is None else now
        digest = hashlib.sha256(data).hexdigest()
        file_id = uuid4().hex + extension
        blob = blob_key(digest, extension)
        written = False
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                written = self._write_blob(blob, data, file_id)
                connection.execute(
                    "INSERT INTO uploads (file_id, owner, filename, size_bytes, sha256, blob, uploaded_at, last_used_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (file_id, owner, filename, len(data), digest, blob, now, now))
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                if written:  # 잠금 안에서 새로 쓴 파일이라 이 파일을 가리키는 다른 연결은 없다
                    self._remove_blob(blob)
                raise
        return {"file_id": file_id, "filename": filename, "size_bytes": len(data)}

    def locate(self, file_id: str, owner: str) -> tuple[dict, Path] | None:
        """내 살아 있는 연결이면 (정보, 실제 파일 위치). 남의 것·지운 것·파일이 없으면 None."""
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT file_id, filename, size_bytes, blob FROM uploads"
                " WHERE file_id=? AND owner=? AND deleted_at IS NULL",
                (file_id, owner),
            ).fetchone()
        if row is None:
            return None
        path = self._readable(row["blob"])
        if path is None:
            return None
        return {"file_id": row["file_id"], "filename": row["filename"], "size_bytes": row["size_bytes"]}, path

    def get_owned(self, file_id: str, owner: str) -> dict | None:
        found = self.locate(file_id, owner)
        return found[0] if found else None

    def touch(self, file_id: str, owner: str, *, now: float | None = None) -> None:
        """파일이 답에 쓰였다 (parse_doc 이 읽음) → 30일을 다시 센다."""
        with closing(self._connect()) as connection:
            connection.execute("UPDATE uploads SET last_used_at=? WHERE file_id=? AND owner=? AND deleted_at IS NULL",
                               (time.time() if now is None else now, file_id, owner))

    def discard_original(self, original: Path) -> bool:
        """파싱본을 만든 뒤 원본만 지운다 (parse_doc). 올리기와 겹치지 않게 잠근다. 지웠으면 True."""
        blob = self._blob_of(original)
        if blob is None:
            return False
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                return self._drop_original(blob)
            finally:
                connection.execute("COMMIT")

    def release(self, file_ids, owner: str, *, now: float | None = None) -> dict:
        """내 연결을 지운다 (대화 삭제). 아무도 안 가리키게 된 실제 파일·파싱본은 지운다."""
        ids = sorted({f for f in file_ids if isinstance(f, str) and f})
        if not ids:
            return {"released": 0, "files_deleted": 0}
        marks = ",".join("?" * len(ids))
        return self._release(f"owner=? AND file_id IN ({marks})", (owner, *ids), now)

    def expire(self, days: int = UNUSED_DAYS, *, now: float | None = None) -> dict:
        """days 동안 안 쓰인 연결을 모두 지운다 (예약 작업)."""
        now = time.time() if now is None else now
        return self._release("last_used_at < ?", (now - days * 86400,), now)

    def _release(self, where: str, params: tuple, now: float | None) -> dict:
        now = time.time() if now is None else now
        deleted = 0
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                rows = connection.execute(
                    f"SELECT file_id, blob FROM uploads WHERE deleted_at IS NULL AND {where}", params).fetchall()
                connection.executemany("UPDATE uploads SET deleted_at=? WHERE file_id=?",
                                       [(now, row["file_id"]) for row in rows])
                for blob in sorted({row["blob"] for row in rows}):
                    left = connection.execute("SELECT count(*) FROM uploads WHERE blob=? AND deleted_at IS NULL",
                                              (blob,)).fetchone()[0]
                    if not left and self._remove_blob(blob):  # 아무도 안 쓰게 됐다
                        deleted += 1
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise
        return {"released": len(rows), "files_deleted": deleted}


def blob_key(digest: str, extension: str) -> str:
    """실제 파일 이름. 확장자가 다르면 파서가 다르게 읽을 수 있어 따로 둔다."""
    return f"files/{digest}{extension}"


class DbUploadStore(BlobFiles):
    """연결 기록을 PostgreSQL work_file 표(마이그레이션 0001)에 둔다. STORE=db 일 때.

    - file_id = "{work_file.id}{확장자}" (예: 42.pdf). 권한은 연결로 본다 (남의 번호로는 못 읽음).
    - 실제 파일 이름(sha256)마다 pg_advisory_xact_lock 으로 잠가, 올리기·지우기가 겹쳐도 연결 수를 정확히 센다.
    - 새 표·마이그레이션이 필요 없다. 예전 SQLite 기록은 옮기지 않는다 (DB 로 바꾼 뒤 올린 파일부터).
    """

    def __init__(self, sessions, directory: Path) -> None:
        super().__init__(directory)
        self._sessions = sessions

    @staticmethod
    def _when(now: float | None) -> datetime:
        return datetime.fromtimestamp(time.time() if now is None else now, timezone.utc)

    @staticmethod
    def _id(file_id: object) -> tuple[int, str] | None:
        match = _DB_FILE_ID.fullmatch(file_id.strip()) if isinstance(file_id, str) else None
        return (int(match[1]), match[2]) if match else None

    @staticmethod
    async def _lock(s, blobs) -> None:
        for blob in sorted(set(blobs)):  # 항상 같은 순서로 잠가 서로 기다리다 멈추지 않게
            await s.execute(sql("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": blob})

    async def create(self, owner: str, filename: str, data: bytes, *, now: float | None = None) -> dict:
        filename, extension = check_upload(filename, data)
        when = self._when(now)
        digest = hashlib.sha256(data).hexdigest()
        blob = blob_key(digest, extension)
        mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        async with self._sessions() as s:
            user = await s.scalar(sql("SELECT id FROM users WHERE login_id = :owner"), {"owner": owner})
            if user is None:
                raise ValueError("등록되지 않은 사용자입니다.")
            await self._lock(s, [blob])
            written = await asyncio.to_thread(self._write_blob, blob, data, uuid4().hex)
            try:
                pk = await s.scalar(sql("""
                    INSERT INTO work_file (user_id, file_name, mime_type, size_bytes, sha256, storage_path, parsed_path,
                                           status, uploaded_at, last_used_at, expires_at)
                    VALUES (:u, :n, :m, :b, :h, :p, :pp, 'uploaded', :t, :t, :e) RETURNING id"""),
                    {"u": user, "n": filename, "m": mime[:100], "b": len(data), "h": digest, "p": blob,
                     "pp": f"files/parsed/{Path(blob).name}.json", "t": when, "e": when + timedelta(days=UNUSED_DAYS)})
                if written:  # 파싱 뒤 지웠던 원본이 다시 생겼다
                    await s.execute(sql("UPDATE work_file SET original_deleted_at = NULL"
                                        " WHERE storage_path = :p AND deleted_at IS NULL"), {"p": blob})
                await s.commit()
            except BaseException:
                await s.rollback()
                if written:  # 잠금 안에서 새로 쓴 파일이라 이 파일을 가리키는 다른 연결은 없다
                    await asyncio.to_thread(self._remove_blob, blob)
                raise
        return {"file_id": f"{pk}{extension}", "filename": filename, "size_bytes": len(data)}

    async def locate(self, file_id: str, owner: str) -> tuple[dict, Path] | None:
        parsed = self._id(file_id)
        if parsed is None:
            return None
        async with self._sessions() as s:
            row = (await s.execute(sql("""
                SELECT w.id, w.file_name, w.size_bytes, w.storage_path FROM work_file w JOIN users u ON u.id = w.user_id
                WHERE w.id = :i AND u.login_id = :l AND w.deleted_at IS NULL"""),
                {"i": parsed[0], "l": owner})).first()
        if row is None or not row.storage_path or not row.storage_path.endswith(parsed[1]):
            return None
        path = self._readable(row.storage_path)
        if path is None:
            return None
        return {"file_id": f"{row.id}{parsed[1]}", "filename": row.file_name, "size_bytes": row.size_bytes}, path

    async def get_owned(self, file_id: str, owner: str) -> dict | None:
        found = await self.locate(file_id, owner)
        return found[0] if found else None

    async def touch(self, file_id: str, owner: str, *, now: float | None = None) -> None:
        parsed = self._id(file_id)
        if parsed is None:
            return
        when = self._when(now)
        async with self._sessions() as s:
            await s.execute(sql("""
                UPDATE work_file SET last_used_at = :t, expires_at = :e, status = 'ready'
                WHERE id = :i AND deleted_at IS NULL AND user_id = (SELECT id FROM users WHERE login_id = :l)"""),
                {"t": when, "e": when + timedelta(days=UNUSED_DAYS), "i": parsed[0], "l": owner})
            await s.commit()

    async def discard_original(self, original: Path, *, now: float | None = None) -> bool:
        """파싱본을 만든 뒤 원본만 지우고 원본 삭제 시각을 남긴다 (parse_doc). 지웠으면 True."""
        blob = self._blob_of(original)
        if blob is None:
            return False
        async with self._sessions() as s:
            await self._lock(s, [blob])
            dropped = await asyncio.to_thread(self._drop_original, blob)
            if dropped:
                await s.execute(sql("UPDATE work_file SET original_deleted_at = :t"
                                    " WHERE storage_path = :p AND deleted_at IS NULL AND original_deleted_at IS NULL"),
                                {"t": self._when(now), "p": blob})
            await s.commit()
        return dropped

    async def release(self, file_ids, owner: str, *, now: float | None = None) -> dict:
        ids = sorted({p[0] for p in map(self._id, file_ids) if p})
        if not ids:
            return {"released": 0, "files_deleted": 0}
        return await self._release(
            "id = ANY(:ids) AND user_id = (SELECT id FROM users WHERE login_id = :l)", {"ids": ids, "l": owner}, now)

    async def expire(self, days: int = UNUSED_DAYS, *, now: float | None = None) -> dict:
        when = self._when(now)
        return await self._release("last_used_at < :cut", {"cut": when - timedelta(days=days)}, now)

    async def _release(self, where: str, params: dict, now: float | None) -> dict:
        when = self._when(now)
        deleted = 0
        async with self._sessions() as s:
            try:
                blobs = (await s.execute(sql(f"SELECT DISTINCT storage_path FROM work_file"
                                             f" WHERE deleted_at IS NULL AND storage_path IS NOT NULL AND {where}"),
                                         params)).scalars().all()
                await self._lock(s, blobs)
                rows = (await s.execute(sql(f"""
                    UPDATE work_file SET deleted_at = :t, status = 'expired'
                    WHERE deleted_at IS NULL AND {where} RETURNING id, storage_path"""), {**params, "t": when})).all()
                for blob in sorted({row.storage_path for row in rows if row.storage_path}):
                    left = await s.scalar(sql("SELECT count(*) FROM work_file WHERE storage_path = :p AND deleted_at IS NULL"),
                                          {"p": blob})
                    if not left and await asyncio.to_thread(self._remove_blob, blob):  # 아무도 안 쓰게 됐다
                        deleted += 1
                        await s.execute(sql("UPDATE work_file SET original_deleted_at = :t"
                                            " WHERE storage_path = :p AND original_deleted_at IS NULL"), {"t": when, "p": blob})
                await s.commit()
            except BaseException:
                await s.rollback()
                raise
        return {"released": len(rows), "files_deleted": deleted}


_DB_FILE_ID = re.compile(r"(\d{1,18})(\.[a-z0-9]{1,10})")


ATTACHMENT_MARKER = "\n\n[사용자 첨부 파일 목록]\n"


def _attachment_note() -> str:
    """첨부는 DB 에 적재된 문서라 deepagents 기본 파일 도구(ls·read_file·grep 등)의 가상 파일 칸에는 없다.
    모르면 없는 경로를 뒤지다 모델 호출 한도를 쓴다 → 목록과 함께 읽는 도구를 알려 준다 (도구 이름은 도구 정의에서)."""
    from core.tools.attachment import ATTACHMENT_SPEC
    from core.tools.table_query import TABLE_QUERY_SPEC
    return (f"(첨부 파일은 파일 도구(ls·read_file·glob·grep)로는 보이지 않습니다. "
            f"{ATTACHMENT_SPEC.display_name}({ATTACHMENT_SPEC.name})에 file_id를 넘겨 읽고, "
            f"엑셀 같은 표에서 줄을 고르거나 세거나 계산할 때는 {TABLE_QUERY_SPEC.display_name}({TABLE_QUERY_SPEC.name})을 쓰세요.)\n")


def attachment_context(content: str, attachments: list[dict]) -> str:
    if not attachments:
        return content
    prompt = content.strip() or "첨부한 문서를 읽고 핵심 내용을 정리해 주세요."
    metadata = [{"file_id": item["file_id"], "filename": item["filename"]} for item in attachments]
    return prompt + ATTACHMENT_MARKER + _attachment_note() + json.dumps(metadata, ensure_ascii=False)


def split_attachment_context(content: str) -> tuple[str, list[dict]]:
    """attachment_context 의 반대: 저장된 질문을 화면용 글과 첨부 목록(file_id, filename)으로 나눈다."""
    text, marker, listing = content.partition(ATTACHMENT_MARKER)
    if not marker:
        return content, []
    try:
        files = json.loads(listing.rsplit("\n", 1)[-1])  # 목록은 늘 마지막 줄. 안내 줄이 없거나 문구가 달랐던 예전 대화도 읽힌다
    except ValueError:
        return content, []
    if not isinstance(files, list):
        return content, []
    return text, [{"file_id": str(f.get("file_id", "")), "filename": str(f.get("filename", ""))}
                  for f in files if isinstance(f, dict)]
