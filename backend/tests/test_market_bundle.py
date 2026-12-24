"""기간 시세 묶음: 날짜별 표를 줄여도 값이 바뀐 날은 빠지지 않는다."""

from datetime import date, timedelta

from core.tools.market_bundle import MAX_DAILY_ROWS, history_bundle


def bundle(values: list[float]) -> dict:
    rows = [{"date": (date(2026, 1, 1) + timedelta(days=i)).isoformat(), "value": v} for i, v in enumerate(values)]
    return history_bundle({"start": rows[0]["date"], "end": rows[-1]["date"],
                           "series": [{"code": "기준금리", "name": "기준금리", "unit": "연 %", "rows": rows}]})


def test_long_steady_series_keeps_every_change():
    data = bundle([2.5] * 100 + [2.75] * 37 + [3.0] * 60)
    assert [(r["date"], r["value"]) for r in data["tables"]["BASE_RATE"]] == [
        ("2026-01-01", 2.5), ("2026-04-11", 2.75), ("2026-05-18", 3.0)]
    assert any("날짜를 아는 변경은 2번" in note for note in data["notes"])


def test_long_moving_series_is_sampled_and_short_one_is_whole():
    moving = bundle([float(i) for i in range(200)])
    table = moving["tables"]["BASE_RATE"]
    assert len(table) <= MAX_DAILY_ROWS + 1 and table[0]["value"] == 0 and table[-1]["value"] == 199
    short = bundle([2.5] * MAX_DAILY_ROWS)
    assert len(short["tables"]["BASE_RATE"]) == MAX_DAILY_ROWS and not any("표에 넣었습니다" in n for n in short["notes"])


def history(rows: list[tuple[str, float]], start: str, level: float | None = None) -> dict:
    return history_bundle({"start": start, "end": rows[-1][0], "series": [
        {"code": "USD", "name": "미국 달러", "unit": "원/1달러", "rows": [{"date": d, "value": v} for d, v in rows]}]}, level=level)


def run_of(start: str, values: list[float]) -> list[tuple[str, float]]:
    return [((date.fromisoformat(start) + timedelta(days=i)).isoformat(), v) for i, v in enumerate(values)]


def test_first_value_of_the_period_is_not_called_previous():
    """previous 는 직전 관측이라는 뜻이다. 기간 첫날 값은 period_ 칸에 두고, 하루만 조회하면 견줄 값이 없다."""
    item = history(run_of("2026-06-01", [100, 90, 110]), "2026-06-01")["items"][0]
    assert not {"previous", "previous_as_of", "change", "change_pct"} & item.keys()
    assert (item["period_first"], item["period_first_as_of"], item["period_change"], item["period_change_pct"]) == (
        100, "2026-06-01", 10.0, 10.0)
    assert "평균 100.0" in item["note"]
    assert "period_change" not in history(run_of("2026-06-01", [100]), "2026-06-01")["items"][0]


def test_only_collected_dates_are_claimed():
    """수집하지 않은 기간이 있으면 자료가 있는 기간을 말하고, 그 사이의 변화를 '바뀐 날'로 세지 않는다."""
    rows = run_of("2025-01-01", [3.0] * 20) + run_of("2025-08-01", [2.5] * 20 + [2.0] * 5)
    data = history(rows, "2024-06-01")
    text = " ".join(data["notes"])
    assert "2025-01-01~2025-01-20, 2025-08-01~2025-08-25" in text and "날짜를 아는 변경은 1번" in text
    assert "2025-01-20 3.0에서 2025-08-01 2.5로 달라졌지만" in text
    assert [r["date"] for r in data["tables"]["USD"]] == ["2025-01-01", "2025-08-01", "2025-08-21"]
    holidays = history([("2026-02-13", 1.0), ("2026-02-23", 2.0)], "2026-02-12")  # 연휴로 열흘 빈 것은 수집이 끊긴 게 아니다
    assert not any("수집한 자료는" in note for note in holidays["notes"])


def test_level_tells_when_it_was_crossed():
    rows = run_of("2026-01-01", [90, 99, 101, 105, 98, 97, 100, 90])
    note = history(rows, "2026-01-01", level=100)["items"][0]["level_note"]
    assert "첫 관측일(2026-01-01)에는 미만" in note
    assert "올라간 날은 2번이고 첫날은 2026-01-03 (101)" in note
    assert "내려간 날은 2번이고 첫날은 2026-01-05 (98)" in note
    assert "이상이었던 날은 3일이고 마지막은 2026-01-07 (100)" in note and "미만이었던 날은 5일" in note
    gap = history(run_of("2025-01-01", [90, 91]) + run_of("2025-08-01", [110, 111]), "2025-01-01", level=100)
    assert "이상으로 올라간 날 없음" in gap["items"][0]["level_note"]  # 언제 넘었는지 모르는 것을 첫 수집일로 말하지 않는다
    assert "level_note" not in history(rows, "2026-01-01")["items"][0]


async def test_level_and_codes_stay_in_the_platform():
    from core.tools.market import MarketTool
    from core.tools.mcp_client import McpReply
    from permission.contracts import Principal, ToolCall

    asked = {}

    class Server:
        async def call(self, name, args):
            asked.update(args)
            rows = [{"date": d, "value": v} for d, v in run_of("2026-01-01", [90, 110])]
            series = [{"code": c, "name": c, "unit": "원/1달러", "rows": rows} for c in ("USD", "EUR")]
            return McpReply(ok=True, text="", data={"start": args["start"], "end": args["end"], "series": series})

    args = {"start": "2026-01-01", "end": "2026-01-02", "codes": ["USD"], "level": 100}
    result = await MarketTool("market_history", Server()).run(ToolCall("c", "market_history", args, Principal("u"), "s"))
    assert result.ok and [i["key"] for i in result.data["items"]] == ["USD"] and "2026-01-02" in result.data["items"][0]["level_note"]
    assert asked == {"start": "2026-01-01", "end": "2026-01-02", "requester_id": "u"}
