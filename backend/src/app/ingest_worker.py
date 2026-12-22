"""적재 워커: 올라온 문서를 파싱 → 청킹 → 임베딩 → DB 에 넣는다. API 서버와 따로 띄운다 (backend 폴더에서):

    uv run python -m app.ingest_worker                      # 채팅 첨부를 먼저, 그다음 사내 문서
    uv run python -m app.ingest_worker --only attachment    # 큰 사내 문서가 첨부를 막지 않게 하나 더 띄울 때

- 파서는 워커 안에서도 별도 프로세스다 (knowledge/ingestion/parser_process.py). 파서가 죽으면 그 문서만 다시 하고, 또 죽으면 실패로 남긴다.
- 워커가 꺼져도 작업은 DB 에 남는다. heartbeat 가 끊긴 작업은 다음 워커가 이어받는다.
- 첨부 공유 판단(AI)과 30일 지난 첨부 지우기도 여기서 한다.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import json
import logging
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import and_, or_, select, update

from app.services.attachments import expire, now
from app.services.doc_intake import ATTACHMENT_PRIORITY
from app.services.share_check import check_pending
from core.safeguard import Judge, judge_for, screen_chunks
from db.engine import dispose_engine, session_scope
from db.models import AuditLog, Chunk, Doc, DocFile, DocVersion, IngestJob
from knowledge.ingestion.indexer import build_chunks, replace_chunks
from knowledge.ingestion.parser_process import ParserCrashed, ParserProcess

log = logging.getLogger("ingest")

MAX_ATTEMPTS = 2
HEARTBEAT_SECONDS = 20
LEASE = timedelta(seconds=120)  # 이만큼 heartbeat 가 없으면 워커가 꺼진 것으로 본다
POLL_SECONDS = 2
CLEANUP_SECONDS = 3600


@dataclass(frozen=True)
class Job:
    id: int
    version_id: int
    attempts: int
    file_name: str


def _lane(only: str | None):
    if only == "attachment":
        return IngestJob.priority == ATTACHMENT_PRIORITY
    if only == "library":
        return IngestJob.priority != ATTACHMENT_PRIORITY
    return True


async def claim(sessions, only: str | None = None) -> Job | None:
    """할 일 하나를 맡는다. 워커가 여럿이어도 같은 일을 둘이 맡지 않는다 (SKIP LOCKED)."""
    stale = and_(IngestJob.status == "running", IngestJob.heartbeat_at < now() - LEASE)
    async with sessions() as session:
        row = (await session.execute(
            select(IngestJob, DocVersion.file_name).join(DocVersion, DocVersion.id == IngestJob.doc_version_id)
            .where(or_(IngestJob.status == "queued", stale), _lane(only))
            .order_by(IngestJob.priority, IngestJob.id).limit(1).with_for_update(skip_locked=True, of=IngestJob))).first()
        if row is None:
            return None
        job, file_name = row
        job.status, job.heartbeat_at = "running", now()
        job.attempts += 1
        claimed = Job(job.id, job.doc_version_id, job.attempts, file_name)
        await session.commit()
    if claimed.attempts > MAX_ATTEMPTS:  # 워커가 두 번 다 도중에 꺼진 문서
        await _fail(sessions, claimed, "문서를 읽는 중에 프로그램이 계속 멈췄습니다.")
        return await claim(sessions, only)
    return claimed


async def _mine(session, job: Job) -> IngestJob | None:
    """아직 내 작업인지. 첨부를 지웠거나 다른 워커가 이어받았으면 None."""
    return await session.scalar(select(IngestJob).where(
        IngestJob.id == job.id, IngestJob.status == "running", IngestJob.attempts == job.attempts).with_for_update())


async def _fail(sessions, job: Job, reason: str) -> None:
    async with sessions() as session:
        row = await _mine(session, job)
        if row is not None:
            row.status, row.error, row.finished_at = "failed", reason[:1000], now()
            await session.execute(update(DocVersion).where(DocVersion.id == job.version_id).values(status="failed"))
            await session.commit()


async def _retry_or_fail(sessions, job: Job, reason: str) -> None:
    if job.attempts >= MAX_ATTEMPTS:
        return await _fail(sessions, job, reason)
    async with sessions() as session:
        row = await _mine(session, job)
        if row is not None:
            row.status = "queued"
            await session.commit()


@contextlib.asynccontextmanager
async def _heartbeat(sessions, job: Job):
    async def beat() -> None:
        while True:
            await asyncio.sleep(HEARTBEAT_SECONDS)
            try:
                async with sessions() as session:
                    await session.execute(update(IngestJob).where(
                        IngestJob.id == job.id, IngestJob.attempts == job.attempts).values(heartbeat_at=now()))
                    await session.commit()
            except Exception:
                log.warning("heartbeat 실패", exc_info=True)

    task = asyncio.create_task(beat())
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def run_job(sessions, job: Job, parser, embedder, judge: Judge | None = None) -> None:
    """judge: 청크마다 지시문 판정 (config/safeguard.yaml 의 ingest_check). None 이면 하지 않는다."""
    async with _heartbeat(sessions, job):
        try:
            async with sessions() as session:
                data = await session.scalar(select(DocFile.content).where(
                    DocFile.doc_version_id == job.version_id, DocFile.kind == "original"))
            if data is None:
                return  # 그 사이 지운 첨부
            result = await asyncio.to_thread(parser.parse, data, job.file_name)
            if result.status not in ("ok", "partial"):  # 암호 문서·지원하지 않는 형식 등은 다시 해도 같다
                return await _fail(sessions, job, result.reason or "문서를 읽지 못했습니다.")
            parsed = result.to_dict(job.version_id, include_docling=False)
            chunks = await asyncio.to_thread(build_chunks, parsed, embedder)
            if not chunks:
                return await _fail(sessions, job, "문서에서 글자를 찾지 못했습니다.")
            flags, screened = await screen_chunks(judge, [c["content"] for c in chunks])
            await _save(sessions, job, result, parsed, chunks, flags, screened)
        except ParserCrashed as error:
            log.error("파서가 멈춤: 작업 %s (%d번째)", job.id, job.attempts)
            await _retry_or_fail(sessions, job, str(error))
        except Exception:
            log.exception("적재 실패: 작업 %s (%d번째)", job.id, job.attempts)
            await _retry_or_fail(sessions, job, "문서를 저장하는 중 문제가 생겼습니다.")


async def _save(sessions, job: Job, result, parsed: dict, chunks: list[dict],
                flags: list[str | None] | None = None, screened: dict | None = None) -> None:
    body = json.dumps(parsed, ensure_ascii=False).encode("utf-8")
    async with sessions() as session:
        row = await _mine(session, job)
        if row is None:
            return
        version = await session.get(DocVersion, job.version_id)
        doc = await session.get(Doc, version.doc_id)
        await replace_chunks(session, doc, version, chunks)
        for code in {f for f in flags or () if f}:  # 지시문 판정에 걸린 청크 표시 (검색에서 뺀다, core/safeguard.hide_flagged)
            await session.execute(update(Chunk).where(Chunk.doc_version_id == version.id, Chunk.chunk_index.in_(
                [c["chunk_index"] for c, f in zip(chunks, flags) if f == code])).values(flagged=code))
        version.safeguard = screened
        if screened and screened["flagged"]:
            session.add(AuditLog(event_type="prompt_risk", user_id=doc.owner_user_id, target_type="doc", target_id=doc.id,
                                 context={"doc_version_id": version.id, **screened}))
        await session.merge(DocFile(
            doc_version_id=version.id, kind="parsed", file_name=f"{version.file_name}.json"[:255],
            mime_type="application/json", size_bytes=len(body), sha256=hashlib.sha256(body).hexdigest(), content=body))
        # partial: 못 읽은 쪽이 남았다 → 올린 사람이 확인하기 전에는 검색·답에 쓰지 않는다 (상태가 ready 인 것만 읽는다)
        version.status = "ready" if result.status == "ok" else "partial"
        row.status, row.finished_at, row.error = "done", now(), result.reason or None
        row.pages, row.missing_pages = result.pages, list(result.missing_pages) or None
        await session.commit()
    log.info("적재 끝: 작업 %s, 청크 %d개, %s", job.id, len(chunks), result.status)


async def _forever(name: str, step: Callable[[], Awaitable[bool]], idle: float) -> None:
    """step 을 되풀이한다. 할 일이 없으면(False) 쉰다. DB 가 잠깐 끊겨도 워커는 계속 돈다."""
    while True:
        try:
            busy = await step()
        except Exception:
            log.exception("%s 중 오류", name)
            busy = False
        if not busy:
            await asyncio.sleep(idle)


async def serve(only: str | None = None, sessions=session_scope) -> None:
    from knowledge.ingestion.embedders import KureEmbedder

    parser = ParserProcess()
    embedder = await asyncio.to_thread(KureEmbedder)
    judge = judge_for("ingest_check")

    async def ingest() -> bool:
        job = await claim(sessions, only)
        if job is None:
            return False
        await run_job(sessions, job, parser, embedder, judge)
        return True

    async def clean() -> bool:
        async with sessions() as session:
            count = await expire(session)
            await session.commit()
        if count:
            log.info("30일 동안 안 쓴 첨부 %d개를 지웠습니다", count)
        return False

    log.info("적재 워커 시작 (%s)", only or "전체")
    try:
        await asyncio.gather(
            _forever("적재", ingest, POLL_SECONDS),
            _forever("공유 판단", lambda: check_pending(sessions), POLL_SECONDS),
            _forever("첨부 정리", clean, CLEANUP_SECONDS),
        )
    finally:
        parser.close()
        await dispose_engine()


def main() -> None:
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("--only", choices=("attachment", "library"), help="이 종류만 처리")
    only = args.parse_args().only
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    load_dotenv(Path(__file__).resolve().parents[3] / ".env")
    loop = asyncio.SelectorEventLoop if sys.platform == "win32" else None  # psycopg 는 윈도에서 selector 루프가 필요하다
    with contextlib.suppress(KeyboardInterrupt), asyncio.Runner(loop_factory=loop) as runner:
        runner.run(serve(only))


if __name__ == "__main__":
    main()
