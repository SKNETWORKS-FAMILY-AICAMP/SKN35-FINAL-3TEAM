"""UC-02 시장 데이터 수집·적재 (mcp-servers/market/src/market_mcp/collect.py).

관리자 쪽이 매일 아침 ECOS 에서 받아 시장 DB 에 넣고, 급변 값은 보류해 관리자가 승인·버리기를 고른다.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from market_mcp.collect import DbProvider, MemoryMarketStore, collect_and_load
from market_mcp.ecos import ReplayProvider
from market_mcp.service import MarketService

SAMPLE = Path(__file__).resolve().parents[1] / "mcp-servers/market/src/market_mcp/resources/ecos_delivery_sample.json"


class Rows:
    """계열마다 정해 둔 행을 돌려주는 가짜 ECOS."""

    mode = "live"

    def __init__(self, rows: dict[str, list], fail: set[str] = frozenset()):
        self.rows, self.fail = rows, fail

    async def fetch(self, series, start, end):
        if series.code in self.fail:
            raise RuntimeError("down")
        return self.rows.get(series.code, [])


async def test_collect_loads_values_and_keeps_every_fetch_record():
    store = MemoryMarketStore()
    provider = Rows({"USD": [["20261117", "1,330.0"], ["20261118", "1338.8"]], "기준금리": [["20261118", "2.50"]]},
                    fail={"EUR"})
    result = await collect_and_load(provider, store, today=date(2026, 11, 18))
    assert result["status"] == "loaded"
    assert result["detail"]["USD"]["accepted"] == 2 and result["detail"]["기준금리"]["accepted"] == 1
    assert result["detail"]["EUR"]["status"] == "error" and result["detail"]["JPY"]["status"] == "empty"
    assert await store.accepted("USD", date(2026, 11, 18)) == Decimal("1338.8")
    [fetch] = await store.recent_fetches(10)
    assert fetch["status"] == "loaded" and fetch["source"] == "live" and fetch["detail"]["EUR"]["status"] == "error"


async def test_sudden_move_is_held_and_correction_keeps_the_old_value():
    store = MemoryMarketStore()
    await collect_and_load(Rows({"USD": [["20261117", "1330"]], "기준금리": [["20261117", "2.50"]]}), store,
                           today=date(2026, 11, 17))
    # 환율 +5%, 기준금리 +1%p → 보류 (EXT-1)
    held = await collect_and_load(Rows({"USD": [["20261118", "1400"]], "기준금리": [["20261118", "3.50"]]}), store,
                                  today=date(2026, 11, 18))
    assert held["detail"]["USD"]["held"] == 1 and held["detail"]["기준금리"]["held"] == 1
    assert await store.accepted("USD", date(2026, 11, 18)) is None
    # 같은 날짜의 다른 값 → 이전 값은 정정 표시만, 새 값을 쓴다
    corrected = await collect_and_load(Rows({"USD": [["20261117", "1331"]]}), store, today=date(2026, 11, 18))
    assert corrected["detail"]["USD"]["corrected"] == 1
    old = [v for v in store.values if v["code"] == "USD" and v["date"] == date(2026, 11, 17)]
    assert [v["status"] for v in old] == ["superseded", "accepted"] and old[1]["value"] == Decimal("1331")
    # 같은 값은 다시 넣지 않는다
    again = await collect_and_load(Rows({"USD": [["20261117", "1331"]]}), store, today=date(2026, 11, 18))
    assert again["detail"]["USD"]["unchanged"] == 1 and len(store.values) == len(old) + 3


async def _store_with_held_usd() -> MemoryMarketStore:
    store = MemoryMarketStore()
    await collect_and_load(Rows({"USD": [["20261117", "1330"]]}), store, today=date(2026, 11, 17))
    await collect_and_load(Rows({"USD": [["20261118", "1400"]]}), store, today=date(2026, 11, 18))
    return store


async def test_admin_sees_held_value_with_previous_and_approves_it():
    store = await _store_with_held_usd()
    [held] = await store.held_values()
    assert (held["series_code"], held["obs_date"], held["value"]) == ("USD", date(2026, 11, 18), Decimal("1400"))
    assert held["previous"] == Decimal("1330") and held["current"] is None and "급변" in held["note"]
    done = await store.review_held(held["id"], True, "승인 (관리자 admin)")
    assert done["status"] == "accepted"
    assert await store.accepted("USD", date(2026, 11, 18)) == Decimal("1400") and await store.held_values() == []
    assert await store.review_held(held["id"], True, "다시") is None  # 이미 확인한 값


async def test_discarded_held_value_is_never_served():
    store = await _store_with_held_usd()
    [held] = await store.held_values()
    assert (await store.review_held(held["id"], False, "버림"))["status"] == "superseded"
    assert await store.accepted("USD", date(2026, 11, 18)) is None
    assert await store.rows("USD", date(2026, 11, 1), date(2026, 11, 30)) == [["20261117", "1330"]]
    kept = next(v for v in store.values if v["id"] == held["id"])
    assert kept["note"] == "버림"  # 버린 값도 기록은 남는다


async def test_approving_held_value_supersedes_that_days_value():
    store = await _store_with_held_usd()
    await store.insert("USD", date(2026, 11, 18), Decimal("1335"), "accepted", 2, None)  # 그날 따로 들어온 값
    [held] = await store.held_values()
    assert held["current"] == Decimal("1335")
    await store.review_held(held["id"], True, "승인")
    statuses = [v["status"] for v in store.values if v["date"] == date(2026, 11, 18)]
    assert sorted(statuses) == ["accepted", "superseded"]
    assert await store.accepted("USD", date(2026, 11, 18)) == Decimal("1400")


async def test_report_reads_only_loaded_values_from_market_db():
    store = MemoryMarketStore()
    await collect_and_load(ReplayProvider(SAMPLE), store, days=400, today=date(2026, 11, 18))
    service = MarketService(DbProvider(store), today=lambda: date(2026, 11, 18))
    snapshot = await service.market_snapshot("E1001", "2026-11-18")
    usd = next(row for row in snapshot["fx"] if row["code"] == "USD")
    assert snapshot["mode"] == "db" and usd["actual_date"] <= "2026-11-18" and not usd.get("missing")
    assert any("시장 DB" in w for w in snapshot["warnings"]) and any("시연용" in w for w in snapshot["warnings"])


async def test_same_values_from_live_are_not_reloaded():
    store = MemoryMarketStore()
    await collect_and_load(ReplayProvider(SAMPLE), store, days=10, today=date(2026, 11, 18))
    provider = DbProvider(store)
    assert any("시연용" in n for n in await provider.notes(date(2026, 1, 1), date(2026, 11, 18)))
    # 같은 값을 ECOS 실시간 응답으로 다시 받아도 값은 그대로 (unchanged)
    window = (date(2026, 11, 1), date(2026, 11, 18))
    live = {code: await store.rows(code, *window) for code in ("USD", "JPY", "EUR", "CNY", "기준금리")}
    result = await collect_and_load(Rows(live), store, days=20, today=date(2026, 11, 18))
    assert result["detail"]["USD"]["accepted"] == 0 and result["detail"]["USD"]["unchanged"] > 0


async def test_market_history_serves_accepted_values_per_series():
    store = await _store_with_held_usd()
    service = MarketService(DbProvider(store), today=lambda: date(2026, 11, 18))
    history = await service.market_history("E1001", "2026-11-01", "2026-11-30")
    usd = next(s for s in history["series"] if s["code"] == "USD")
    assert usd["rows"] == [{"date": "2026-11-17", "value": 1330.0}]  # 보류 값(11/18)은 안 보인다
    assert [s["code"] for s in history["series"]] == ["USD", "JPY", "EUR", "CNY", "기준금리"]
