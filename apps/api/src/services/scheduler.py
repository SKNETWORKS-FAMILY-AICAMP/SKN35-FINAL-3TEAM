"""예약 실행 (유즈케이스의 시간 액터). config/schedules.yaml 의 작업을 평일 정해진 시각에 돌린다.

- market_collect  09:10  금리·환율 수집. 시장 MCP 의 collect_market_data 를 불러 시장 DB 에 넣는다
                         (ECOS 인증키·시장 DB 연결은 MCP 프로세스에만). 직원은 이 값으로 조회·리포트를 만든다
- maturity_alert  09:30  UC-03 대출 만기 알림. 담당자마다 send_maturity_alert 를 그 담당자 권한으로 부른다
                         (안내 문장 없이 목록만. 같은 기준일·기간 알림은 다시 만들지 않는다)
- upload_cleanup  09:00  대화 첨부 정리. 30일 동안 안 쓰인 연결을 지우고, 아무도 안 쓰는 원본·파싱본을 지운다
                         (툴 호출 없음. 대화 기록은 남긴다)

툴 호출은 모두 권한 검사(ALLOW 일 때만)와 감사 기록을 거친다. 승인(ASK)이 필요한 툴은 예약 실행에서 부르지 않는다.
SCHEDULER_ENABLED=true 일 때만 시각에 맞춰 돈다. 관리자는 언제든 run_job 으로 바로 돌릴 수 있다 (routers/schedules.py).
서버가 평일 09:10 뒤에 켜지면 그날 놓친 시장 수집을 켜질 때 한 번 돌린다 (catch_up).
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

from contracts.permission import AuditRecord, Decision, PermissionResult, Principal, ToolCall

log = logging.getLogger("uvicorn.error")

COLLECT_TIMEOUT = 300  # 초. 수집·적재는 ECOS 응답 + 원격 시장 DB 에 값마다 넣느라 25초를 넘길 수 있다


@dataclass
class Job:
    id: str
    name: str
    at: time
    options: dict[str, Any] = field(default_factory=dict)
    last_run: dict | None = None


def load_jobs(path: Path) -> tuple[ZoneInfo, list[Job]]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    jobs = []
    for item in raw.get("jobs", []):
        hour, minute = (int(part) for part in str(item["at"]).split(":"))
        options = {k: v for k, v in item.items() if k not in ("id", "name", "at")}
        jobs.append(Job(item["id"], item.get("name", item["id"]), time(hour, minute), options))
    return ZoneInfo(raw.get("timezone", "Asia/Seoul")), jobs


def next_run(now: datetime, at: time) -> datetime:
    """now 뒤의 첫 평일 at 시각."""
    candidate = datetime.combine(now.date(), at, tzinfo=now.tzinfo)
    if candidate <= now:
        candidate += timedelta(days=1)
    while candidate.weekday() >= 5:  # 토·일 건너뜀
        candidate += timedelta(days=1)
    return candidate


def missed_today(now: datetime, at: time) -> bool:
    """오늘이 평일이고 예약 시각(at)이 이미 지났는가 (서버가 그 시각에 꺼져 있었으면 놓친 것)."""
    return now.weekday() < 5 and now.time() >= at


# 서버가 아침 예약 시각 뒤에 켜지면 다시 돌리는 작업. 시장 수집만: 같은 값은 다시 넣지 않아 여러 번 돌아도 안전하다
# (리포트·만기 알림은 사람에게 결과가 가므로 보충하지 않는다).
CATCH_UP_JOBS = ("market_collect",)


class Scheduler:
    def __init__(self, svc, path: Path) -> None:
        self.svc = svc
        self.tz, self.jobs = load_jobs(path)
        self._task: asyncio.Task | None = None
        self._catch_up_task: asyncio.Task | None = None
        self._locks: dict[str, asyncio.Lock] = {job.id: asyncio.Lock() for job in self.jobs}

    def status(self) -> list[dict]:
        now = datetime.now(self.tz)
        return [{"id": job.id, "name": job.name, "at": job.at.strftime("%H:%M"),
                 "next_run": next_run(now, job.at).isoformat(), "last_run": job.last_run} for job in self.jobs]

    def get(self, job_id: str) -> Job | None:
        return next((job for job in self.jobs if job.id == job_id), None)

    async def run_job(self, job_id: str, *, trigger: str = "manual") -> dict:
        job = self.get(job_id)
        if job is None:
            raise KeyError(job_id)
        async with self._locks[job.id]:  # 같은 작업이 겹쳐 돌지 않게
            started = datetime.now(self.tz)
            try:
                result = await getattr(self, "_" + job.id)(job)
                status = "ok"
            except Exception as error:  # 작업 하나가 죽어도 예약 실행은 계속된다
                log.warning("예약 작업 실패 (%s)", job.id, exc_info=True)
                result, status = {"error": f"{type(error).__name__}: {error}"[:300]}, "error"
            job.last_run = {"trigger": trigger, "started_at": started.isoformat(), "status": status, "result": result}
            log.info("예약 작업 %s (%s): %s", job.id, trigger, status)
            return job.last_run

    # ── 작업 ──────────────────────────────────────────

    async def _market_collect(self, job: Job) -> dict:
        """시장 MCP 의 collect_market_data 를 부른다. ECOS 인증키·시장 DB 연결은 MCP 프로세스에만 있다."""
        from tools.market import call_market

        tool = await self.svc.tools.get("market_snapshot")
        connection = getattr(tool, "connection", None)
        if connection is None:
            return {"skipped": "시장 MCP(MARKET_MCP_URL)가 연결되어 있지 않습니다."}
        return await call_market(connection, "collect_market_data", {"days": int(job.options.get("days", 10))},
                                 timeout=COLLECT_TIMEOUT)

    async def _maturity_alert(self, job: Job) -> dict:
        tool = await self.svc.tools.get("send_maturity_alert")
        if tool is None:
            return {"skipped": "send_maturity_alert 도구가 등록되어 있지 않습니다."}
        results = {}
        for officer in await asyncio.to_thread(tool.loans.officers):
            principal = self._principal(officer)
            if principal is None:
                results[officer] = "없는 사용자"
                continue
            out = await self._call(tool, principal, {"days": int(job.options.get("days", 30))}, job.id)
            data = out.get("data") or {}
            results[officer] = ("보냄" if data.get("sent") else "이미 보냄" if data.get("already_sent")
                                else data.get("message") or out.get("error", "실패"))
        return {"alerts": results}

    # ── 도우미 ────────────────────────────────────────

    def _principal(self, user_id: str) -> Principal | None:
        return self.svc.users.get(user_id)

    async def _call(self, tool, principal: Principal, arguments: dict, job_id: str) -> dict:
        """권한 검사 → (ALLOW 일 때만) 실행 → 감사 기록. 채팅 하네스와 같은 순서 (SYS-07)."""
        call = ToolCall(f"schedule_{uuid.uuid4().hex[:12]}", tool.spec.name, arguments, principal,
                        f"schedule-{job_id}", None, None)
        from dataclasses import replace

        from permission.context import build_context

        call = replace(call, context=await build_context(call, tool.spec))  # 채팅과 같은 판정 속성 (툴 효과·환경)
        if tool.spec.effect == "send":  # 예약 실행은 사람 승인을 받을 수 없어 발송하지 않는다 (라벨·받는 사람도 모른다)
            verdict = PermissionResult(Decision.DENY, "예약 실행에서는 발송 도구를 쓸 수 없습니다.", "schedule-no-send")
            await self.svc.audit.log(AuditRecord(call, verdict, executed=False))
            return {"error": f"권한 판정 {verdict.decision.value}: {verdict.reason}"}
        verdict = await self.svc.checker.check(call)
        if verdict.decision is not Decision.ALLOW:
            await self.svc.audit.log(AuditRecord(call, verdict, executed=False))
            return {"error": f"권한 판정 {verdict.decision.value}: {verdict.reason}"}
        out = await tool.run(call)
        await self.svc.audit.log(AuditRecord(call, verdict, executed=True, tool_ok=out.ok))
        return {"ok": out.ok, "data": out.data, "error": None if out.ok else out.content}

    async def _upload_cleanup(self, job: Job) -> dict:
        """대화 첨부 중 days 일 동안 안 쓰인 연결을 지운다. 아무도 안 쓰게 된 원본·파싱본도 지운다 (services/uploads.py)."""
        from services.uploads import store_call

        return await store_call(self.svc.uploads.expire, int(job.options.get("days", 30)))

    # ── 시각에 맞춰 돌기 ───────────────────────────────

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="scheduler")
            self._catch_up_task = asyncio.create_task(self.catch_up(), name="scheduler-catch-up")
            log.info("예약 실행 시작: %s", ", ".join(f"{j.id} {j.at:%H:%M}" for j in self.jobs))

    async def catch_up(self, now: datetime | None = None) -> dict:
        """켜질 때 오늘 이미 지난 수집 작업을 한 번 돌린다 (아침에 서버가 꺼져 있어도 그날 자료가 들어가게)."""
        now = now or datetime.now(self.tz)
        done = {}
        for job in self.jobs:
            if job.id in CATCH_UP_JOBS and missed_today(now, job.at):
                done[job.id] = await self.run_job(job.id, trigger="catch_up")
        return done

    async def stop(self) -> None:
        for name in ("_catch_up_task", "_task"):
            task = getattr(self, name)
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                setattr(self, name, None)

    async def _loop(self) -> None:
        while self.jobs:
            now = datetime.now(self.tz)
            wake, job = min(((next_run(now, job.at), job) for job in self.jobs), key=lambda pair: pair[0])
            await asyncio.sleep(max(0.0, (wake - datetime.now(self.tz)).total_seconds()))
            await self.run_job(job.id, trigger="schedule")
            await asyncio.sleep(1)  # 같은 시각을 두 번 잡지 않게


def scheduler_from_env(svc) -> Scheduler | None:
    path = Path(os.environ.get("SCHEDULES_PATH", "config/schedules.yaml"))
    if not path.is_file():
        return None
    return Scheduler(svc, path)
