"""최종 답 검사 (결정 사항 1번 답변 검증 + 완료 주장 검사). 모델 없이 코드로 본다.

무엇을 보나
1. 숫자: 조회 규칙의 툴로 답했으면, 답의 숫자가 이번 요청에서 성공한 조회 결과에 있어야 한다.
   실행에 성공한 업무의 식별자·수치 인자도 허용한다. 사용자 질문·시스템 지시·과거 결과는 근거가 아니다.
2. 근거: "근거:" 줄의 조항(제N조)·문서 이름이 이번 요청의 조회 결과에 있어야 한다.
3. 완료 주장: "보냈습니다·저장했습니다·등록했습니다…" 라고 썼는데 이번 요청에서 쓰기(write·send) 툴이
   하나도 성공하지 않았으면 거짓이다 (qwen3 가 툴을 부르지 않고 "보냈다"고만 하는 문제).
4. 외국어 섞임: 일본어 가나나 두 글자 이상 이어진 한자, 한글 낱말 중간에 붙은 영문 소문자("메eting")가 답에 있으면
   다시 쓰게 한다 (qwen3 가 문장 중간에 섞는 문제). 질문·도구 결과에 있던 글자는 그대로 옮긴 것이므로 두고,
   번역·일본어·중국어·한자를 묻는 질문은 보지 않는다.
5. 조회 없는 근거: 이번 요청에서 조회한 것이 없는데 "근거:" 줄을 쓰면 지어낸 출처다 (2026-12-03 QA: 메일 초안에
   "근거: 영업점 서류 처리 공통 지침 제2절 1항"). 다시 써도 남으면 그 줄만 뺀다.
6. 날짜: "내일(10월 25일)"처럼 오늘·내일·모레를 날짜와 함께 쓰면 한국 시간 오늘 기준으로 맞는지,
   "12월 4일(목)"처럼 요일을 붙였으면 요일이 맞는지 본다. 다시 써도 틀리면 그 문장을 뺀다.

걸리면 (runner.py)
- 한 번만 다시 쓰게 한다. 툴도 같이 주므로 모델이 이번에는 실제로 툴을 부를 수 있다.
- 그래도 걸리면: 숫자·외국어만 문제면 그 문장을 빼고, 나머지는 고정 문구로 답한다.
- 걸린 답은 관리자만 보는 기록(ANSWER_CHECK_LOG_PATH, 기본 logs/answer_checks.jsonl)에 남긴다.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from tools.number_check import numbers_in
from tools.today import kst_today

WRITE_EFFECTS = ("write", "send")

# 목록 번호("1. ", "2) "), 근거 번호([1]), 단계 표시는 숫자 검사에서 뺀다
_LIST_NUMBER = re.compile(r"(?m)^\s*(?:[-*]\s*)?\**\d{1,2}[.)]\s")
_CITE_NUMBER = re.compile(r"\[\d{1,2}\]")
_ISO_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_SENTENCE = re.compile(r"[^.!?\n。]+[.!?。]?\s*|\n")

_ARTICLE = re.compile(r"제\s*\d+\s*조(?:\s*의\s*\d+)?")
_CITATION_LINE = re.compile(r"(?m)^\s*(?:\**)?근거\s*[:：](.*)$")
_DOC_NAME = re.compile(r"[\w·()（）-]+(?:규정|지침|세칙|규칙|매뉴얼|내규|\.hwpx|\.hwp|\.pdf|\.docx)")

# 바깥에 남는 일만 본다 (채팅 안에서 "정리했습니다·작성했습니다" 는 답 자체라 거짓이 아니다)
_CLAIM = re.compile(
    r"(?<!못\s)(?<!안\s)(?:보냈|발송했|발송하였|전송했|저장했|저장하였|등록했|등록하였|접수했)(?:습니다|어요|다|음)"
    r"|(?:문서|정리표|보고서|리포트|파일|PDF|DOCX|알림)[^.\n]{0,15}(?:만들었|생성했|작성했|제공합니다|제공했)(?:습니다|어요|다)?"
    # 2026-11-25 실측: 발송 툴을 부르지 않고 "성공: 메일 발송 준비 완료 (시스템에서 자동 발송)"이라고 답함
    r"|자동\s*(?:으로\s*)?(?:발송|전송)|(?:발송|전송)\s*(?:준비\s*)?(?:완료|성공)"
)

# 일본어 가나(가운뎃점 U+30FB 는 한국어 문서에도 써서 제외) · 두 글자 이상 한자 (甲·美 같은 한 글자 표기는 둔다)
_FOREIGN = re.compile(r"[ぁ-ゟァ-ヺー-ヿ]+|[一-鿿]{2,}|[가-힣][a-z]{2,}")
_FOREIGN_ASKED = re.compile(r"번역|일본|일어|중국|중어|한자|translat", re.IGNORECASE)


def foreign_text(answer: str, *, question: str, sources: list[str]) -> set[str]:
    if _FOREIGN_ASKED.search(question):
        return set()
    allowed = question + "\n" + "\n".join(sources)
    return {run for run in _FOREIGN.findall(answer) if run not in allowed}


def drop_foreign_sentences(answer: str, runs: set[str]) -> str:
    """외국어가 섞인 문장만 뺀다. 줄 단위로 처리해 목록의 줄바꿈은 남긴다."""
    lines = []
    for line in answer.split("\n"):
        kept = "".join(p for p in _SENTENCE.findall(line) if not any(run in p for run in runs)).rstrip()
        if kept or not line.strip():
            lines.append(kept)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _date_numbers(text: str) -> set[str]:
    """2026-11-26 → 11.26, 11.2 같은 월.일 표기도 같은 숫자로 본다."""
    found: set[str] = set()
    for _, month, day in _ISO_DATE.findall(text):
        for token in (f"{int(month)}.{day}", f"{int(month)}.{int(day)}"):
            found |= numbers_in(token)
    return found


def answer_numbers(answer: str) -> set[str]:
    text = _CITE_NUMBER.sub(" ", _LIST_NUMBER.sub(" ", answer))
    return numbers_in(text)


def unknown_answer_numbers(answer: str, sources: list[str]) -> set[str]:
    allowed: set[str] = set()
    for source in sources:
        allowed |= numbers_in(source) | _date_numbers(source)
    return answer_numbers(answer) - allowed


def drop_sentences_with(answer: str, numbers: set[str]) -> str:
    """틀린 숫자가 든 문장만 뺀다."""
    kept = [part for part in _SENTENCE.findall(answer) if not (answer_numbers(part) & numbers)]
    return re.sub(r"\n{3,}", "\n\n", "".join(kept)).strip()


def citation_problems(answer: str, sources: list[str]) -> list[str]:
    joined = re.sub(r"\s+", "", "\n".join(sources))
    problems = []
    for line in _CITATION_LINE.findall(answer):
        for article in _ARTICLE.findall(line):
            if re.sub(r"\s+", "", article) not in joined:
                problems.append(f"조회 결과에 없는 조항: {article.strip()}")
        for name in _DOC_NAME.findall(line):
            if re.sub(r"\s+", "", name) not in joined:
                problems.append(f"조회 결과에 없는 문서: {name}")
    return problems


_NO_SOURCE = re.compile(r"없음|없습니다|없다|찾지 못")


def stray_citations(answer: str, sources: list[str]) -> list[str]:
    """조회 규칙의 툴 없이 쓴 "근거:" 줄. 조회 결과가 하나도 없으면 내용이 있는 근거 줄은 모두 지어낸 것이다."""
    lines = [line.strip(" *") for line in _CITATION_LINE.findall(answer)
             if line.strip(" *") and not _NO_SOURCE.search(line)]   # "근거: 없음" 같은 줄은 화면에서 지운다
    if not lines:
        return []
    if not sources:
        return [f"조회하지 않은 근거: {line}" for line in lines]
    return citation_problems(answer, sources)


def drop_citation_lines(answer: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", _CITATION_LINE.sub("", answer)).strip()


_WEEKDAYS = "월화수목금토일"
_RELATIVE = {"그저께": -2, "그제": -2, "어제": -1, "오늘": 0, "금일": 0, "내일": 1, "명일": 1, "모레": 2, "글피": 3}
_DATE = (r"(?:(?:(?P<y1>\d{4})\s*년\s*)?(?P<m1>\d{1,2})\s*월\s*(?P<d1>\d{1,2})\s*일"
         r"|(?P<y2>\d{4})[-.]\s?(?P<m2>\d{1,2})[-.]\s?(?P<d2>\d{1,2})(?!\d))")
_RELATIVE_DATE = re.compile(r"(?P<rel>" + "|".join(_RELATIVE) + r")\s*(?:\(\s*|인\s+|[은는]\s+|,\s*)?" + _DATE)
_DATED_WEEKDAY = re.compile(_DATE + r"\s*\(\s*(?P<wd>[월화수목금토일])(?:요일)?\s*\)")


def _when(match: re.Match, today: date) -> date | None:
    year, month, day = (match["y1"] or match["y2"]), (match["m1"] or match["m2"]), (match["d1"] or match["d2"])
    try:
        if year:
            return date(int(year), int(month), int(day))
        options = [date(y, int(month), int(day)) for y in (today.year - 1, today.year, today.year + 1)]
    except ValueError:
        return None
    return min(options, key=lambda d: abs((d - today).days))   # 연도가 없으면 오늘에 가장 가까운 해


def _label(day: date) -> str:
    return f"{day.isoformat()}({_WEEKDAYS[day.weekday()]})"


def date_problems(answer: str, *, today: date, question: str = "", sources: list[str] = ()) -> dict[str, str]:
    """틀린 날짜 표기 → 이유. 질문·조회 결과에 그대로 있던 표기는 옮긴 것이므로 보지 않는다."""
    given = question + "\n" + "\n".join(sources)
    found: dict[str, str] = {}
    for match in _RELATIVE_DATE.finditer(answer):
        expected = today + timedelta(days=_RELATIVE[match["rel"]])
        when = _when(match, today)
        if when is not None and when != expected and match.group(0) not in given:
            found[match.group(0)] = f"{match['rel']} 날짜가 틀렸다: {match.group(0)} → {_label(expected)}"
    for match in _DATED_WEEKDAY.finditer(answer):
        when = _when(match, today)
        if when is not None and _WEEKDAYS[when.weekday()] != match["wd"] and match.group(0) not in given:
            found[match.group(0)] = f"요일이 틀렸다: {match.group(0)} → {_label(when)}"
    return found


def false_completion(answer: str, wrote: bool) -> bool:
    return not wrote and bool(_CLAIM.search(answer))


@dataclass
class Verdict:
    numbers: set[str] = field(default_factory=set)
    citations: list[str] = field(default_factory=list)
    completion: bool = False
    foreign: set[str] = field(default_factory=set)
    stray: list[str] = field(default_factory=list)       # 조회 없이 쓴 근거 줄
    dates: dict[str, str] = field(default_factory=dict)  # 틀린 날짜 표기 → 이유

    @property
    def ok(self) -> bool:
        return not (self.numbers or self.citations or self.completion or self.foreign or self.stray or self.dates)

    def problems(self) -> list[str]:
        out = []
        if self.completion:
            out.append("이번 요청에서 실제로 실행하지 않은 작업(발송·저장·등록 등)을 완료했다고 썼다")
        if self.numbers:
            out.append("조회 결과에 없는 숫자: " + ", ".join(sorted(self.numbers)))
        out += self.citations + self.stray + list(self.dates.values())
        if self.foreign:
            out.append("한국어가 아닌 글자를 섞어 썼다: " + ", ".join(sorted(self.foreign)))
        return out

    def nudge(self) -> str:
        head = "[답 검사] 방금 답은 쓸 수 없다: " + "; ".join(self.problems()) + ". "
        korean = "답 전체를 한국어로만 써라." if self.foreign else ""
        if self.stray:
            head += "조회하지 않은 문서·조항을 근거로 적지 말고 근거 줄을 빼라. "
        if self.dates:
            head += "날짜는 시스템 지시의 오늘 날짜를 기준으로 다시 계산하라. "
        if not (self.numbers or self.citations or self.completion):
            return (head + "같은 내용을 다시 써라. " + korean).rstrip()
        return (head + "작업을 해야 하면 지금 툴을 호출하라. 아니면 조회 결과에 있는 사실·숫자·조항만으로 다시 답하고, "
                "실행하지 않은 일은 하지 않았다고 말하라. " + korean).rstrip()


def check_answer(answer: str, *, sources: list[str], grounded: bool, wrote: bool, question: str = "",
                 today: date | None = None) -> Verdict:
    """grounded: 이번 요청에서 조회 규칙의 툴이 성공했는가 (아니면 숫자는 보지 않고, 근거 줄은 지어낸 것으로 본다).
    today: 날짜 검사 기준일 (기본: 한국 시간 오늘)."""
    verdict = Verdict(completion=false_completion(answer, wrote),
                      foreign=foreign_text(answer, question=question, sources=sources),
                      dates=date_problems(answer, today=today or kst_today(), question=question, sources=sources))
    if grounded:
        verdict.numbers = unknown_answer_numbers(answer, sources)
        verdict.citations = citation_problems(answer, sources)
    else:
        verdict.stray = stray_citations(answer, sources)
    return verdict


async def log_blocked(record: dict) -> None:
    """걸린 답 기록 (관리자만 보는 서버 파일). 고객 정보가 섞일 수 있어 답은 앞부분만 남긴다."""
    path = Path(os.environ.get("ANSWER_CHECK_LOG_PATH", "logs/answer_checks.jsonl"))
    line = json.dumps({"ts": datetime.now(timezone.utc).isoformat(), **record}, ensure_ascii=False) + "\n"

    def append() -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(line)

    try:
        await asyncio.to_thread(append)
    except OSError:
        pass
