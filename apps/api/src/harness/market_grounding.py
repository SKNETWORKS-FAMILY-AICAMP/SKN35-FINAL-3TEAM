"""금리·환율 요청 판별 (플래너 흐름 harness/steps.py·planner.py 가 쓴다): 기준일 뽑기, 리포트 요청인지, 양식 검색어."""

import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

CLARIFY_DATE = "조회할 기준일을 날짜로 알려 주세요 (예: 12월 5일, 2026-12-05). 날짜를 추측해서 리포트를 만들지 않습니다."


def base_date_args(question: str, today: date | None = None) -> dict | None:
    """질문에서 기준일 인자를 뽑는다. 날짜를 정할 수 없는 상대 표현(지난주 등)이면 None (되물어야 함).

    "2026-12-05"·"2026년 12월 5일" 은 그대로, "12월 5일"·"12/5" 처럼 연도가 없으면 올해
    (올해로 치면 미래이면 작년). 날짜가 없으면 {} (서버가 오늘로 정함).
    """
    today = today or datetime.now(ZoneInfo("Asia/Seoul")).date()
    full = re.search(r"(\d{4})\s*[-년./]\s*(\d{1,2})\s*[-월./]\s*(\d{1,2})", question)
    short = re.search(r"(?<![\d.])(\d{1,2})\s*월\s*(\d{1,2})\s*일", question) or \
        re.search(r"(?<![\d./])(\d{1,2})/(\d{1,2})(?![\d/])", question)
    try:
        if full:
            return {"base_date": date(int(full[1]), int(full[2]), int(full[3])).isoformat()}
        if short:
            when = date(today.year, int(short[1]), int(short[2]))
            if when > today:  # 1월에 "12월 5일" 이면 작년 12월
                when = date(today.year - 1, when.month, when.day)
            return {"base_date": when.isoformat()}
    except ValueError:
        return None  # 2월 30일처럼 없는 날짜: 되묻는다
    if "그저께" in question or "그제" in question:
        return {"base_date": (today - timedelta(days=2)).isoformat()}
    if "어제" in question:
        return {"base_date": (today - timedelta(days=1)).isoformat()}
    if re.search(r"지난|저번|월요일|화요일|수요일|목요일|금요일|토요일|일요일", question):
        return None
    return {}


_REPORT = re.compile(r"리포트|보고서|브리핑|양식|서식|저장")
# '줘·주세요'는 리포트 낱말 바로 뒤에 올 때만 ("리포트 줘"). 예전에는 어디에 있어도 세서 "환율만 보여줘, 리포트는 필요 없어"를
# 리포트 요청으로 봤다 (2026-12-10 라우팅 평가 M08)
_REPORT_ASK = re.compile(r"만들|작성|생성|저장|뽑|(?:리포트|보고서|브리핑)\s*(?:좀\s*)?(?:줘|주세요|부탁)")
_NO_REPORT = re.compile(r"(?:리포트|보고서|브리핑)\S*\s*(?:필요\s*없|말고|빼고|안\s*(?:만들|해)|만들지\s*마|하지\s*마)"
                        r"|(?:환율|금리|시세|숫자|수치)만\s*(?:보여|알려|조회|확인)")


def wants_report(question: str) -> bool:
    """조회만이 아니라 리포트를 만들어 저장해 달라는 요청인가."""
    return bool(_REPORT.search(question) and _REPORT_ASK.search(question) and not _NO_REPORT.search(question))


def template_query(question: str) -> str:
    return "" if re.search(r"목록|종류|어떤.*있", question) else question[:2000]


_CODE = {"BASE_RATE": "기준금리"}


def snapshot_view(bundle: dict) -> dict:
    """데이터 묶음(시장 하루치) → 예전 리포트 경로(market_mcp.check_summary·요약 프롬프트)가 읽는 조회 결과 모양.
    시장 조회 도구가 묶음을 돌려주게 바뀐 뒤에도 예전 저장 도구(save_morning_report)의 요약 검사를 그대로 쓰려고 둔다."""
    fx, rates = [], []
    for item in bundle.get("items", []):
        row = {"code": _CODE.get(item["key"], item["key"]), "name": item.get("label", ""), "unit": item.get("unit", "")}
        if item.get("value") is None:
            row["missing"] = True
        else:
            row.update(value=item["value"], actual_date=item.get("as_of", ""))
            for src, dst in (("previous", "prev_value"), ("previous_as_of", "prev_date"), ("change", "change"),
                             ("change_pct", "change_pct"), ("since", "observed_since")):
                if item.get(src) is not None:
                    row[dst] = item[src]
        (rates if item["key"] == "BASE_RATE" else fx).append(row)
    return {"base_date": bundle.get("as_of", ""), "mode": "db", "fx": fx, "rates": rates,
            "warnings": [n for n in bundle.get("notes", []) if ":" in n.split(" ")[0]]}
