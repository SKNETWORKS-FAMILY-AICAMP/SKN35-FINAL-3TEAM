"""today 도구의 영업일 계산 (앞으로·뒤로)."""

from datetime import date

import pytest

from core.config import config_dir
from core.tools.today import TodayTool, calculate_business_date, is_business_day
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
    assert is_business_day(date(2026, 12, 24), HOLIDAYS) is True
    assert is_business_day(date(2026, 12, 25), HOLIDAYS) is False
    assert is_business_day(date(2026, 12, 26), HOLIDAYS) is False
    assert is_business_day(date(2027, 1, 1), HOLIDAYS) is None  # 목록에 2027년이 없으면 신정인지 모른다


async def test_tool_says_whether_the_day_is_a_business_day():
    async def run(tool, **args):
        return (await tool.run(ToolCall("c", "today", args, Principal("u"), "s"))).data

    tool = TodayTool(holiday_path=config_dir() / "holidays.json")
    assert (await run(tool, base_date="2026-12-24", days=1))["target_is_business_day"] is False
    assert (await run(tool, base_date="2026-12-24", days=7))["target_is_business_day"] is True
    asked = await run(tool, base_date="2026-10-09", days=0)
    assert asked["base_is_business_day"] is False
    assert not {"date", "weekday", "is_business_day"} & asked.keys()  # 물어본 날과 헷갈릴 오늘 값은 주지 않는다
    assert "is_business_day" in await run(tool)
    assert "is_business_day" not in await run(TodayTool())  # 휴일 목록이 없어도 날짜는 답한다


async def test_business_count_tells_the_days_it_skipped():
    """영업일로 센 결과는 늘 영업일이라 그 값은 빼고, 건너뛴 쉬는 날을 준다 (물어본 날이 영업일이라는 뜻으로 읽지 않게)."""
    tool = TodayTool(holiday_path=config_dir() / "holidays.json")

    async def run(**args):
        return (await tool.run(ToolCall("c", "today", args, Principal("u"), "s"))).data

    counted = await run(base_date="2026-12-24", days=1, mode="business")
    assert counted["target_date"] == "2026-12-28" and "target_is_business_day" not in counted
    assert [(d["date"], d["reason"]) for d in counted["skipped_days"]] == [
        ("2026-12-25", "휴일"), ("2026-12-26", "주말"), ("2026-12-27", "주말")]
    same = await run(base_date="2026-12-25", days=0, mode="business")
    assert same["base_is_business_day"] is False and same["target_is_business_day"] is False
    assert (await run(base_date="2026-12-24", days=200, mode="business"))["skipped_days"].startswith("쉬는 날 ")
