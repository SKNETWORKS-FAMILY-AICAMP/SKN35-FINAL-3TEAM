"""시장 데이터 수집·적재 (관리자 쪽, 매일 아침). 에이전트가 아니라 예약 실행(평일 09:10)이나 명령으로 돈다.

1. ECOS 에서 USD·JPY·EUR·CNY 환율과 기준금리를 받는다 (계열은 ecos.SERIES 로 고정).
2. 받은 값을 바로 시장 DB 에 넣는다.
   - 직전 관측값보다 환율이 3% 넘게, 기준금리가 0.5%p 넘게 움직이면 값은 그대로 쓰고 메모(급변)를 남긴다.
     (관리자는 수집만 한다. ECOS 공식 값이라 사람이 승인하는 단계를 두지 않는다.)
   - 같은 날짜에 이미 다른 값이 있으면 고치지 않고, 이전 값에 정정 표시(superseded)를 하고 새 값을 넣는다.
받은 기록(성공·빈 응답·오류)은 모두 market_fetch 에 남는다. 직원의 조회·리포트는 accepted 값만 쓴다.

명령: uv run --package market-mcp market-collect [--days 10]   (DATABASE_URL·ECOS_API_KEY 는 .env)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from .ecos import SERIES, MarketError, Series

FX_LIMIT_PCT = Decimal("3")  # EXT-1: 환율 변동률 한도 (%)
RATE_LIMIT_PT = Decimal("0.5")  # EXT-1: 기준금리 변동 한도 (%p)
COLLECTOR = "market_mcp.collect v2"


async def fetch_delivery(provider, start: date, end: date) -> dict:
    """계열마다 받아 하나의 전달 묶음으로. 계열 하나가 실패해도 나머지는 받는다 (실패도 기록한다)."""
    results = await asyncio.gather(*(provider.fetch(s, start, end) for s in SERIES), return_exceptions=True)
    series = []
    for spec, result in zip(SERIES, results):
        item = {"kind": spec.kind, "code": spec.code, "stat": spec.stat, "item": spec.item, "unit": spec.unit}
        if isinstance(result, Exception):
            item.update(status="error", message=str(result) if isinstance(result, MarketError) else "조회 실패", rows=[])
        else:
            item.update(status="ok" if result else "empty", message="", rows=[[str(r[0]), str(r[1])] for r in result])
        series.append(item)
    return {"meta": {"collector": COLLECTOR, "source": provider.mode,
                     "requested": {"start": start.strftime("%Y%m%d"), "end": end.strftime("%Y%m%d")},
                     "fetched_at": datetime.now(timezone.utc).isoformat()},
            "series": series}


def _parse(rows: list) -> list[tuple[date, Decimal]]:
    """형식이 맞는 행만 (날짜, 값). 같은 날짜가 서로 다른 값으로 두 번 오면 그 날짜는 쓰지 않는다."""
    seen: dict[date, Decimal | None] = {}
    for row in rows:
        try:
            raw, value = row
            when = date.fromisoformat(raw) if "-" in raw else datetime.strptime(raw, "%Y%m%d").date()
            amount = Decimal(str(value).replace(",", ""))
            if not amount.is_finite() or amount <= 0:
                continue
        except (ValueError, TypeError, InvalidOperation):
            continue
        seen[when] = amount if when not in seen or seen[when] == amount else None
    return sorted((when, amount) for when, amount in seen.items() if amount is not None)


def excessive(spec: Series, previous: Decimal, value: Decimal) -> bool:
    if spec.kind == "fx":
        return abs(value - previous) / previous * 100 > FX_LIMIT_PCT
    return abs(value - previous) > RATE_LIMIT_PT


def _requested(meta: dict) -> tuple[date, date]:
    start, end = meta["requested"]["start"], meta["requested"]["end"]
    return datetime.strptime(start, "%Y%m%d").date(), datetime.strptime(end, "%Y%m%d").date()


async def load_delivery(delivery: dict, store) -> dict:
    """받은 묶음 하나를 시장 DB 에 넣는다. 결과 요약을 돌려준다."""
    start, end = _requested(delivery["meta"])
    fetch_id = await store.start_fetch(delivery["meta"]["source"], start, end)
    detail: dict[str, dict] = {}
    try:
        for item in delivery["series"]:
            spec = next(s for s in SERIES if s.code == item["code"] and s.kind == item["kind"])
            counts = {"status": item["status"], "accepted": 0, "jump": 0, "corrected": 0, "unchanged": 0}
            if item["status"] == "error":
                counts["message"] = item.get("message", "")
            rows = _parse(item["rows"]) if item["status"] == "ok" else []
            if rows:
                # 계열마다 DB 를 한 번 읽고 한 번에 쓴다 (원격 DB 에서 행마다 오가면 첫 채우기가 몇 분 걸린다)
                known = await store.accepted_between(spec.code, rows[0][0], rows[-1][0])
                before = await store.previous(spec.code, rows[0][0])
                changes = []
                for when, value in rows:
                    current = known.get(when)
                    if current is not None and current == value:
                        counts["unchanged"] += 1
                        continue
                    earlier = [d for d in known if d < when]
                    previous = known[max(earlier)] if earlier else before
                    notes = []
                    if current is not None:
                        notes.append(f"정정: 이전 값 {current}")
                        counts["corrected"] += 1
                    else:
                        counts["accepted"] += 1
                    if previous is not None and excessive(spec, previous, value):
                        notes.append(f"직전 관측값 {previous} 대비 급변")
                        counts["jump"] += 1
                    changes.append({"when": when, "value": value, "note": " · ".join(notes) or None,
                                    "corrects": current is not None})
                    known[when] = value
                if changes:
                    await store.write(spec.code, changes, fetch_id)
            detail[spec.code] = counts
    except Exception as error:
        await store.finish_fetch(fetch_id, "error", detail, type(error).__name__)
        raise
    await store.finish_fetch(fetch_id, "loaded", detail, None)
    return {"fetch_id": fetch_id, "status": "loaded", "detail": detail}


async def collect_and_load(provider, store, *, days: int = 10, today: date | None = None) -> dict:
    """예약 실행 한 번: 최근 days 일을 받아 바로 적재한다."""
    end = today or datetime.now(ZoneInfo("Asia/Seoul")).date()
    return await load_delivery(await fetch_delivery(provider, end - timedelta(days=days), end), store)


class PgMarketStore:
    """PostgreSQL 시장 DB (마이그레이션 0014). sessions 는 비동기 SQLAlchemy 세션을 여는 함수."""

    def __init__(self, sessions) -> None:
        self._sessions = sessions

    async def _scalar(self, sql: str, args: dict, commit: bool = False):
        from sqlalchemy import text

        async with self._sessions() as s:
            value = await s.scalar(text(sql), args)
            if commit:
                await s.commit()
        return value

    async def _execute(self, sql: str, args: dict) -> None:
        from sqlalchemy import text

        async with self._sessions() as s:
            await s.execute(text(sql), args)
            await s.commit()

    async def _all(self, sql: str, args: dict) -> list[dict]:
        from sqlalchemy import text

        async with self._sessions() as s:
            return [dict(r._mapping) for r in (await s.execute(text(sql), args)).all()]

    async def start_fetch(self, source, start, end) -> int:
        return await self._scalar("""INSERT INTO market_fetch (source, requested_start, requested_end, status)
            VALUES (:s, :a, :b, 'loading') RETURNING id""", {"s": source, "a": start, "b": end}, commit=True)

    async def finish_fetch(self, fetch_id, status, detail, error) -> None:
        await self._execute("""UPDATE market_fetch SET status = :s, detail = CAST(:d AS JSONB), error = :e, loaded_at = now()
            WHERE id = :i""", {"s": status, "d": json.dumps(detail, ensure_ascii=False), "e": error, "i": fetch_id})

    async def accepted_between(self, code, start, end) -> dict[date, Decimal]:
        rows = await self._all("""SELECT obs_date, value FROM market_value WHERE series_code = :c
            AND obs_date BETWEEN :a AND :b AND status = 'accepted'""", {"c": code, "a": start, "b": end})
        return {r["obs_date"]: r["value"] for r in rows}

    async def previous(self, code, when) -> Decimal | None:
        return await self._scalar("""SELECT value FROM market_value WHERE series_code = :c AND obs_date < :d
            AND status = 'accepted' ORDER BY obs_date DESC LIMIT 1""", {"c": code, "d": when})

    async def write(self, code, changes: list[dict], fetch_id) -> None:
        """정정할 날짜는 이전 값을 superseded 로 돌리고, 새 값을 한 트랜잭션으로 넣는다."""
        from sqlalchemy import text

        corrected = [c["when"] for c in changes if c["corrects"]]
        async with self._sessions() as s:
            if corrected:
                await s.execute(text("""UPDATE market_value SET status = 'superseded', superseded_at = now()
                    WHERE series_code = :c AND obs_date = ANY(:ds) AND status = 'accepted'"""), {"c": code, "ds": corrected})
            await s.execute(text("""INSERT INTO market_value (series_code, obs_date, value, status, fetch_id, note)
                VALUES (:c, :d, :v, 'accepted', :f, :n)"""),
                [{"c": code, "d": c["when"], "v": c["value"], "f": fetch_id, "n": c["note"]} for c in changes])
            await s.commit()

    async def rows(self, code, start, end) -> list:
        result = await self._all("""SELECT obs_date, value FROM market_value WHERE series_code = :c
            AND obs_date BETWEEN :a AND :b AND status = 'accepted' ORDER BY obs_date""", {"c": code, "a": start, "b": end})
        return [[r["obs_date"].strftime("%Y%m%d"), format(r["value"].normalize(), "f")] for r in result]


class DbProvider:
    """시장 DB 의 accepted 값으로 조회한다. 직원의 조회·리포트는 수집·적재된 값만 쓴다."""

    mode = "db"

    def __init__(self, store) -> None:
        self.store = store

    async def fetch(self, series: Series, start: date, end: date) -> list:
        return await self.store.rows(series.code, start, end)

    async def notes(self, start: date, end: date) -> list[str]:
        return ["사내 시장 DB에 수집된 값입니다 (매일 아침 수집·검사를 통과한 값만)."]


class FillingProvider(DbProvider):
    """시장 DB 를 먼저 읽고, 요청한 끝 날짜까지 값이 비어 있으면 빈 구간만 ECOS 에서 받아 적재한 뒤 다시 읽는다.
    아침 예약 수집이 없어도 처음 찾는 사람이 한 번 채우고, 그 뒤로는 모두 같은 저장 값을 쓴다.
    주말·휴일이나 아직 고시 전이라 끝 날짜 값이 없는 건 정상이라, 같은 끝 날짜는 cooldown 안에 다시 받지 않는다.
    ECOS 가 실패해도 조회는 막지 않고 DB 에 있는 값으로 답하며, 실패 사유를 notes 에 남긴다."""

    def __init__(self, store, source, *, cooldown: timedelta = timedelta(minutes=30), now=None) -> None:
        super().__init__(store)
        self.source = source
        self.cooldown = cooldown
        self.now = now or (lambda: datetime.now(timezone.utc))
        self._lock = asyncio.Lock()
        self._tried: dict[date, datetime] = {}  # 끝 날짜 → 마지막으로 받아 본 때
        self.error: str | None = None  # 마지막으로 받아 오다 실패한 이유 (화면에 보여도 되는 문장)

    async def fetch(self, series: Series, start: date, end: date) -> list:
        rows = await self.store.rows(series.code, start, end)
        latest = datetime.strptime(rows[-1][0], "%Y%m%d").date() if rows else None
        if latest is None or latest < end:
            await self._fill(latest + timedelta(days=1) if latest else start, end)
            rows = await self.store.rows(series.code, start, end)
        return rows

    async def _fill(self, start: date, end: date) -> None:
        async with self._lock:  # 계열 다섯 개가 동시에 와도 ECOS 는 한 번만 부른다
            tried = self._tried.get(end)
            if tried is not None and self.now() - tried < self.cooldown:
                return
            self._tried[end] = self.now()
            try:
                result = await load_delivery(await fetch_delivery(self.source, start, end), self.store)
                failed = {code: (d.get("message") or "조회 실패").rstrip(".") for code, d in result["detail"].items() if d.get("status") == "error"}
                self.error = (f"ECOS에서 {', '.join(failed)} 값을 받지 못했습니다 ({next(iter(failed.values()))})"
                              if failed else None)
            except Exception as error:  # noqa: BLE001 — 받아 오기 실패로 조회까지 막지 않는다
                self.error = str(error).rstrip(".") if isinstance(error, MarketError) else "ECOS 값을 받아 저장하지 못했습니다"

    async def notes(self, start: date, end: date) -> list[str]:
        base = ["사내 시장 DB에 저장된 값입니다 (없는 날짜는 조회할 때 한국은행 ECOS에서 받아 저장)."]
        return base + ([f"{self.error}. DB에 있는 값으로 답했습니다."] if self.error else [])


def pg_store_from_env() -> PgMarketStore:
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise MarketError("DATABASE_URL 이 없어 시장 DB 에 연결할 수 없습니다.")
    return PgMarketStore(async_sessionmaker(create_async_engine(url, pool_pre_ping=True), expire_on_commit=False))


def main() -> None:
    """명령으로 한 번 수집·적재한다 (예약 실행이 하는 일과 같다)."""
    from .ecos import collect_provider_from_env

    parser = argparse.ArgumentParser(description="ECOS 금리·환율을 받아 시장 DB 에 적재")
    parser.add_argument("--days", type=int, default=10, help="오늘부터 며칠 전까지 받을지 (기본 10)")
    args = parser.parse_args()
    # Windows 기본 루프로는 psycopg 가 DB 에 붙지 못한다 (server.py 의 main 과 같은 이유)
    result = asyncio.run(collect_and_load(collect_provider_from_env(), pg_store_from_env(), days=args.days),
                         loop_factory=asyncio.SelectorEventLoop)
    print(json.dumps(result, ensure_ascii=False, indent=1, default=str))
