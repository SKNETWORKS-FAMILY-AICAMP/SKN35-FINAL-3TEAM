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

TODAY_SPEC = ToolSpec(
    name="today",
    display_name="영업일 계산",
    effect="read",
    domain="날짜",
    description=(
        "한국 시간 기준 오늘 날짜와 요일을 확인하고, 기준일에서 N일 뒤 날짜를 계산합니다. "
        "달력일 계산과 영업일 계산(주말과 휴일 제외)을 모두 할 수 있습니다. "
        "weekday는 오늘, base_weekday는 기준일, target_weekday는 계산 결과의 요일입니다. "
        "오늘 날짜와 요일만 물으면 반드시 빈 객체 {}로 호출하세요. "
        "날짜 계산이 필요할 때만 days를 넣으세요. "
        "mode와 base_date를 지정할 때는 days도 함께 넣어야 합니다. "
        "호출 예시: 오늘 조회는 {}; "
        "3일 뒤는 {\"days\": 3}; "
        "3영업일 뒤는 {\"days\": 3, \"mode\": \"business\"}; "
        "기한 2영업일 전은 {\"base_date\": \"2027-01-11\", \"days\": -2, \"mode\": \"business\"}. "
    ),
    parameters={
        "type": "object",
        "properties": {
            "base_date": {
                "type": "string",
                "description": "계산 기준일. YYYY-MM-DD 형식이며 생략하면 한국 기준 오늘",
            },
            "days": {
                "type": "integer",
                "description": "더할 일수. 음수면 기준일 이전으로 센다 (calendar·business 모두)",
            },
            "mode" : {
                "type": "string",
                "enum": ["calendar", "business"],
                "description": "calendar는 달력일, business는 주말과 서버의 테스트용 휴일 파일에 있는 날짜를 제외한 일수",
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

class TodayTool:
    spec = TODAY_SPEC

    def __init__(self, holiday_path: Path | None = None) -> None:
        self.holiday_path = holiday_path  # 휴일 목록 파일 ({"dates": [...]}). 없으면 영업일 계산을 하지 않는다

    async def run(self, call: ToolCall) -> ToolResult:
        payload = get_today()
        mode = call.arguments.get("mode", "calendar")

        if mode not in ("calendar", "business"):
            return ToolResult(call.call_id, False, "계산 방식은 calendar 또는 business입니다.",)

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

            payload.update({
                "base_date": base_date,
                "base_weekday": WEEKDAYS[date.fromisoformat(base_date).weekday()],
                "days": days,
                "mode": mode,
                "target_date": target_date,
                "target_weekday": WEEKDAYS[date.fromisoformat(target_date).weekday()],
                "calculation_basis" : (
                    "토요일·일요일과 테스트용 휴일 파일의 날짜 제외"
                    if mode == "business" else "모든 날짜 포함"
                ),
            })

        return ToolResult(call.call_id, True, json.dumps(payload, ensure_ascii=False), data=payload,)
