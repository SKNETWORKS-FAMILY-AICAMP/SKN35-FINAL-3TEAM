"""시장 MCP: DB 에 없는 날짜만 조회할 때 ECOS 에서 받아 저장하고, 그 뒤로는 저장 값을 쓴다."""
import asyncio
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from market_mcp.collect import FillingProvider, load_delivery
from market_mcp.ecos import SERIES, MarketError


class MemoryStore:
    """PgMarketStore 와 같은 함수만 가진 메모리 시장 DB."""

    def __init__(self) -> None:
        self.values: dict[tuple[str, date], Decimal] = {}
        self.fetches: list[tuple[date, date]] = []
        self.writes = 0

    async def start_fetch(self, source, start, end):
        self.fetches.append((start, end))
        return len(self.fetches)

    async def finish_fetch(self, fetch_id, status, detail, error):
        pass

    async def accepted_between(self, code, start, end):
        return {d: v for (c, d), v in self.values.items() if c == code and start <= d <= end}

    async def previous(self, code, when):
        earlier = [d for c, d in self.values if c == code and d < when]
        return self.values[(code, max(earlier))] if earlier else None

    async def write(self, code, changes, fetch_id):
        self.writes += 1
        for change in changes:
            self.values[(code, change["when"])] = change["value"]

    async def rows(self, code, start, end):
        return [[d.strftime("%Y%m%d"), str(v)] for (c, d), v in sorted(self.values.items(), key=lambda kv: kv[0][1])
                if c == code and start <= d <= end]


class FakeEcos:
    """평일마다 값을 주는 ECOS. 받은 요청 (계열, 시작, 끝) 을 기록한다."""

    mode = "live"

    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple[str, date, date]] = []
        self.fail = fail

    async def fetch(self, series, start, end):
        self.calls.append((series.code, start, end))
        if self.fail:
            raise MarketError("MCP 서버에 ECOS_API_KEY를 설정해 주세요.")
        days = (start + timedelta(n) for n in range((end - start).days + 1))
        return [[d.strftime("%Y%m%d"), "1400.5"] for d in days if d.weekday() < 5]


def provider(source, clock):
    return FillingProvider(MemoryStore(), source, cooldown=timedelta(minutes=30), now=lambda: clock[0])


async def test_empty_db_fills_once_then_reads_saved_values():
    source, clock = FakeEcos(), [datetime(2026, 12, 18, 1, tzinfo=timezone.utc)]
    market = provider(source, clock)
    start, end = date(2026, 12, 14), date(2026, 12, 18)
    rows = await asyncio.gather(*(market.fetch(s, start, end) for s in SERIES))  # 다섯 계열이 한꺼번에 와도
    assert all(r[-1][0] == "20261218" for r in rows)
    assert len(source.calls) == len(SERIES)  # ECOS 는 계열마다 한 번씩, 한 묶음만
    await market.fetch(SERIES[0], start, end)
    assert len(source.calls) == len(SERIES)  # 저장된 뒤에는 DB 만 읽는다


async def test_only_the_missing_tail_is_fetched_and_weekends_wait_for_cooldown():
    source, clock = FakeEcos(), [datetime(2026, 12, 18, 1, tzinfo=timezone.utc)]
    market = provider(source, clock)
    await market.fetch(SERIES[0], date(2026, 12, 14), date(2026, 12, 18))
    source.calls.clear()
    await market.fetch(SERIES[0], date(2026, 12, 14), date(2026, 12, 20))  # 토·일은 값이 없다
    assert {(s, e) for _, s, e in source.calls} == {(date(2026, 12, 19), date(2026, 12, 20))}  # 빈 끝만
    source.calls.clear()
    await market.fetch(SERIES[0], date(2026, 12, 14), date(2026, 12, 20))
    assert source.calls == []  # 주말이라 여전히 비어도 cooldown 안에는 다시 받지 않는다
    clock[0] += timedelta(minutes=31)
    await market.fetch(SERIES[0], date(2026, 12, 14), date(2026, 12, 20))
    assert source.calls


async def test_ecos_failure_still_answers_from_db_and_says_why():
    market = provider(FakeEcos(fail=True), [datetime(2026, 12, 18, 1, tzinfo=timezone.utc)])
    assert await market.fetch(SERIES[0], date(2026, 12, 14), date(2026, 12, 18)) == []
    notes = await market.notes(date(2026, 12, 14), date(2026, 12, 18))
    assert any("ECOS_API_KEY" in n for n in notes) and "ECOS_API_KEY" in market.error


async def test_each_series_is_written_once_and_changed_values_are_corrections():
    store = MemoryStore()
    delivery = {"meta": {"source": "live", "requested": {"start": "20261214", "end": "20261218"}},
                "series": [{"kind": "fx", "code": "USD", "status": "ok",
                            "rows": [["20261214", "1400"], ["20261215", "1401"], ["20261216", "1500"]]}]}
    first = await load_delivery(delivery, store)
    assert store.writes == 1 and first["detail"]["USD"]["accepted"] == 3 and first["detail"]["USD"]["jump"] == 1
    delivery["series"][0]["rows"][1] = ["20261215", "1402"]
    second = await load_delivery(delivery, store)
    assert (second["detail"]["USD"]["unchanged"], second["detail"]["USD"]["corrected"]) == (2, 1)
    assert store.writes == 2 and store.values[("USD", date(2026, 12, 15))] == Decimal("1402")
