"""대화에 올린 첨부 파일과 그 주인 기록.

저장 구조 (12/06 결정)
- 실제 파일: 내용(sha256)이 같으면 하나만 둔다. files/{sha256}{확장자}, 파싱본은 files/parsed/{같은 이름}.json
- 연결 기록: 올린 사람·올린 번마다 한 줄 (uploads.sqlite3 의 uploads 표). 화면·툴이 쓰는 file_id 는 이 줄의 번호다.
  권한은 연결 기록으로 본다 → 같은 파일을 올렸어도 남의 file_id 로는 못 읽는다.
- 지우기: 연결 기록에 삭제 시각만 찍고 줄은 남긴다 (누가·언제·이름·sha256). 같은 실제 파일을 가리키는
  살아 있는 연결이 0개가 되면 그때 원본과 파싱본을 지운다.
- 지우는 때: 그 대화를 지울 때 (routers/chat.py), 연결이 30일 동안 안 쓰였을 때 (예약 작업 upload_cleanup).
  "쓰였다" = parse_doc 이 그 파일을 읽었다 (touch). 대화 기록 속 본문은 남긴다.
- 예전 방식(파일마다 {uuid}{확장자})으로 올린 파일도 그대로 읽히고, 같은 규칙으로 지워진다.
"""

import hashlib
import json
import logging
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from uuid import uuid4

log = logging.getLogger("uvicorn.error")

UNUSED_DAYS = 30  # 이 기간 동안 안 쓰인 연결은 지운다

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_ATTACHMENTS = 5
ALLOWED_EXTENSIONS = {
    ".hwp", ".hwpx", ".pdf", ".docx", ".xlsx", ".pptx", ".html", ".htm", ".eml",
    ".csv", ".tsv", ".md", ".markdown", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".gif", ".bmp",
}


class UploadStore:
    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory).resolve()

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

    def _path(self, blob: str) -> Path | None:
        """실제 파일 위치. 업로드 폴더 밖을 가리키면 None."""
        path = (self.directory / blob).resolve()
        return path if path.is_relative_to(self.directory) and path != self.directory else None

    @staticmethod
    def parsed_path(original: Path) -> Path:
        """파싱본 위치 (파서 입출력 계약: 원본 옆 parsed/{원본 이름}.json)."""
        return original.parent / "parsed" / f"{original.name}.json"

    def create(self, owner: str, filename: str, data: bytes, *, now: float | None = None) -> dict:
        filename = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
        if not filename or len(filename) > 200 or any(ord(char) < 32 for char in filename):
            raise ValueError("유효한 파일 이름을 사용해 주세요.")
        extension = Path(filename).suffix.lower()
        if extension not in ALLOWED_EXTENSIONS:
            raise ValueError("지원하는 문서·이미지 형식의 파일을 선택해 주세요.")
        if not data or len(data) > MAX_UPLOAD_BYTES:
            raise ValueError("파일은 비어 있지 않은 20MB 이하의 문서여야 합니다.")
        now = time.time() if now is None else now
        digest = hashlib.sha256(data).hexdigest()
        file_id = uuid4().hex + extension
        blob = f"files/{digest}{extension}"  # 확장자가 다르면 파서가 다르게 읽을 수 있어 따로 둔다
        path = self.directory / blob
        temporary = path.with_name(path.name + f".{file_id}.part")
        written = False
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                if not path.is_file():  # 같은 내용이 이미 있으면 다시 쓰지 않는다
                    path.parent.mkdir(parents=True, exist_ok=True)
                    temporary.write_bytes(data)
                    temporary.replace(path)
                    written = True
                connection.execute(
                    "INSERT INTO uploads (file_id, owner, filename, size_bytes, sha256, blob, uploaded_at, last_used_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (file_id, owner, filename, len(data), digest, blob, now, now))
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                temporary.unlink(missing_ok=True)
                if written:  # 잠금 안에서 새로 쓴 파일이라 이 파일을 가리키는 다른 연결은 없다
                    path.unlink(missing_ok=True)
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
        path = self._path(row["blob"])
        if path is None or not path.is_file():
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
                    path = self._path(blob)
                    if left or path is None:
                        continue  # 다른 사람(또는 내 다른 연결)이 아직 쓰는 파일
                    try:
                        path.unlink(missing_ok=True)
                        self.parsed_path(path).unlink(missing_ok=True)
                        deleted += 1
                    except OSError:  # 파일이 잠겨 있어도 기록은 지운 것으로 둔다
                        log.warning("첨부 파일을 지우지 못했습니다: %s", blob, exc_info=True)
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise
        return {"released": len(rows), "files_deleted": deleted}


ATTACHMENT_MARKER = "\n\n[사용자 첨부 파일 목록]\n"


def attachment_context(content: str, attachments: list[dict]) -> str:
    if not attachments:
        return content
    prompt = content.strip() or "첨부한 문서를 읽고 핵심 내용을 정리해 주세요."
    metadata = [{"file_id": item["file_id"], "filename": item["filename"]} for item in attachments]
    return prompt + ATTACHMENT_MARKER + json.dumps(metadata, ensure_ascii=False)


def split_attachment_context(content: str) -> tuple[str, list[dict]]:
    """attachment_context 의 반대: 저장된 질문을 화면용 글과 첨부 목록(file_id, filename)으로 나눈다."""
    text, marker, listing = content.partition(ATTACHMENT_MARKER)
    if not marker:
        return content, []
    try:
        files = json.loads(listing)
    except ValueError:
        return content, []
    if not isinstance(files, list):
        return content, []
    return text, [{"file_id": str(f.get("file_id", "")), "filename": str(f.get("filename", ""))}
                  for f in files if isinstance(f, dict)]
