"""질문에서 도구 인자를 코드로 뽑는 공통 함수 (업무를 모른다). 업무 설정(config/domains/*.yaml)의 args 가 이름으로 고른다.

  date    기준일 하나        "2026-12-05"·"12월 5일"·"12/5"·"어제"·"그제" → YYYY-MM-DD. 없으면 넣지 않음 (도구가 오늘로)
  period  기간 시작·끝       "최근 2주"·"지난 10일"·"지난주"·"이번 달"·"지난달"·"올해"·"12월 1일부터 12월 5일까지"
  days    며칠              "7일 이내" → 7 (default·min·max 는 설정)
  choice  항목 고르기        설정의 options 중 질문에 나온 것 (구체적인 낱말이 하나라도 있으면 묶음 낱말은 무시)
  fixed   정해진 값          설정에 적은 값 그대로

날짜를 정할 수 없으면(없는 날짜, "지난 월요일"처럼 뜻이 둘인 말) Unclear 를 돌려준다. 그러면 도구를 부르지 않고 되묻는다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Unclear:
    """질문만으로 값을 정할 수 없다 (되물어야 한다)."""

    reason: str


def today_kst() -> date:
    return datetime.now(ZoneInfo("Asia/Seoul")).date()


_FULL = re.compile(r"(\d{4})\s*[-년./]\s*(\d{1,2})\s*[-월./]\s*(\d{1,2})")
_SHORT = re.compile(r"(?<![\d.])(\d{1,2})\s*월\s*(\d{1,2})\s*일")
_SLASH = re.compile(r"(?<![\d./])(\d{1,2})/(\d{1,2})(?![\d/])")
_WEEKDAY = re.compile(r"월요일|화요일|수요일|목요일|금요일|토요일|일요일")


def _dates(question: str, today: date) -> list[date] | Unclear:
    """질문에 적힌 날짜들 (나온 순서). 연도 없는 날짜는 올해, 올해로 치면 미래이면 작년."""
    found: list[tuple[int, date]] = []
    taken: list[tuple[int, int]] = []
    try:
        for m in _FULL.finditer(question):
            found.append((m.start(), date(int(m[1]), int(m[2]), int(m[3]))))
            taken.append(m.span())
        for pattern in (_SHORT, _SLASH):
            for m in pattern.finditer(question):
                if any(a <= m.start() < b for a, b in taken):
                    continue
                when = date(today.year, int(m[1]), int(m[2]))
                if when > today:
                    when = date(today.year - 1, when.month, when.day)
                found.append((m.start(), when))
                taken.append(m.span())
    except ValueError:
        return Unclear("없는 날짜")
    return [d for _, d in sorted(found)]


def one_date(question: str, today: date | None = None) -> str | None | Unclear:
    """기준일 하나. None 이면 질문에 날짜가 없음."""
    today = today or today_kst()
    dates = _dates(question, today)
    if isinstance(dates, Unclear):
        return dates
    if dates:
        return dates[0].isoformat()
    if "그저께" in question or "그제" in question:
        return (today - timedelta(days=2)).isoformat()
    if "어제" in question:
        return (today - timedelta(days=1)).isoformat()
    if re.search(r"지난|저번", question) or _WEEKDAY.search(question):
        return Unclear("상대 날짜")
    return None


_RECENT = re.compile(r"(?:최근|지난|요즘)\s*(\d{1,3})\s*(일|주|개월|달)")
_UNIT_DAYS = {"일": 1, "주": 7, "개월": 30, "달": 30}


def period(question: str, today: date | None = None, default_days: int | None = None,
           max_days: int = 400) -> tuple[str, str] | None | Unclear:
    """기간 (시작일, 종료일). 기간을 뜻하는 말이 없으면 default_days 만큼 (없으면 None)."""
    today = today or today_kst()
    dates = _dates(question, today)
    if isinstance(dates, Unclear):
        return dates
    start = end = None
    if len(dates) >= 2:
        start, end = min(dates[:2]), max(dates[:2])
    elif len(dates) == 1 and re.search(r"부터|이후|since", question):
        start, end = dates[0], today
    elif m := _RECENT.search(question):
        start, end = today - timedelta(days=int(m[1]) * _UNIT_DAYS[m[2]]), today
    elif re.search(r"지난\s*주|저번\s*주", question):
        monday = today - timedelta(days=today.weekday())
        start, end = monday - timedelta(days=7), monday - timedelta(days=1)
    elif re.search(r"이번\s*주|금주", question):
        start, end = today - timedelta(days=today.weekday()), today
    elif re.search(r"지난\s*달|저번\s*달|전월", question):
        first = today.replace(day=1)
        end = first - timedelta(days=1)
        start = end.replace(day=1)
    elif re.search(r"이번\s*달|이달|당월", question):
        start, end = today.replace(day=1), today
    elif re.search(r"올해|금년|연초\s*(?:대비|부터|이후)", question):
        start, end = date(today.year, 1, 1), today
    elif default_days:
        start, end = today - timedelta(days=default_days), today
    if start is None:
        return None
    if end > today:
        end = today
    if (end - start).days > max_days:
        start = end - timedelta(days=max_days)
    return start.isoformat(), end.isoformat()


_DAYS = re.compile(r"(?<!\d)(\d{1,3})\s*일")


def days(question: str, default: int, low: int = 1, high: int = 365) -> int:
    found = _DAYS.search(question)
    value = int(found.group(1)) if found else default
    return min(max(value, low), high)


def choice(question: str, options: list[dict]) -> list[str] | None:
    """options: [{"match": 정규식, "keys": [...], "group": bool}]. 구체적인 항목(group 아님)이 나오면 그것만,
    없으면 묶음 낱말(group)의 항목을 합친다. 아무것도 안 나오면 None (인자를 넣지 않음 = 전부)."""
    specific, grouped = [], []
    for option in options:
        if re.search(option["match"], question, re.I):
            (grouped if option.get("group") else specific).extend(option["keys"])
    picked = specific or grouped
    return list(dict.fromkeys(picked)) or None
