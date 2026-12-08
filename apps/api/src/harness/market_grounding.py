"""금리·환율 요청 판별 (플래너 흐름 harness/steps.py·planner.py 가 쓴다): 기준일 뽑기, 리포트 요청인지, 양식 검색어."""

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

CLARIFY_DATE = "조회할 기준일을 YYYY-MM-DD로 알려 주세요. 날짜를 추측해서 리포트를 만들지 않습니다."


def base_date_args(question: str) -> dict | None:
    """질문에서 기준일 인자를 뽑는다. 날짜를 정할 수 없는 상대 표현(지난주 등)이면 None (되물어야 함)."""
    when = re.search(r"(\d{4})[-년]\s*(\d{1,2})[-월]\s*(\d{1,2})", question)
    if when:
        return {"base_date": f"{when[1]}-{int(when[2]):02d}-{int(when[3]):02d}"}
    if "어제" in question:
        return {"base_date": (datetime.now(ZoneInfo("Asia/Seoul")).date() - timedelta(days=1)).isoformat()}
    if re.search(r"지난|저번|월요일|화요일|수요일|목요일|금요일|토요일|일요일", question):
        return None
    return {}


def wants_report(question: str) -> bool:
    """조회만이 아니라 리포트를 만들어 저장해 달라는 요청인가."""
    return bool(re.search(r"리포트|보고서|브리핑|양식|서식|저장", question) and re.search(r"만들|작성|생성|저장|줘|주세요", question))


def template_query(question: str) -> str:
    return "" if re.search(r"목록|종류|어떤.*있", question) else question[:2000]
