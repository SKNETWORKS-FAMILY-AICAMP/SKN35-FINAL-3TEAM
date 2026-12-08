"""예약 실행 (services/scheduler.py, config/schedules.yaml)."""

from __future__ import annotations

from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from contracts.permission import Principal
from main import create_app
from permission import create_checker
from permission.approval import FutureApprovalHandler
from permission.audit import JsonlAuditLogger
from permission.policy import load_policy
from services.container import AppServices
from services.inbox import InboxStore
from services.scheduler import Scheduler, load_jobs, missed_today, next_run
from services.users import UserDirectory
from tests.fakes import ScriptedLLM
from tools.loans import LoanStore
from tools.maturity_alert import SendMaturityAlertTool
from tools.registry import SimpleToolRegistry

ROOT = Path(__file__).resolve().parents[1]
SEOUL = ZoneInfo("Asia/Seoul")
OFFICERS = ("E1001", "E1003", "E2001", "E2003")  # data/fixtures/loans_demo.json 의 담당자 (부서마다 2명)
PEOPLE = {**{o: Principal(o, ("member",), {"dept_id": 10 if o.startswith("E1") else 20, "security_grade": 2})
             for o in OFFICERS},
          "E0001": Principal("E0001", ("admin",), {"dept_id": 1, "security_grade": 5})}


def services(tmp_path):
    inbox = InboxStore(tmp_path / "inbox.sqlite3")
    rules, default = load_policy(ROOT / "config/permissions.yaml")
    return AppServices(
        llm=ScriptedLLM([]), tools=SimpleToolRegistry([SendMaturityAlertTool(LoanStore(ROOT / "data/fixtures/loans_demo.json"), inbox)]),
        checker=create_checker(rules=rules, default=default), approvals=FutureApprovalHandler(1),
        audit=JsonlAuditLogger(tmp_path / "audit.jsonl"), users=UserDirectory(PEOPLE), inbox=inbox,
    )


def test_jobs_run_on_weekdays_only():
    tz, jobs = load_jobs(ROOT / "config/schedules.yaml")
    assert [(j.id, j.at) for j in jobs] == [("market_collect", time(9, 10)), ("maturity_alert", time(9, 30)),
                                           ("upload_cleanup", time(9, 0))]
    friday_evening = datetime(2026, 11, 27, 18, 0, tzinfo=SEOUL)
    assert next_run(friday_evening, time(9, 30)) == datetime(2026, 11, 30, 9, 30, tzinfo=SEOUL)  # 월요일
    tuesday_morning = datetime(2026, 11, 24, 8, 0, tzinfo=SEOUL)
    assert next_run(tuesday_morning, time(9, 10)) == datetime(2026, 11, 24, 9, 10, tzinfo=SEOUL)


async def test_maturity_alert_goes_to_each_officer_once(tmp_path):
    svc = services(tmp_path)
    scheduler = Scheduler(svc, ROOT / "config/schedules.yaml")
    first = await scheduler.run_job("maturity_alert")
    assert first["status"] == "ok" and first["result"]["alerts"] == dict.fromkeys(OFFICERS, "보냄")
    assert [len(await svc.inbox.list(o)) for o in OFFICERS] == [1] * len(OFFICERS)
    again = await scheduler.run_job("maturity_alert", trigger="schedule")
    assert again["result"]["alerts"] == dict.fromkeys(OFFICERS, "이미 보냄")
    # 권한 검사·감사 기록: 담당자마다 두 번 실행
    assert (tmp_path / "audit.jsonl").read_text(encoding="utf-8").count('"send_maturity_alert"') == 2 * len(OFFICERS)


async def test_jobs_without_their_tools_are_skipped_not_crashed(tmp_path):
    scheduler = Scheduler(services(tmp_path), ROOT / "config/schedules.yaml")
    assert "skipped" in (await scheduler.run_job("market_collect"))["result"]


async def test_only_admin_sees_and_runs_jobs(tmp_path):
    svc = services(tmp_path)
    app = create_app(build=lambda: svc)
    app.state.services = svc
    app.state.scheduler = Scheduler(svc, ROOT / "config/schedules.yaml")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/admin/schedules", headers={"X-User-Id": "E1001"})).status_code == 403
        listing = (await client.get("/api/admin/schedules", headers={"X-User-Id": "E0001"})).json()
        assert [j["id"] for j in listing["jobs"]] == ["market_collect", "maturity_alert", "upload_cleanup"]
        ran = await client.post("/api/admin/schedules/maturity_alert/run", headers={"X-User-Id": "E0001"})
        assert ran.status_code == 200 and ran.json()["trigger"] == "manual"
        assert (await client.post("/api/admin/schedules/nope/run", headers={"X-User-Id": "E0001"})).status_code == 404


async def test_market_collect_goes_through_the_market_mcp_into_market_db(tmp_path):
    """09:10 수집은 MCP 의 collect_market_data 로 시장 DB 에 넣는다. 직원은 그 값을 조회·리포트에 쓴다."""
    from datetime import date

    from mcp import Client

    from market_mcp.collect import DbProvider, MemoryMarketStore, collect_and_load
    from market_mcp.ecos import ReplayProvider
    from market_mcp.server import build_server
    from market_mcp.service import MarketService
    from tools.market import MarketMCPConnection, MarketTool

    sample = ROOT / "mcp-servers/market/src/market_mcp/resources/ecos_delivery_sample.json"
    store = MemoryMarketStore()

    async def collector(days):
        return await collect_and_load(ReplayProvider(sample), store, days=days, today=date(2026, 11, 18))

    service = MarketService(DbProvider(store), today=lambda: date(2026, 11, 18))
    server = build_server(service, store, collector)
    connection = MarketMCPConnection("http://127.0.0.1:8002/mcp", client_factory=lambda: Client(server))
    svc = services(tmp_path)
    svc.tools = SimpleToolRegistry([MarketTool("market_snapshot", connection)])
    collected = await Scheduler(svc, ROOT / "config/schedules.yaml").run_job("market_collect")
    assert collected["status"] == "ok" and collected["result"]["status"] == "loaded"
    assert collected["result"]["detail"]["USD"]["accepted"] > 0
    history = await service.market_history("E1001", "2026-11-01", "2026-11-18")
    assert next(s for s in history["series"] if s["code"] == "USD")["rows"]


async def test_upload_cleanup_job_expires_unused_attachments(tmp_path):
    from services.uploads import UploadStore

    svc = services(tmp_path)
    svc.uploads = UploadStore(tmp_path / "uploads")
    item = svc.uploads.create("E1001", "a.md", b"# a", now=0)   # 아주 오래전에 올리고 안 씀
    result = await Scheduler(svc, ROOT / "config/schedules.yaml").run_job("upload_cleanup")
    assert result["status"] == "ok" and result["result"] == {"released": 1, "files_deleted": 1}
    assert svc.uploads.get_owned(item["file_id"], "E1001") is None


async def test_late_start_catches_up_market_collect_only(tmp_path):
    """서버가 평일 09:10 뒤에 켜지면 그날 시장 수집만 한 번 보충한다 (주말·이른 아침은 안 함)."""
    assert missed_today(datetime(2026, 12, 8, 14, 0, tzinfo=SEOUL), time(9, 10))       # 화요일 오후
    assert not missed_today(datetime(2026, 12, 8, 8, 0, tzinfo=SEOUL), time(9, 10))    # 아직 예약 전
    assert not missed_today(datetime(2026, 12, 6, 14, 0, tzinfo=SEOUL), time(9, 10))   # 토요일
    scheduler = Scheduler(services(tmp_path), ROOT / "config/schedules.yaml")
    done = await scheduler.catch_up(datetime(2026, 12, 8, 14, 0, tzinfo=SEOUL))
    assert list(done) == ["market_collect"] and done["market_collect"]["trigger"] == "catch_up"
    assert scheduler.get("maturity_alert").last_run is None and scheduler.get("upload_cleanup").last_run is None
    assert await scheduler.catch_up(datetime(2026, 12, 6, 14, 0, tzinfo=SEOUL)) == {}
