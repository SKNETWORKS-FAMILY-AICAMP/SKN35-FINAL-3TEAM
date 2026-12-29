import json
import asyncio
from datetime import datetime , date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from permission.contracts import ToolCall, Principal
from core.tools.contracts import ToolSpec, ToolResult

WEEKDAYS = (
    "월요일", "화요일", "수요일", "목요일",
    "금요일", "토요일", "일요일",
)

RELATIVE_DAYS = {1: "내일", 2: "모레", -1: "어제", -2: "그저께"}  # 오늘을 기준으로 셀 때 직원이 쓰는 말
AHEAD_DAYS = 7  # 오늘을 물으면 며칠 앞까지 쉬는 날을 함께 알려 줄지
MAX_COUNT_DAYS = 3660  # 두 날 사이를 셀 수 있는 최대 일수 (약 10년)
MAX_SKIPPED_DAYS = 31  # 영업일을 세며 건너뛴 날을 하나씩 적는 최대 개수 (넘으면 몇 일인지만)

TODAY_SPEC = ToolSpec(
    name="today",
    display_name="오늘 날짜·영업일 계산",
    effect="read",
    domain="날짜",
    description=(
        "한국 시간 기준 오늘 날짜와 요일을 확인하고, 두 날짜 사이의 일수와 기준일에서 N일 뒤 날짜를 계산합니다. "
        "쓰는 법은 세 가지입니다. "
        "(1) 끝 날짜를 알고 그날까지 며칠인지·영업일로 며칠인지 셀 때: 끝 날짜를 until_date에 넣습니다. "
        "달력일과 영업일 수를 함께 세어 주므로 days와 mode는 넣지 않습니다. "
        "예: 오늘부터 3월 26일까지 며칠인지·영업일로 며칠인지는 {\"until_date\": \"2027-03-26\"}; "
        "3월 2일부터 3월 26일까지 영업일이 며칠인지는 {\"base_date\": \"2027-03-02\", \"until_date\": \"2027-03-26\"}. "
        "(2) 일수를 알고 그날이 언제인지 구할 때: days를 넣습니다. mode가 business이면 쉬는 날(주말과 휴일)을 건너뛰고 셉니다. "
        "예: 3일 뒤는 {\"days\": 3}; 3영업일 뒤는 {\"days\": 3, \"mode\": \"business\"}; "
        "기한 2영업일 전은 {\"base_date\": \"2027-01-11\", \"days\": -2, \"mode\": \"business\"}. "
        "결과는 기준일(base_ 로 시작)과 계산한 날(target_ 으로 시작)의 날짜·요일·영업일 여부(day_type)이고, 건너뛴 날은 skipped_days에 있습니다. "
        "(3) 오늘 날짜와 요일만 물을 때: 반드시 빈 객체 {}로 호출하세요. "
        f"오늘(date·weekday·day_type)과 앞으로 {AHEAD_DAYS}일 안의 쉬는 날(days_off_ahead)을 줍니다. "
        "내일이나 어떤 날이 영업일인지, 그날 일정을 잡아도 되는지 물으면 mode 없이 그 날짜를 계산해 target_day_type을 봅니다 (내일은 {\"days\": 1}). "
        "mode를 지정할 때는 days도, base_date를 지정할 때는 days나 until_date도 함께 넣어야 합니다."
    ),
    parameters={
        "type": "object",
        "properties": {
            "base_date": {
                "type": "string",
                "description": "계산 기준일. YYYY-MM-DD 형식이며 생략하면 한국 기준 오늘",
            },
            "until_date": {
                "type": "string",
                "description": "끝 날짜 YYYY-MM-DD. 기준일(생략하면 오늘)부터 이날까지 달력으로 며칠, 영업일로 며칠인지 센다. days와 함께 쓰지 않는다",
            },
            "days": {
                "type": "integer",
                "description": "더할 일수. 음수면 기준일 이전으로 센다 (calendar·business 모두). "
                               "끝 날짜를 알고 그 사이가 며칠인지 물은 것이면 여기에 짐작한 수를 넣지 말고 until_date를 쓴다",
            },
            "mode" : {
                "type": "string",
                "enum": ["calendar", "business"],
                "description": "days를 세는 방식. '3영업일 뒤'처럼 영업일을 건너 센 날짜를 물었을 때만 business(주말과 공휴일을 "
                               "제외한 일수). 그 밖의 날짜 계산은 모두 calendar(달력일)",
            },
        },
        "additionalProperties": False,
    },
)

def kst_today() -> date:
    """한국 시간 기준 오늘 날짜."""
    return datetime.now(ZoneInfo("Asia/Seoul")).date()


def get_today() -> dict:
    timezone = ZoneInfo("Asia/Seoul")
    now = datetime.now(timezone)
    return {
        "date" : now.date().isoformat(),
        "weekday": WEEKDAYS[now.weekday()],
        "timezone" : "Asia/Seoul",
    }

def calculate_target_date(base_date: str, days: int) -> str:
    start = date.fromisoformat(base_date)
    period = timedelta(days= days)
    target = start + period
    return target.isoformat()

def load_holidays(path: Path) -> set[date]:
    with path.open("r", encoding="utf-8") as file:
        payload = json.load(file)

    if not isinstance(payload, dict):
        raise ValueError("휴일 데이터는 객체여야 합니다.")

    values = payload.get("dates")
    if not isinstance(values, list):
        raise ValueError("dates는 리스트여야 합니다.")

    holidays = set()
    for value in values:
        if not isinstance(value, str):
            raise ValueError("휴일은 날짜 문자열이어야 합니다.")
        holidays.add(date.fromisoformat(value))

    return holidays


def day_type(day: date, holidays: set[date]) -> str:
    """영업일인지를 글로. true·false 로 주면 모델이 false 를 보고도 영업일이라고 답했다 (12-24 실측: 성탄절).
    휴일 목록에 없는 해의 평일은 공휴일인지 알 수 없다."""
    if day in holidays:
        return "휴일이라 영업일이 아님"
    if day.weekday() >= 5:
        return "주말이라 영업일이 아님"
    return "영업일" if day.year in {h.year for h in holidays} else "휴일 목록에 없는 해라 영업일인지 모름"


def calculate_business_date(base_date: str, days: int, holidays: set[date],) -> str:
    """기준일에서 영업일 days 만큼 옮긴다. 음수면 이전 영업일로 센다 (기한 N영업일 전 알림용)."""
    if type(days) is not int:
        raise ValueError("영업일 수는 정수여야 합니다.")
    target = date.fromisoformat(base_date)
    step = timedelta(days=1 if days >= 0 else -1)
    remaining = abs(days)

    while remaining > 0:
        target += step

        is_weekday = target.weekday() < 5
        is_holiday = target in holidays

        if is_weekday and not is_holiday:
            remaining -= 1

    return target.isoformat()

def skipped_days(base_date: str, target_date: str, holidays: set[date]) -> list[dict]:
    """두 날 사이의 쉬는 날 (두 날은 빼고). 영업일을 세면서 건너뛴 날을 알릴 때 쓴다. 결과 날짜만 주면 모델이 그 사이 쉬는 날을 영업일로 안다."""
    start, end = date.fromisoformat(base_date), date.fromisoformat(target_date)
    step = timedelta(days=1 if end >= start else -1)
    days = [start + step * n for n in range(1, abs((end - start).days))]
    return [{"date": day.isoformat(), "weekday": WEEKDAYS[day.weekday()], "reason": "휴일" if day in holidays else "주말"}
            for day in days if day.weekday() >= 5 or day in holidays]


def days_between(start: date, end: date, holidays: set[date] | None) -> dict:
    """두 날 사이의 달력일·영업일 수. 'N영업일 뒤'와 맞게 시작일은 빼고 마지막 날은 넣어 세고, 시작일도 넣은 수를 같이 준다.
    그대로 옮기면 되는 문장(answer)을 맨 앞에 준다. holidays 가 None 이면 달력일만."""
    count = (end - start).days
    found = {
        "answer": f"{start} {WEEKDAYS[start.weekday()]}부터 {end} {WEEKDAYS[end.weekday()]}까지 달력으로 {count}일",
        "calendar_days": count,
    }
    if holidays is None:
        return found
    business = [day for day in (start + timedelta(days=n) for n in range(count + 1)) if day.weekday() < 5 and day not in holidays]
    after = sum(day > start for day in business)
    found["answer"] += f", 영업일로 {after}일 (시작일은 빼고 마지막 날은 넣음. 시작일도 넣으면 달력으로 {count + 1}일, 영업일로 {len(business)}일)"
    found |= {"business_days": after, "business_days_with_start": len(business)}
    if unknown := sorted({start.year, end.year} - {h.year for h in holidays}):
        found["answer"] += f". {', '.join(map(str, unknown))}년은 휴일 목록에 없어 공휴일을 빼지 못했음"
    return found


class TodayTool:
    spec = TODAY_SPEC

    def __init__(self, holiday_path: Path | None = None) -> None:
        self.holiday_path = holiday_path  # 휴일 목록 파일 ({"dates": [...]}). 없으면 영업일 계산을 하지 않는다

    def _business_days(self, payload: dict) -> dict:
        """오늘 또는 기준일·계산 결과 날짜가 영업일인지. 휴일 목록을 못 읽으면 넣지 않는다 (날짜 계산은 그대로 답한다).
        영업일로 센 결과는 늘 영업일이라 넣지 않는다 (넣으면 모델이 물어본 날이 영업일이라는 뜻으로 읽는다)."""
        try:
            holidays = load_holidays(self.holiday_path)
        except (OSError, UnicodeError, ValueError, AttributeError):  # 파일이 없거나 설정되지 않음
            return {}
        found = {name: day_type(date.fromisoformat(payload[key]), holidays)
                 for name, key in (("day_type", "date"), ("base_day_type", "base_date"), ("target_day_type", "target_date"))
                 if key in payload}
        if payload.get("mode") == "business" and payload["days"]:
            del found["target_day_type"]
        if "date" in payload:  # '내일 영업일이야?' 에 오늘만 물어보고 '금요일이니 영업일'이라고 짐작했다 (12-24 실측: 성탄절)
            end = date.fromisoformat(payload["date"]) + timedelta(days=AHEAD_DAYS + 1)
            found["days_off_ahead"] = skipped_days(payload["date"], end.isoformat(), holidays)
        return found

    async def _count(self, call: ToolCall, today: str) -> ToolResult:
        if call.arguments.get("days"):
            return ToolResult(call.call_id, False, "days 와 until_date 는 함께 쓸 수 없습니다. 며칠 뒤 날짜는 days, 며칠인지 셀 때는 until_date 만 씁니다.")
        try:
            start = date.fromisoformat(call.arguments.get("base_date", today))
            end = date.fromisoformat(call.arguments["until_date"])
        except (TypeError, ValueError):
            return ToolResult(call.call_id, False, "날짜는 실제로 있는 날을 YYYY-MM-DD 로 적습니다.")
        if end < start:
            return ToolResult(call.call_id, False, f"until_date({end})가 기준일({start})보다 앞섭니다. 지난 날부터 세려면 그날을 base_date 로 넣습니다.")
        if (end - start).days > MAX_COUNT_DAYS:
            return ToolResult(call.call_id, False, f"{MAX_COUNT_DAYS}일까지만 셀 수 있습니다.")
        try:
            holidays = await asyncio.to_thread(load_holidays, self.holiday_path)
        except (OSError, UnicodeError, ValueError, AttributeError):  # 파일이 없거나 설정되지 않음
            holidays = None
        data = days_between(start, end, holidays)
        return ToolResult(call.call_id, True, json.dumps(data, ensure_ascii=False), data=data)

    async def run(self, call: ToolCall) -> ToolResult:
        payload = get_today()
        mode = call.arguments.get("mode", "calendar")

        if mode not in ("calendar", "business"):
            return ToolResult(call.call_id, False, "계산 방식은 calendar 또는 business입니다.",)

        if "until_date" in call.arguments:
            return await self._count(call, payload["date"])

        if "mode" in call.arguments and "days" not in call.arguments:
            return ToolResult(call.call_id, False, "계산 방식을 지정하려면 days도 입력해 주세요.",)

        if "base_date" in call.arguments and "days" not in call.arguments:
            return ToolResult(call.call_id, False, "기준일로 계산하려면 days도 입력해 주세요.")

        if "days" in call.arguments:
            days = call.arguments["days"]
            if type(days) is not int:
                return ToolResult(call.call_id, False, "일수는 정수로 입력해 주세요.")

            base_date = call.arguments.get("base_date", payload["date"])
            if not isinstance(base_date, str):
                return ToolResult(call.call_id, False, "기준일은 날짜 문자열로 입력해 주세요.")

            holidays = set()
            if mode == "business" and self.holiday_path is None:
                return ToolResult(call.call_id, False, "휴일 데이터가 설정되지 않아 영업일을 계산하지 못했습니다.")
            if mode == "business":
                try:
                    holidays = await asyncio.to_thread(
                        load_holidays,
                        self.holiday_path,
                    )
                except (OSError, UnicodeError, ValueError):
                    return ToolResult(
                        call.call_id,
                        False,
                        "휴일 데이터를 읽을 수 없어 영업일을 계산하지 못했습니다.",
                    )

            try:
                if mode == "business":
                    target_date = calculate_business_date(base_date, days, holidays)
                else:
                    target_date = calculate_target_date(base_date, days)
            except (ValueError, OverflowError):
                return ToolResult(
                    call.call_id,
                    False,
                    "유효한 기준일과 계산 가능한 일수를 입력해 주세요. "
                    "일수는 정수로, 계산 결과가 올바른 날짜가 되게 입력해 주세요.",
                )

            payload = {  # 오늘 값은 뺀다: 같이 주면 모델이 오늘이 영업일인지를 물어본 날의 것으로 읽는다
                "timezone": payload["timezone"],
                "base_date": base_date,
                "base_weekday": WEEKDAYS[date.fromisoformat(base_date).weekday()],
                "days": days,
                "mode": mode,
                "target_date": target_date,
                "target_weekday": WEEKDAYS[date.fromisoformat(target_date).weekday()],
                "calculation_basis" : (
                    "토요일·일요일과 공휴일 제외"
                    if mode == "business" else "모든 날짜 포함"
                ),
            }
            if mode == "business":
                skipped = skipped_days(base_date, target_date, holidays)
                payload["skipped_days"] = skipped if len(skipped) <= MAX_SKIPPED_DAYS else f"쉬는 날 {len(skipped)}일"
                plain = date.fromisoformat(calculate_target_date(base_date, days))
                if abs(days) > 1 or days and (plain.weekday() >= 5 or plain in holidays):
                    # 그대로 옮기면 되는 문장을 맨 앞에 준다. 모델이 달력일을 영업일로 잘못 넣어도 맞는 값을 찾을 수 있게 한다:
                    # '내일 영업일이야?' 를 1영업일 뒤로 물어보고 그 결과(다음 영업일)를 내일이라고 답했다 (12-24 서버: 7번 중 5번).
                    # '1월 8일까지 영업일로 며칠?' 을 10영업일 뒤로 물어보고 일수를 지어냈다 (12-29 서버)
                    spoken = RELATIVE_DAYS.get(days) if base_date == get_today()["date"] else None
                    first, last = sorted((date.fromisoformat(base_date), plain))
                    between = days_between(first, last, holidays)["business_days"]
                    counted = f", {first}부터 {last}까지 영업일로 {between}일" if abs(days) > 1 else ""
                    payload = {"answer": (f"{spoken or f'달력으로 {abs(days)}일 ' + ('뒤' if days > 0 else '전')}({plain} {WEEKDAYS[plain.weekday()]}): "
                                          f"{day_type(plain, holidays)}{counted}. {abs(days)}영업일 {'뒤' if days > 0 else '전'}: "
                                          f"{target_date} {payload['target_weekday']}"), **payload}

        payload.update(await asyncio.to_thread(self._business_days, payload))
        return ToolResult(call.call_id, True, json.dumps(payload, ensure_ascii=False), data=payload,)
