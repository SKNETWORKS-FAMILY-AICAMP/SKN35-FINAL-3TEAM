"""시장 데이터 수집·적재 (관리자 쪽, 매일 아침). 에이전트가 아니라 예약 실행(평일 09:10)이나 명령으로 돈다.

1. ECOS 에서 USD·JPY·EUR·CNY 환율과 기준금리를 받는다 (계열은 ecos.SERIES 로 고정).
2. 받은 값을 바로 시장 DB 에 넣는다.
   - 직전 관측값보다 환율이 3% 넘게, 기준금리가 0.5%p 넘게 움직이면 보류(held)한다 (EXT-1).
     보류 값은 관리자가 화면에서 확인해 쓰기(승인) 또는 버리기를 고른다 (review_held).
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
            counts = {"status": item["status"], "accepted": 0, "held": 0, "corrected": 0, "unchanged": 0}
            if item["status"] == "error":
                counts["message"] = item.get("message", "")
            for when, value in _parse(item["rows"]) if item["status"] == "ok" else []:
                current = await store.accepted(spec.code, when)
                if current is not None and current == value:
                    counts["unchanged"] += 1
                    continue
                previous = await store.previous(spec.code, when)
                if previous is not None and excessive(spec, previous, value):
                    await store.insert(spec.code, when, value, "held", fetch_id,
                                       f"직전 관측값 {previous} 대비 급변 (보류)")
                    counts["held"] += 1
                    continue
                if current is not None:
                    await store.supersede(spec.code, when)
                    await store.insert(spec.code, when, value, "accepted", fetch_id, f"정정: 이전 값 {current}")
                    counts["corrected"] += 1
                else:
                    await store.insert(spec.code, when, value, "accepted", fetch_id, None)
                    counts["accepted"] += 1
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


class MemoryMarketStore:
    """테스트용 시장 DB (PgMarketStore 와 같은 메서드)."""

    def __init__(self) -> None:
        self.fetches: list[dict] = []
        self.values: list[dict] = []

    async def start_fetch(self, source, start, end) -> int:
        self.fetches.append({"id": len(self.fetches) + 1, "source": source, "status": "loading",
                             "requested": (start, end), "detail": {}, "error": None,
                             "fetched_at": datetime.now(timezone.utc)})
        return len(self.fetches)

    async def finish_fetch(self, fetch_id, status, detail, error) -> None:
        self.fetches[fetch_id - 1].update(status=status, detail=detail, error=error)

    async def accepted(self, code, when) -> Decimal | None:
        return next((v["value"] for v in self.values if v["code"] == code and v["date"] == when
                     and v["status"] == "accepted"), None)

    async def previous(self, code, when) -> Decimal | None:
        rows = [v for v in self.values if v["code"] == code and v["date"] < when and v["status"] == "accepted"]
        return max(rows, key=lambda v: v["date"])["value"] if rows else None

    async def insert(self, code, when, value, status, fetch_id, note) -> None:
        self.values.append({"id": len(self.values) + 1, "code": code, "date": when, "value": value, "status": status,
                            "fetch_id": fetch_id, "note": note, "created_at": datetime.now(timezone.utc)})

    async def supersede(self, code, when) -> None:
        for v in self.values:
            if v["code"] == code and v["date"] == when and v["status"] == "accepted":
                v["status"] = "superseded"

    async def rows(self, code, start, end) -> list:
        return [[v["date"].strftime("%Y%m%d"), str(v["value"])] for v in sorted(self.values, key=lambda v: v["date"])
                if v["code"] == code and start <= v["date"] <= end and v["status"] == "accepted"]

    async def sources(self, start, end) -> set[str]:
        ids = {v["fetch_id"] for v in self.values if v["status"] == "accepted" and start <= v["date"] <= end}
        return {f["source"] for f in self.fetches if f["id"] in ids}

    async def recent_fetches(self, limit: int) -> list[dict]:
        return [{"id": f["id"], "source": f["source"], "requested_start": f["requested"][0],
                 "requested_end": f["requested"][1], "status": f["status"], "detail": f["detail"],
                 "error": f["error"], "fetched_at": f["fetched_at"]} for f in reversed(self.fetches)][:limit]

    async def held_values(self) -> list[dict]:
        held = sorted((v for v in self.values if v["status"] == "held"), key=lambda v: (v["date"], v["code"]))
        return [self._held_row(v) for v in held]

    def _held_row(self, v: dict) -> dict:
        before = [o for o in self.values if o["code"] == v["code"] and o["date"] < v["date"] and o["status"] == "accepted"]
        current = next((o["value"] for o in self.values if o["code"] == v["code"] and o["date"] == v["date"]
                        and o["status"] == "accepted"), None)
        return {"id": v["id"], "series_code": v["code"], "obs_date": v["date"], "value": v["value"], "note": v["note"],
                "fetch_id": v["fetch_id"], "created_at": v["created_at"], "current": current,
                "previous": max(before, key=lambda o: o["date"])["value"] if before else None}

    async def review_held(self, value_id: int, approve: bool, note: str) -> dict | None:
        row = next((v for v in self.values if v["id"] == value_id and v["status"] == "held"), None)
        if row is None:
            return None
        if approve:
            await self.supersede(row["code"], row["date"])
        row.update(status="accepted" if approve else "superseded", note=note)
        return {"id": row["id"], "series_code": row["code"], "obs_date": row["date"], "status": row["status"]}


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

    async def accepted(self, code, when) -> Decimal | None:
        return await self._scalar("""SELECT value FROM market_value WHERE series_code = :c AND obs_date = :d
            AND status = 'accepted'""", {"c": code, "d": when})

    async def previous(self, code, when) -> Decimal | None:
        return await self._scalar("""SELECT value FROM market_value WHERE series_code = :c AND obs_date < :d
            AND status = 'accepted' ORDER BY obs_date DESC LIMIT 1""", {"c": code, "d": when})

    async def insert(self, code, when, value, status, fetch_id, note) -> None:
        await self._execute("""INSERT INTO market_value (series_code, obs_date, value, status, fetch_id, note)
            VALUES (:c, :d, :v, :s, :f, :n)""", {"c": code, "d": when, "v": value, "s": status, "f": fetch_id, "n": note})

    async def supersede(self, code, when) -> None:
        await self._execute("""UPDATE market_value SET status = 'superseded', superseded_at = now()
            WHERE series_code = :c AND obs_date = :d AND status = 'accepted'""", {"c": code, "d": when})

    async def rows(self, code, start, end) -> list:
        result = await self._all("""SELECT obs_date, value FROM market_value WHERE series_code = :c
            AND obs_date BETWEEN :a AND :b AND status = 'accepted' ORDER BY obs_date""", {"c": code, "a": start, "b": end})
        return [[r["obs_date"].strftime("%Y%m%d"), format(r["value"].normalize(), "f")] for r in result]

    async def sources(self, start, end) -> set[str]:
        """기간 안 accepted 값이 어디서 왔는지 (live·replay)."""
        result = await self._all("""SELECT DISTINCT f.source FROM market_value v JOIN market_fetch f ON f.id = v.fetch_id
            WHERE v.status = 'accepted' AND v.obs_date BETWEEN :a AND :b""", {"a": start, "b": end})
        return {r["source"] for r in result}

    async def recent_fetches(self, limit: int) -> list[dict]:
        return await self._all("""SELECT id, source, requested_start, requested_end, status, detail, error, fetched_at
            FROM market_fetch ORDER BY id DESC LIMIT :n""", {"n": limit})

    async def held_values(self) -> list[dict]:
        return await self._all("""SELECT v.id, v.series_code, v.obs_date, v.value, v.note, v.fetch_id, v.created_at,
            (SELECT a.value FROM market_value a WHERE a.series_code = v.series_code AND a.obs_date = v.obs_date
               AND a.status = 'accepted') AS current,
            (SELECT p.value FROM market_value p WHERE p.series_code = v.series_code AND p.obs_date < v.obs_date
               AND p.status = 'accepted' ORDER BY p.obs_date DESC LIMIT 1) AS previous
            FROM market_value v WHERE v.status = 'held' ORDER BY v.obs_date, v.series_code""", {})

    async def review_held(self, value_id: int, approve: bool, note: str) -> dict | None:
        """보류 값 확인. 승인 = 그날 기존 값을 정정 표시하고 이 값을 씀, 버림 = 정정 표시(쓰지 않음)로 남김. 한 트랜잭션."""
        from sqlalchemy import text

        async with self._sessions() as s:
            row = (await s.execute(text("""SELECT id, series_code, obs_date FROM market_value
                WHERE id = :i AND status = 'held' FOR UPDATE"""), {"i": value_id})).first()
            if row is None:
                return None
            if approve:
                await s.execute(text("""UPDATE market_value SET status = 'superseded', superseded_at = now()
                    WHERE series_code = :c AND obs_date = :d AND status = 'accepted'"""),
                                {"c": row.series_code, "d": row.obs_date})
            status = "accepted" if approve else "superseded"
            await s.execute(text(f"""UPDATE market_value SET status = :s, note = :n,
                superseded_at = {"NULL" if approve else "now()"} WHERE id = :i"""),
                            {"s": status, "n": note, "i": value_id})
            await s.commit()
        return {"id": row.id, "series_code": row.series_code, "obs_date": row.obs_date, "status": status}


class DbProvider:
    """시장 DB 의 accepted 값으로 조회한다. 직원의 조회·리포트는 수집·적재된 값만 쓴다."""

    mode = "db"

    def __init__(self, store) -> None:
        self.store = store

    async def fetch(self, series: Series, start: date, end: date) -> list:
        return await self.store.rows(series.code, start, end)

    async def notes(self, start: date, end: date) -> list[str]:
        """표에 쓰이는 최근 값(기준일 전 2주)이 기록 재생(시연용 수집)에서 왔으면 알린다."""
        notes = ["사내 시장 DB에 수집된 값입니다 (매일 아침 수집·검사를 통과한 값만)."]
        if "replay" in await self.store.sources(max(start, end - timedelta(days=14)), end):
            notes.append("시장 DB 값 중 시연용 기록 파일로 넣은 값이 있습니다. ECOS 실시간 응답이 아닙니다.")
        return notes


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
    result = asyncio.run(collect_and_load(collect_provider_from_env(), pg_store_from_env(), days=args.days))
    print(json.dumps(result, ensure_ascii=False, indent=1, default=str))
