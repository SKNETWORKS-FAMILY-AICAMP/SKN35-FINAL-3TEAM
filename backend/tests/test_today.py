"""today 도구의 영업일 계산 (앞으로·뒤로)."""

from datetime import date

import pytest

from core.tools.today import calculate_business_date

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
