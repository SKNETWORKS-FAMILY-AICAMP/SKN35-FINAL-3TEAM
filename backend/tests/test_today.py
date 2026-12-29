"""today 도구의 영업일 계산 (앞으로·뒤로)."""

from datetime import date

import pytest

from core.config import config_dir
from core.tools import today
from core.tools.today import TodayTool, calculate_business_date, day_type
from permission.contracts import Principal, ToolCall

HOLIDAYS = {date(2026, 12, 25)}


@pytest.mark.parametrize(("base", "days", "expected"), [
    ("2026-12-18", 3, "2026-12-23"),    # 금 → 주말 건너 수
    ("2026-12-24", 1, "2026-12-28"),    # 목 → 성탄절·주말 건너 월
    ("2026-12-29", -2, "2026-12-24"),   # 화 기한 2영업일 전 → 성탄절 빼고 목
    ("2026-12-28", -1, "2026-12-24"),   # 월 1영업일 전 → 금(휴일)·주말 건너 목
    ("2026-12-18", 0, "2026-12-18"),
])
def test_business_days_forward_and_backward(base, days, expected):
    assert calculate_business_date(base, days, HOLIDAYS) == expected


def test_business_days_must_be_int():
    with pytest.raises(ValueError):
        calculate_business_date("2026-12-18", 1.5, HOLIDAYS)


def test_business_day_is_unknown_outside_the_holiday_list():
    assert day_type(date(2026, 12, 24), HOLIDAYS) == "영업일"
    assert day_type(date(2026, 12, 25), HOLIDAYS) == "휴일이라 영업일이 아님"
    assert day_type(date(2026, 12, 26), HOLIDAYS) == "주말이라 영업일이 아님"
    assert "모름" in day_type(date(2027, 1, 1), HOLIDAYS)  # 목록에 2027년이 없으면 신정인지 모른다


async def test_tool_says_whether_the_day_is_a_business_day():
    async def run(tool, **args):
        return (await tool.run(ToolCall("c", "today", args, Principal("u"), "s"))).data

    tool = TodayTool(holiday_path=config_dir() / "holidays.json")
    assert (await run(tool, base_date="2026-12-24", days=1))["target_day_type"] == "휴일이라 영업일이 아님"
    assert (await run(tool, base_date="2026-12-24", days=7))["target_day_type"] == "영업일"
    asked = await run(tool, base_date="2026-10-09", days=0)
    assert asked["base_day_type"] == "휴일이라 영업일이 아님"
    assert not {"date", "weekday", "day_type"} & asked.keys()  # 물어본 날과 헷갈릴 오늘 값은 주지 않는다
    assert "day_type" in await run(tool)
    assert "day_type" not in await run(TodayTool())  # 휴일 목록이 없어도 날짜는 답한다


async def test_today_also_tells_the_days_off_ahead(monkeypatch):
    """'내일 영업일이야?' 에 모델이 오늘만 물어도 내일이 쉬는 날인지 알 수 있다."""
    monkeypatch.setattr(today, "get_today", lambda: {"date": "2026-12-24", "weekday": "목요일", "timezone": "Asia/Seoul"})
    data = (await TodayTool(holiday_path=config_dir() / "holidays.json").run(ToolCall("c", "today", {}, Principal("u"), "s"))).data
    assert [(d["date"], d["reason"]) for d in data["days_off_ahead"]] == [
        ("2026-12-25", "휴일"), ("2026-12-26", "주말"), ("2026-12-27", "주말")]


async def test_business_count_tells_the_days_it_skipped():
    """영업일로 센 결과는 늘 영업일이라 그 값은 빼고, 건너뛴 쉬는 날을 준다 (물어본 날이 영업일이라는 뜻으로 읽지 않게)."""
    tool = TodayTool(holiday_path=config_dir() / "holidays.json")

    async def run(**args):
        return (await tool.run(ToolCall("c", "today", args, Principal("u"), "s"))).data

    counted = await run(base_date="2026-12-24", days=1, mode="business")
    assert counted["target_date"] == "2026-12-28" and "target_day_type" not in counted
    assert [(d["date"], d["reason"]) for d in counted["skipped_days"]] == [
        ("2026-12-25", "휴일"), ("2026-12-26", "주말"), ("2026-12-27", "주말")]
    assert list(counted)[0] == "answer" and "2026-12-25 금요일): 휴일이라 영업일이 아님. 1영업일 뒤: 2026-12-28 월요일" in counted["answer"]  # 달력으로 1일 뒤(내일)와 헷갈리지 않게
    assert "answer" not in await run(base_date="2026-12-21", days=1, mode="business")
    same = await run(base_date="2026-12-25", days=0, mode="business")
    assert same["base_day_type"] == same["target_day_type"] == "휴일이라 영업일이 아님"
    assert (await run(base_date="2026-12-24", days=200, mode="business"))["skipped_days"].startswith("쉬는 날 ")


async def test_counts_days_between_two_dates(monkeypatch):
    monkeypatch.setattr(today, "get_today", lambda: {"date": "2026-12-29", "weekday": "화요일", "timezone": "Asia/Seoul"})
    tool = TodayTool(holiday_path=config_dir() / "holidays.json")

    async def run(tool=tool, **args):
        return await tool.run(ToolCall("c", "today", args, Principal("u"), "s"))

    left = (await run(until_date="2027-01-08")).data  # 신정과 주말 하나를 뺀다
    assert (left["calendar_days"], left["business_days"], left["business_days_with_start"]) == (10, 7, 8)
    assert left["answer"].startswith("2026-12-29 화요일부터 2027-01-08 금요일까지 달력으로 10일, 영업일로 7일")
    assert calculate_business_date("2026-12-29", 7, today.load_holidays(config_dir() / "holidays.json")) == "2027-01-08"  # 'N영업일 뒤'와 같은 셈
    march = (await run(base_date="2027-03-01", until_date="2027-03-31", mode="business")).data  # 휴일에서 시작
    assert march["business_days"] == march["business_days_with_start"] == 22
    assert (await run(until_date="2026-12-29")).data["calendar_days"] == 0
    assert "2030년은 휴일 목록에 없어" in (await run(base_date="2030-01-01", until_date="2030-01-31")).data["answer"]
    assert "business_days" not in (await run(TodayTool(), until_date="2027-01-08")).data  # 휴일 목록이 없으면 달력일만
    for bad in ({"until_date": "2026-12-01"}, {"until_date": "1월 8일"}, {"until_date": "2027-01-08", "days": 3}, {"until_date": "2099-01-01"}):
        assert not (await run(**bad)).ok


async def test_business_date_also_counts_up_to_the_same_calendar_day():
    """'1월 8일까지 영업일로 며칠?' 을 10영업일 뒤로 잘못 물어도 결과에서 맞는 일수(7일)를 찾을 수 있다 (12-29 서버: 일수를 지어냈다)."""
    tool = TodayTool(holiday_path=config_dir() / "holidays.json")

    async def answer(**args):
        return (await tool.run(ToolCall("c", "today", args, Principal("u"), "s"))).data["answer"]

    assert await answer(base_date="2026-12-29", days=10, mode="business") == (
        "달력으로 10일 뒤(2027-01-08 금요일): 영업일, 2026-12-29부터 2027-01-08까지 영업일로 7일. 10영업일 뒤: 2027-01-13 수요일")
    assert await answer(base_date="2027-01-08", days=-10, mode="business") == (
        "달력으로 10일 전(2026-12-29 화요일): 영업일, 2026-12-29부터 2027-01-08까지 영업일로 7일. 10영업일 전: 2026-12-23 수요일")  # 신정·성탄절·주말을 뺀다
