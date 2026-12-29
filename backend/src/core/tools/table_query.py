"""표에서 찾기·집계 (query_table): 첨부·내 문서의 표에서 조건에 맞는 줄을 코드가 고르고, 건수·합계도 코드가 낸다.

왜 (2026-12-23 실측): parse_doc 은 표를 글로 넘기고 모델이 눈으로 줄을 고른다. 30줄 표도 다른 날짜 열과 헷갈려 틀렸고,
300줄 표는 다 읽기 전에 모델 호출 한도를 썼다. 여기서는 모델이 조건(열·비교·값)만 정하고 모든 줄을 코드가 검사한다.

- 표는 올릴 때 파서가 저장해 둔 결과(doc_file 의 parsed)를 그대로 쓴다. 다시 파싱하지 않는다.
- 열 이름·값 형식은 문서마다 다르다 → 조건 없이 부르면 표마다 열 이름과 앞 몇 줄을 돌려줘 모델이 보고 정한다.
- 합계와 정렬도 여기서 끝낸다: 요청이 없어도 숫자 열의 합계를 주고, 범위로 찾은 열 순서로 준다. 모델이 36줄을 스스로
  더하거나 다시 정렬하면 틀리거나 줄을 빠뜨렸다 (같은 날 실측).
- 조건을 따져 볼 수 없던 칸(날짜로 못 읽은 만기일 등)은 조용히 빼지 않고 unreadable 로 알린다.
"""

from __future__ import annotations

import json
import logging
import re
from calendar import monthrange
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from core.tools.attachment import NOT_FOUND
from core.tools.contracts import ToolResult, ToolSpec
from core.tools.db_docs import _session_factory
from core.tools.today import kst_today
from db.models import User
from permission.contracts import ToolCall

log = logging.getLogger(__name__)
PAGE_ROWS = 50  # 한 번에 돌려줄 줄 수 (건수·합계는 늘 전체로 낸다)
PAGE_CHARS = 8000  # 칸에 긴 글이 든 표가 모델 문맥을 채우지 않게 (넘치면 next_offset 으로 이어 받는다)
SAMPLE_ROWS = 3
SAMPLE_CELL = 40
MAX_GROUPS = 50
OPS = ("=", "!=", ">", ">=", "<", "<=", "contains", "in", "empty", "not_empty")

TABLE_QUERY_SPEC = ToolSpec(
    name="query_table",
    display_name="표에서 찾기·집계",
    effect="read",
    domain="문서",
    description=(
        "첨부·내 문서(엑셀 등)의 표에서 조건에 맞는 줄을 빠짐없이 찾고, 건수·합계·평균·최대·최소·비중과 묶음별 집계를 냅니다. "
        "'~인 것 모두', '몇 건', '합계', '평균', '가장 큰', '몇 %' 처럼 표의 줄을 고르거나 세거나 계산하는 일은 parse_doc 으로 읽어 눈으로 고르지 말고 이 도구를 쓰세요. "
        "열 이름을 모르면 먼저 file_id만 넣어 부르세요. 표마다 열 이름과 앞 몇 줄을 돌려줍니다. "
        "질문에 나온 조건은 하나도 빼지 말고 conditions 에 모두 넣으세요. 조건은 모두 만족해야 하고, '가 또는 나'는 op 를 in 으로, 빈칸은 empty(값이 있는 칸은 not_empty)로 합니다. "
        "기간은 같은 열에 >= 와 <= 를 함께 넣습니다. '다음 달', '올해'처럼 오늘을 기준으로 한 말은 날짜로 바꾸지 말고 그대로 value 에 넣으세요(op 는 =). "
        "두 열을 빼거나 나눈 값(기간, 차액 등)이 필요하면 computed 로 열을 만들어 조건·정렬·집계에 쓰세요. "
        "예: 빌린 지 90일이 넘은 것 → computed [{\"name\": \"기간\", \"left\": \"반납일\", \"op\": \"-\", \"right\": \"대여일\"}], "
        "conditions [{\"column\": \"기간\", \"op\": \">\", \"value\": \"90\"}]."
    ),
    parameters={
        "type": "object",
        "properties": {
            "file_id": {"type": "string", "description": "첨부 목록의 file_id"},
            "conditions": {
                "type": "array", "description": "줄을 고르는 조건. 비우면 모든 줄",
                "items": {"type": "object", "properties": {
                    "column": {"type": "string", "description": "열 이름"},
                    "op": {"type": "string", "enum": list(OPS)},
                    "value": {"type": "string", "description": "비교할 값. 날짜는 YYYY-MM-DD · 2027-01 · '다음 달' · '오늘+30일', 금액은 단위 없이 숫자, in 은 쉼표로 여러 값. 다른 열과 비교하려면 그 열 이름"},
                }, "required": ["column", "op"]},
            },
            "columns": {"type": "array", "items": {"type": "string"}, "description": "돌려받을 열. 비우면 모든 열"},
            "number_columns": {"type": "array", "items": {"type": "string"}, "description": "합계·평균·최대·최소를 낼 숫자 열. 비우면 돌려주는 열 중 숫자 열 전부"},
            "computed": {
                "type": "array", "description": "두 값을 계산해 새로 만들 열. 날짜끼리 빼면 일수",
                "items": {"type": "object", "properties": {
                    "name": {"type": "string", "description": "새 열 이름"},
                    "left": {"type": "string", "description": "열 이름"},
                    "op": {"type": "string", "enum": ["+", "-", "*", "/"]},
                    "right": {"type": "string", "description": "열 이름, 숫자, 날짜 또는 오늘"},
                }, "required": ["name", "left", "op", "right"]},
            },
            "group_by": {"type": "string", "description": "이 열의 값마다 건수·합계·평균·최대·최소를 따로 낼 때"},
            "sort_by": {"type": "string", "description": "정렬할 열. 비우면 크기로 찾은(> >= < <=) 열 순서, 그런 조건이 없으면 표 순서"},
            "descending": {"type": "boolean", "description": "큰 값부터 (기본은 작은 값부터)"},
            "limit": {"type": "integer", "minimum": 1, "description": "앞에서 몇 줄만 볼 때 (상위 5건이면 sort_by 와 함께 5). 건수·집계는 그대로 전체"},
            "skip_question_check": {"type": "boolean", "description": "질문에 나온 값이나 기간을 일부러 조건에 넣지 않을 때만 true"},
            "table": {"type": "integer", "minimum": 1, "description": "표가 여럿일 때 볼 표 번호. 비우면 필요한 열이 모두 있는 표"},
            "offset": {"type": "integer", "minimum": 0, "description": "이전 결과의 next_offset 으로 이어 받기"},
        },
        "required": ["file_id"],
    },
)


BLANKS = ("", "-", "–")  # 빈칸으로 보는 글


class TableError(ValueError):
    """모델이 고쳐서 다시 부를 수 있는 잘못 (없는 열, 못 읽는 값 등)."""


# ── 값 읽기 ─────────────────────────────────────────────
_UNITS = {"": 1, "십": 10, "백": 10**2, "천": 10**3, "만": 10**4, "십만": 10**5, "백만": 10**6, "천만": 10**7, "억": 10**8, "십억": 10**9,
          "백억": 10**10, "천억": 10**11, "조": 10**12}
_NUMBER = re.compile(r"(?P<neg>[-−–△▲]|\()?\s*[₩$€¥]?\s*(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*"
                     r"(?P<unit>(?:십|백|천)?(?:만|억)|십|백|천|조)?\s*(?:원|달러|엔|유로|%|％|건|명|개|회|일|개월|년)?\s*\)?")
_DATE = re.compile(r"[’']?(?P<y>\d{4}|\d{2})\s*(?:[-./]|년)\s*(?P<m>\d{1,2})\s*(?:[-./]|월)\s*(?P<d>\d{1,2})\s*(?:일|\.)?"
                   r"(?:\s*\([월화수목금토일]\))?(?:[ T]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?")
_TOTAL = re.compile(r"[\[(<]?\s*(?:총\s*)?(?:합\s*계|소\s*계|총\s*계|누\s*계|계|(?:sub\s*|grand\s*)?total)\s*[\])>]?", re.I)


def as_number(text: str) -> Decimal | None:
    """'1,250,000원' · '3억' · '(1,200)' · '△5' → 숫자. 숫자 하나로 읽히지 않으면 None (날짜·번호·'1억 5천만' 등)."""
    if not (m := _NUMBER.fullmatch(text.strip())) or (m["neg"] == "(") != text.strip().endswith(")"):
        return None
    value = Decimal(m["num"].replace(",", "")) * _UNITS[m["unit"] or ""]
    return -value if m["neg"] else value


def as_date(text: str) -> date | None:
    """'2027-01-09' · '2027. 1. 9.' · '2027년 1월 9일' · '27.01.09' · '20270109' → 날짜."""
    text = text.strip()
    if re.fullmatch(r"(?:19|20)\d{6}", text):
        text = f"{text[:4]}-{text[4:6]}-{text[6:]}"
    if not (m := _DATE.fullmatch(text)):
        return None
    try:
        return date(int(m["y"]) + (2000 if len(m["y"]) == 2 else 0), int(m["m"]), int(m["d"]))
    except ValueError:
        return None


def _plain(text: str) -> str:
    return re.sub(r"\s+", "", text).casefold()


def show(value: Decimal) -> str:
    text = f"{value:,f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


# ── 표 ─────────────────────────────────────────────────
@dataclass
class Table:
    no: int
    place: str  # 어디 있는 표인지 (시트 이름·제목, 쪽)
    note: str  # 표 위의 제목·단위 줄 ('(단위: 백만원)' 등)
    columns: list[str]
    rows: list[list[str]]
    totals: int  # 결과에서 뺀 합계·소계 줄 수 (더하면 두 번 세게 된다)


def read_tables(parsed: dict) -> list[Table]:
    """파서 결과 → 열 이름을 정한 표 목록. 머리행을 고르는 규칙은 청커와 같다 (chunkers/tables.py)."""
    from knowledge.ingestion.chunkers.tables import grid, header_rows, peel_top_rows

    found = []
    for element in parsed.get("elements") or []:
        if element.get("type") != "table" or not element.get("table"):
            continue
        table, note = peel_top_rows(element["table"])
        cells, head = grid(table), header_rows(table)
        if not head or len(cells) <= len(head):
            continue
        columns: list[str] = []
        for c in range(len(cells[0])):
            parts = list(dict.fromkeys(cells[r][c] for r in head if cells[r][c]))
            name = " ".join(" ".join(parts).split()) or f"{c + 1}번째 열"
            same = sum(x == name or x.startswith(f"{name} (") and x[len(name) + 2:-1].isdigit() for x in columns)
            columns.append(f"{name} ({same + 1})" if same else name)
        titles = [cells[r] for r in head]
        body = [row for row in cells[len(head):] if any(row) and row not in titles]  # 쪽마다 되풀이된 머리행도 뺀다
        rows = [row for row in body if not _TOTAL.fullmatch(next(x for x in row if x))]
        place = " > ".join(element.get("heading_path") or []) or f"{element.get('page')}쪽"
        found.append(Table(len(found) + 1, place, note, columns, rows, len(body) - len(rows)))
    return found


def _find(table: Table, name: str) -> int | None:
    """열 이름 → 위치. 똑같은 이름이 없으면 하나로 정해질 때만 일부가 같은 이름을 받는다 ('대출잔액' → '대출잔액(원)')."""
    names, want = [_plain(c) for c in table.columns], _plain(name)
    if want in names:
        return names.index(want)
    near = [i for i, n in enumerate(names) if want and (want in n or n in want)]
    return near[0] if len(near) == 1 else None


# ── 조건 ────────────────────────────────────────────────
def _month(year: int, month: int) -> tuple[date, date]:
    year, month = year + (month - 1) // 12, (month - 1) % 12 + 1
    return date(year, month, 1), date(year, month, monthrange(year, month)[1])


def as_period(text: str, today: date) -> tuple[date, date] | None:
    """날짜·달·해, 오늘을 기준으로 한 말 → (첫날, 끝날). 모델이 오늘을 짐작해 날짜로 바꾸면 틀린다 → 말 그대로 받아 여기서 푼다."""
    if (day := as_date(text)) is not None:
        return day, day
    word = _plain(text)
    if m := re.fullmatch(r"(\d{4})(?:[-./]|년)(\d{1,2})월?", word):
        return _month(int(m[1]), int(m[2])) if 1 <= int(m[2]) <= 12 else None
    if m := re.fullmatch(r"((?:19|20)\d{2})년?", word):
        return date(int(m[1]), 1, 1), date(int(m[1]), 12, 31)
    if m := re.fullmatch(r"(?:오늘|today)([+-])(\d{1,5})일?|(\d{1,5})일(뒤|후|이내|전)", word):
        days = int(m[2] or m[3]) * (-1 if m[1] == "-" or m[4] == "전" else 1)
        return (today + timedelta(days=days),) * 2
    for names, months in ((("이번달", "이달", "금월", "당월"), 0), (("다음달", "내달", "익월", "차월"), 1), (("지난달", "저번달", "전월"), -1)):
        if word in names:
            return _month(today.year, today.month + months)
    for names, years in ((("올해", "금년", "이번해"), 0), (("내년", "다음해"), 1), (("작년", "지난해", "전년"), -1)):
        if word in names:
            return date(today.year + years, 1, 1), date(today.year + years, 12, 31)
    for names, weeks in ((("이번주", "금주"), 0), (("다음주", "차주"), 1), (("지난주", "저번주", "전주"), -1)):
        if word in names:
            monday = today - timedelta(days=today.weekday()) + timedelta(weeks=weeks)
            return monday, monday + timedelta(days=6)
    for name, days in (("오늘", 0), ("today", 0), ("내일", 1), ("어제", -1)):
        if word == name:
            return (today + timedelta(days=days),) * 2
    return None


class _Cells:
    """칸을 숫자·날짜로 읽으며, 글은 있는데 못 읽은 칸을 열마다 모은다."""

    def __init__(self) -> None:
        self.failed: dict[str, dict[tuple[int, int], str]] = {}

    def read(self, parse: Callable, column: str, where: tuple[int, int], text: str):
        value = parse(text)
        if value is None and text not in BLANKS:
            self.failed.setdefault(column, {})[where] = text
        return value

    def report(self) -> dict[str, dict]:
        return {c: {"count": len(v), "examples": list(dict.fromkeys(v.values()))[:3]} for c, v in self.failed.items()}


def _kind(texts: list[str]) -> str:
    """열의 종류: 글이 있는 칸의 절반 넘게 날짜로 읽히면 date, 숫자로 읽히면 number, 아니면 text."""
    filled = [x for x in texts if x not in BLANKS and x != UNREAD]
    for kind, parse in (("date", as_date), ("number", as_number)):
        if filled and sum(parse(x) is not None for x in filled) * 2 > len(filled):
            return kind
    return "text"


@dataclass
class _Check:
    column: str
    op: str
    kind: str
    targets: list  # 글자(text) · 숫자(number) · (첫날, 끝날)(date)
    words: list[str]  # 모델이 적은 값

    def __str__(self) -> str:
        if self.kind == "date" and self.op != "contains":
            words = [str(a) if a == b else f"{a}~{b}" for a, b in self.targets]
            words = [w if _plain(raw) == w or as_date(raw) else f"{raw}({w})" for raw, w in zip(self.words, words, strict=True)]
        else:
            words = self.words
        return f"{self.column} {self.op} {', '.join(words)}".strip()

    def holds(self, text: str, where: tuple[int, int], cells: _Cells) -> bool:
        if self.op in ("empty", "not_empty"):
            return (text in BLANKS) == (self.op == "empty")
        if self.op == "contains":
            return _plain(self.words[0]) in _plain(text)
        parse = {"date": as_date, "number": as_number}.get(self.kind)
        if self.op in ("=", "!=", "in"):
            # 번호·코드처럼 글자로 같은 것도 같다고 본다. 못 읽는 칸은 '다르다'가 아니라 글자로 견준다
            value = parse(text) if parse else None
            same = any(_plain(text) == _plain(word) or (value is not None and (a[0] <= value <= a[1] if self.kind == "date" else value == a))
                       for word, a in zip(self.words, self.targets, strict=True))
            return same != (self.op == "!=")
        value = cells.read(parse, self.column, where, text)
        if value is None:
            return False
        low, high = self.targets[0] if self.kind == "date" else (self.targets[0],) * 2
        return {">": value > high, ">=": value >= low, "<": value < low, "<=": value <= high}[self.op]


def _check(raw: Any, texts: Callable[[str], list[str]], today: date) -> _Check:
    """모델이 적은 조건 하나를 그 열의 종류에 맞춰 읽는다."""
    column, op, value = str(raw["column"]).strip(), raw["op"], raw.get("value")
    if op in ("empty", "not_empty") or (op in ("=", "!=") and not str(value or "").strip()):  # 값을 비운 '=' 는 빈칸을 찾는 뜻이다
        return _Check(column, {"=": "empty", "!=": "not_empty"}.get(op, op), "text", [], [])
    words = [str(v).strip() for v in (value if isinstance(value, list) else [value])]
    if op == "in" and not isinstance(value, list):
        words = [w.strip() for w in re.split(r"[,|]", words[0]) if w.strip()]
    if len(words) > 1 and op == "=":
        op = "in"
    if not words or not all(words) or (len(words) > 1 and op != "in"):
        raise TableError("value 를 하나만 적어 주세요. 여러 값 중 하나를 찾을 때는 op 를 in 으로 합니다.")
    found = texts(column)
    kind = _kind(found)
    if op == "contains" and kind == "date" and as_period(words[0], today):
        op = "="  # 날짜 칸이 '다음 달'·'2027-01' 을 포함한다는 건 그 기간 안이라는 뜻이다
    if op == "contains":
        return _Check(column, op, kind, words, words)
    if kind == "text" and op not in ("=", "!=", "in"):
        raise TableError(f"'{column}' 열은 날짜나 숫자가 아니어서 크기를 비교할 수 없습니다 (예: {', '.join(list(dict.fromkeys(filter(None, found)))[:3])}).")
    targets = []
    for word in words:
        target: Any = word
        if kind == "number":
            target = as_number(word)
            if re.search(r"(?:년|개월|달)$", word) and not any(re.search(r"(?:년|개월)$", x) for x in found):
                raise TableError(f"'{column}' 열에는 년·개월 단위가 없습니다. 값을 일수로 적어 주세요 (1년은 365일).")
        elif kind == "date":
            target = as_period(word, today)
        if target is None and not any(_plain(word) == _plain(x) for x in found):
            shape = "YYYY-MM-DD 또는 '다음 달' 같은 말로" if kind == "date" else "숫자로"
            raise TableError(f"'{column}' 열과 비교할 값 '{word}' 을 읽지 못했습니다. {shape} 적어 주세요 (칸 예: {next(filter(None, found), '')}). 빈칸을 찾으려면 op 를 empty 로 합니다.")
        targets.append(target if target is not None else ((date.max, date.min) if kind == "date" else None))
    return _Check(column, op, kind, targets, words)


# ── 두 값 계산 열 ────────────────────────────────────────
UNREAD = "계산 못 함"


def _operand(table: Table, name: str, today: date) -> Callable[[list[str]], Any]:
    def value(text: str):
        if text in BLANKS:
            return ""  # 빈칸으로 계산한 칸은 '못 읽은 칸'이 아니라 빈칸이다 (아직 처리 안 된 건의 처리 기간 등)
        return day if (day := as_date(text)) is not None else as_number(text)

    if (at := _find(table, name)) is not None:
        return lambda row: value(row[at])
    period = as_period(name, today) if as_number(name) is None else None
    fixed = period[0] if period else as_number(name)
    if fixed is None:
        raise TableError(f"computed 의 '{name}' 은 이 표의 열도, 숫자·날짜도 아닙니다. 있는 열: {', '.join(table.columns)}")
    return lambda row: fixed


def _calculate(left: Any, op: str, right: Any) -> str:
    try:
        if isinstance(left, date) and isinstance(right, date):
            return str((left - right).days) if op == "-" else UNREAD
        if isinstance(left, date) and op in "+-":
            return str(left + timedelta(days=int(right) * (1 if op == "+" else -1)))
        result = {"+": lambda: left + right, "-": lambda: left - right, "*": lambda: left * right, "/": lambda: left / right}[op]()
        return show(result.quantize(Decimal("0.000001")) if result != result.to_integral_value() else result.to_integral_value())
    except (TypeError, ArithmeticError, ValueError, OverflowError):
        return UNREAD


def _against_columns(conditions: list[dict], tables: list[Table]) -> tuple[list[dict], list[dict], dict[str, str]]:
    """'금액 > 한도금액'처럼 값 자리에 열 이름이 온 조건 → (바꾼 조건, 만들 열, 그 열을 보여 줄 말). 두 열의 차이를 0 과 견준다."""
    changed, made, shown = [], [], {}
    for c in conditions:
        name, other = str(c["column"]).strip(), str(c.get("value") or "").strip()
        if m := re.fullmatch(r"[(\[{]+(.+?)[)\]}]+", other):  # '(금액)' 처럼 감싸 적은 이름만 벗긴다 ('금액(원)' 은 그대로)
            other = m[1].strip()
        names = [t for t in tables if _plain(other) in {_plain(x) for x in t.columns} and _find(t, name) is not None]
        if not names or c["op"] not in ("=", "!=", ">", ">=", "<", "<="):
            changed.append(c)
            continue
        if any(_find(t, name) == _find(t, other) for t in names):
            raise TableError(f"'{name}' 을 자기 자신과 비교하고 있습니다. 비교할 다른 열을 적어 주세요. 있는 열: {', '.join(names[0].columns)}")
        values = [row[_find(t, name)] for t in names for row in t.rows]
        if _kind(values) == "text":
            raise TableError(f"'{name}' 과 '{other}' 은 숫자나 날짜 열이 아니어서 열끼리 비교할 수 없습니다.")
        made.append({"name": f"{name} - {other}", "left": name, "op": "-", "right": other})
        shown[made[-1]["name"]] = f"{name} {c['op']} {other}"
        changed.append({"column": made[-1]["name"], "op": c["op"], "value": "0"})
    return changed, made, shown


def _add_computed(tables: list[Table], computed: list, today: date) -> list[Table]:
    """두 열(또는 열과 값)을 계산한 열을 표 끝에 붙인다. 그 열이 있는 표에만."""
    for item in computed:
        if not isinstance(item, dict) or not all(str(item.get(k) or "").strip() for k in ("name", "left", "right")) or item.get("op") not in ("+", "-", "*", "/"):
            raise TableError("computed 는 name, left, op(+ - * /), right 로 적어 주세요. 날짜끼리 빼면 일수가 나옵니다.")
        name, left, right = (str(item[k]).strip() for k in ("name", "left", "right"))
        done, problem = [], None
        for t in tables:
            try:
                a, b = _operand(t, left, today), _operand(t, right, today)
            except TableError as error:
                done.append(t)
                problem = error
                continue
            rows = [[*row, "" if (x := a(row)) == "" or (y := b(row)) == "" else UNREAD if x is None or y is None else _calculate(x, item["op"], y)]
                    for row in t.rows]
            done.append(replace(t, columns=[*t.columns, name], rows=rows))
        if problem and all(x is y for x, y in zip(done, tables, strict=True)):
            raise problem
        tables = done
    return tables


# ── 찾기 ────────────────────────────────────────────────
def _sort_key(text: str) -> tuple:
    if (day := as_date(text)) is not None:
        return (1, day.toordinal(), "")
    if (number := as_number(text)) is not None:
        return (0, number, "")
    return (2, 0, text)


def _markdown(columns: list[str], rows: list[list[str]]) -> str:
    def line(row): return "| " + " | ".join(x.replace("|", "\\|").replace("\n", " ") for x in row) + " |"
    return "\n".join([line(columns), "|" + "---|" * len(columns), *map(line, rows)])


def _cut(text: str) -> str:
    return text if len(text) <= SAMPLE_CELL else text[:SAMPLE_CELL] + "…"


def overview(tables: list[Table], offset: int = 0) -> dict:
    """표 소개. 표가 많은 서류는 PAGE_CHARS 만큼씩 나눠 준다 (offset 은 건너뛸 표 수)."""
    shown, used = [], 0
    for t in tables[offset:]:
        item = {"table": t.no, "place": t.place, **({"note": _cut(t.note)} if t.note else {}), "total_rows": len(t.rows),
                "columns": t.columns, "sample": [[_cut(x) for x in row] for row in t.rows[:SAMPLE_ROWS]]}
        used += len(json.dumps(item, ensure_ascii=False))
        if shown and used > PAGE_CHARS:
            break
        shown.append(item)
    end = offset + len(shown)
    return {"hint": "표마다 열 이름과 앞 몇 줄입니다. 열 이름을 보고 conditions 등을 넣어 다시 부르세요.",
            "total_tables": len(tables), "tables": shown, "next_offset": end if end < len(tables) else None}


def _unused_words(question: str, columns: dict[str, list[str]], used: list[str], names: list[str]) -> list[dict]:
    """사용자의 질문에 표의 값(상품·부서·사람 이름 등)이 나오는데 조건에 쓰지 않은 것 (used: 이미 조건에 쓴 값)."""
    asked, found = _plain(question), []
    used = [_plain(word) for word in used]
    for name, texts in columns.items():
        words = [x for x in dict.fromkeys(texts) if len(_plain(x)) >= 2 and _plain(x) in asked and as_number(x) is None and as_date(x) is None]
        words = [x for x in words if not any(x != y and _plain(x) in _plain(y) for y in words)]  # '대출'과 '신용대출'이 다 있으면 긴 쪽
        words = [x for x in words if not any(_plain(x) in word or word in _plain(x) for word in used)]  # 같은 값이 다른 열에도 있을 때
        words = [x for x in words if not any(_plain(x) in _plain(c) for c in names)]  # '처리 완료까지' 는 상태 '완료'가 아니라 '처리완료일' 열을 말한 것
        if words:
            found.append({"column": name, "values": words[:5]})
    return found


# 질문에 이 말이 있으면 조건의 기간과 맞는지 본다 (다른 뜻으로도 쓰이는 '전주' 같은 말은 뺀다)
PERIOD_WORDS = ("이번 달", "다음 달", "지난달", "저번 달", "전월", "익월", "이번 주", "다음 주", "지난주", "올해", "내년", "작년", "지난해")
_OTHER_PERIOD = re.compile(r"\d\s*(?:년|개?월|일|주|분기)|\d{4}\s*[-./]|지지난|동월|동기|분기|대비")  # 질문이 다른 기간도 말하면 판단하지 않는다


def _check_period(question: str, checks: list[_Check], today: date) -> None:
    """질문의 '지난달' 같은 말과 조건의 기간이 어긋나면 결과를 주지 않고 고치게 한다. 모델이 오늘을 잘못 알고 날짜를 지어내는데,
    결과에 경고만 붙이면 틀린 달의 숫자를 그대로 답했다 (12-23 실측)."""
    spans: dict[str, list[date | None]] = {}  # 열마다 [시작, 끝]. 한쪽만 정한 조건은 다른 쪽이 None
    for c in checks:
        if c.kind == "date" and c.op != "contains":
            span = spans.setdefault(c.column, [None, None])
            if c.op not in ("<", "<="):
                span[0] = min(first for first, _ in c.targets)
            if c.op not in (">", ">="):
                span[1] = max(last for _, last in c.targets)
    asked = _plain(question)
    periods = {word: as_period(word, today) for word in PERIOD_WORDS if _plain(word) in asked}
    if not spans or not periods or _OTHER_PERIOD.search(question):
        return
    day = timedelta(days=1)

    def fits(low: date | None, high: date | None, first: date, last: date) -> bool:
        if low and high:
            return low <= last and high >= first
        return first - day <= (low or high) <= last + day  # '다음 달부터'·'지난달 이전'은 경계가 하루 옆일 수 있다

    if not any(fits(low, high, first, last) for first, last in periods.values() for low, high in spans.values()):
        told = ", ".join(f"'{word}'은 {first}~{last}" for word, (first, last) in periods.items())
        raise TableError(f"조건의 기간이 질문과 다릅니다. 오늘은 {today} 이고 질문의 {told} 입니다. 날짜 열 조건은 op 가 =, value 가 '{next(iter(periods))}' 이면 질문과 맞습니다.")


def query(tables: list[Table], *, conditions: list | None = None, columns: list[str] | None = None, number_columns: list[str] | None = None,
          computed: list | None = None, group_by: str | None = None, sort_by: str | None = None, descending: bool = False,
          limit: int | None = None, table: int | None = None, offset: int = 0, today: date | None = None, question: str = "", skip_question_check: bool = False) -> dict:
    today = today or kst_today()
    for c in conditions or []:
        if not isinstance(c, dict) or not str(c.get("column") or "").strip() or c.get("op") not in OPS \
                or (c["op"] not in ("=", "!=", "empty", "not_empty") and c.get("value") in (None, "", [])):
            raise TableError(f"조건은 column, op({' '.join(OPS)}), value 로 적어 주세요.")
    if table is not None and not any(t.no == table for t in tables):
        raise TableError(f"{table}번 표가 없습니다. 표는 1~{len(tables)}번입니다.")
    tables = _add_computed([t for t in tables if table in (None, t.no)], computed or [], today)
    conditions, made, shown = _against_columns(conditions or [], tables)
    tables = _add_computed(tables, made, today)
    asked = [str(c["column"]).strip() for c in conditions]
    sort_by = sort_by or next((n for n, c in zip(asked, conditions, strict=True) if c["op"] in (">", ">=", "<", "<=")), None)
    picked, numbers = list(columns or []), list(number_columns or [])
    needed = list(dict.fromkeys(asked + picked + numbers + [n for n in (group_by, sort_by) if n]))
    used = [t for t in tables if all(_find(t, name) is not None for name in needed)]
    if not used:
        listing = "; ".join(f"{t.no}번 표: {', '.join(t.columns)}" for t in tables)
        raise TableError(f"이 열이 모두 있는 표를 찾지 못했습니다: {', '.join(needed)}. 있는 열 → {listing}")
    if len({tuple(t.columns) for t in used}) > 1:  # 요약표와 상세표를 섞어 세면 두 번 더해진다. 열이 같은 표(달마다 나눈 시트 등)만 합쳐 본다
        listing = "; ".join(f"{t.no}번 표({t.place}): {', '.join(t.columns)}" for t in used)
        raise TableError(f"맞는 표가 여럿입니다. table 번호를 정해 주세요 → {listing}")

    at = {name: _find(used[0], name) for name in [*used[0].columns, *needed]}
    every = [((t.no, r), row) for t in used for r, row in enumerate(t.rows)]

    def texts(name: str) -> list[str]:
        return [row[at[name]] for _, row in every]

    checks, cells = [_check(c, texts, today) for c in conditions], _Cells()
    free = {n: texts(n) for n in used[0].columns if at[n] not in {at[c.column] for c in checks} | ({at[group_by]} if group_by else set())}
    missed = _unused_words(question, free, [word for c in checks for word in c.words], used[0].columns)
    if not skip_question_check:
        _check_period(question, checks, today)
        if missed:  # 결과에 알림만 붙이면 조건이 빠진 숫자를 그대로 답했다 (12-23 실측) → 고친 뒤에 준다
            add = json.dumps([{"column": m["column"], "op": "in" if len(m["values"]) > 1 else "=", "value": ",".join(m["values"])} for m in missed], ensure_ascii=False)
            raise TableError(f"질문에 나온 값이 조건에 없습니다. conditions 에 빠진 조건: {add}. "
                             "줄을 고르는 조건이 아닌 말이면 skip_question_check 가 true 일 때 그대로 조회됩니다.")
    hits = [(where, row) for where, row in every if all(c.holds(row[at[c.column]], where, cells) for c in checks)]
    if not numbers:  # 요청이 없어도 숫자 열은 집계해 준다 (모델이 스스로 더하면 틀린다)
        numbers = [name for name in dict.fromkeys(picked or used[0].columns)
                   if any(filled := [row[at[name]] for _, row in hits]) and all(as_number(x) is not None and (as_date(x) is None) for x in filled if x)]

    def stats(rows: list, whole: dict[str, Decimal], share: str) -> dict[str, dict]:
        out = {}
        for name in numbers:
            values = [v for where, row in rows if (v := cells.read(as_number, name, where, row[at[name]])) is not None]
            if not values:
                continue
            total = sum(values, Decimal(0))
            out[name] = {"합계": show(total), "평균": show((total / len(values)).quantize(Decimal("0.0001"))), "최대": show(max(values)), "최소": show(min(values))}
            if whole.get(name):
                out[name][share] = show((total * 100 / whole[name]).quantize(Decimal("0.01")))
        return out

    def totals(rows: list) -> dict[str, Decimal]:
        return {name: sum((v for _, row in rows if (v := as_number(row[at[name]])) is not None), Decimal(0)) for name in numbers}

    if sort_by:
        # 숫자·날짜 → 글 → 빈칸. 큰 값부터 볼 때도 이 차례라 '확인중' 같은 글이 1위로 올라오지 않는다
        ranked: dict[int, list] = {0: [], 1: [], 2: []}
        for hit in hits:
            text = hit[1][at[sort_by]]
            ranked[2 if not text else 1 if _sort_key(text)[0] == 2 else 0].append(hit)
        for part in (ranked[0], ranked[1]):
            part.sort(key=lambda h: _sort_key(h[1][at[sort_by]]), reverse=bool(descending))
        hits = [*ranked[0], *ranked[1], *ranked[2]]
    result: dict[str, Any] = {
        "hint": (f"전체 {len(every)}줄을 모두 검사해 {len(hits)}줄이 맞았습니다. 먼저 질문의 조건이 아래 conditions 에 모두 들어갔는지 보고, 빠졌으면 넣어 다시 부르세요. "
                 "건수(matched_rows)와 집계(stats)는 서버가 맞은 줄 전체로 낸 값이니 다시 세거나 계산하지 말고 필요한 것만 그대로 쓰세요. "
                 "목록을 적을 때는 rows 를 이 순서대로 한 줄도 빼지 말고 옮기고, 다른 순서가 필요하면 sort_by 로 다시 부르세요. "
                 "어떤 열을 어떤 조건으로 찾았는지 답에 적으세요."),
        "today": str(today), "conditions": [shown.get(c.column, str(c)) for c in checks], "total_rows": len(every), "matched_rows": len(hits),
        **({"sorted_by": f"{sort_by} {'큰' if descending else '작은'} 값부터"} if sort_by else {}),
        "tables": [{"table": t.no, "place": t.place, **({"note": t.note} if t.note else {})} for t in used],
    }
    if missed:
        result["not_in_conditions"] = missed
    if checks and not hits:
        result["column_examples"] = {c.column: [_cut(x) for x in list(dict.fromkeys(filter(None, texts(c.column))))[:5]] for c in checks}
    if found := stats(hits, totals(every) if checks else {}, "표 전체 합계에서 이 조건에 맞은 줄이 차지하는 %"):
        result["stats"] = found
    if group_by:
        groups: dict[str, list] = {}
        for hit in hits:
            groups.setdefault(hit[1][at[group_by]] or "(빈칸)", []).append(hit)
        whole = totals(hits)
        result["groups"] = [{group_by: name, "rows": len(rows), **stats(rows, whole, "맞은 줄 합계에서 이 묶음이 차지하는 %")} for name, rows in list(groups.items())[:MAX_GROUPS]]
        if len(groups) > MAX_GROUPS:
            result["groups_left"] = len(groups) - MAX_GROUPS
    if not group_by or picked:
        names, page, size, last = picked or used[0].columns, [], 0, None
        for _, row in hits[offset:offset + PAGE_ROWS]:
            key = row[at[sort_by]] if sort_by else None
            if limit and len(page) >= limit and (key is None or key != last):  # 같은 값은 잘라 내지 않는다 (가장 낮은 것이 둘일 때)
                break
            size += sum(len(row[at[n]]) for n in names)
            if page and size > PAGE_CHARS:
                break
            page.append([row[at[n]] for n in names])
            last = key
        result["rows"] = _markdown(names, page)
        end = offset + len(page)
        result["next_offset"] = end if end < len(hits) and not limit else None
        if result["next_offset"] and not checks:
            result["hint"] += " 줄을 넘겨 보며 세거나 계산하지 말고 conditions·computed·group_by 로 구하세요."
    if unreadable := cells.report():
        result["unreadable"] = unreadable
        result["hint"] += " unreadable 의 칸은 값을 읽지 못해 조건·집계에서 빠졌습니다. 답에 밝히세요."
    if any("단위" in t.note for t in used):
        result["hint"] += " 표에 적힌 단위(note)를 답의 금액에도 적용하세요."
    if skipped := sum(t.totals for t in used):
        result["skipped_total_rows"] = skipped  # 표 안의 합계·소계 줄
    return result


# ── 도구 ────────────────────────────────────────────────
def _list(value: Any) -> list:
    """작은 모델은 배열을 글자로 보내기도 한다 ('["만기일"]')."""
    if isinstance(value, str) and value.strip():
        try:
            value = json.loads(value)
        except ValueError:
            value = [value]
    if value in (None, ""):
        return []
    return value if isinstance(value, list) else [value]


def _column(value: Any) -> str | None:
    """열 이름 하나. 작은 모델은 비울 자리에 "null" 이라고 적기도 한다."""
    name = str(value or "").strip()
    return None if name.casefold() in ("", "null", "none") else name


class TableQueryTool:
    spec = TABLE_QUERY_SPEC

    def __init__(self, *, session_factory=_session_factory) -> None:
        self.session_factory = session_factory

    async def run(self, call: ToolCall) -> ToolResult:
        from app.services.attachments import read_parsed

        args = call.arguments
        file_id = str(args.get("file_id") or "").strip()
        if not file_id.isdecimal() or len(file_id) > 18:
            return ToolResult(call.call_id, False, NOT_FOUND)
        offset, table, limit = args.get("offset") or 0, args.get("table") or None, args.get("limit") or None
        if any(type(n) is not int or n < 0 for n in (offset, table, limit) if n is not None):
            return ToolResult(call.call_id, False, "표 번호와 읽을 위치·줄 수를 확인해 주세요.")
        try:
            async with self.session_factory() as session:
                user = await session.scalar(select(User).where(User.login_id == call.principal.user_id, User.is_active))
                found = await read_parsed(session, int(file_id), user) if user else None
                await session.commit()
            if found is None:  # 없는 첨부와 권한 없는 첨부를 같은 문구로
                return ToolResult(call.call_id, False, NOT_FOUND)
            if found["parsed"] is None:
                return ToolResult(call.call_id, False, "이 서류는 표를 따로 조회할 수 없습니다. 표 조회 대상이 아닌 서류는 parse_doc 도구가 읽습니다.")
            tables = read_tables(found["parsed"])
            if not tables:
                return ToolResult(call.call_id, False, "이 서류에서 표를 찾지 못했습니다. 표가 없는 서류는 parse_doc 도구가 읽습니다.")
            ask = {"conditions": _list(args.get("conditions")), "columns": [str(c) for c in _list(args.get("columns"))],
                   "number_columns": [str(c) for c in _list(args.get("number_columns"))], "computed": _list(args.get("computed")),
                   "limit": limit, "group_by": _column(args.get("group_by")), "sort_by": _column(args.get("sort_by"))}
            asked = any(ask.values()) or table is not None
            answer = query(tables, **ask, descending=bool(args.get("descending")), table=table, offset=offset,
                           question=str(call.context.get("question") or "")[:2000],
                           skip_question_check=args.get("skip_question_check") is True) if asked else overview(tables, offset)
        except TableError as error:
            return ToolResult(call.call_id, False, str(error))
        except Exception:
            log.exception("표 조회 실패: %s", file_id)
            return ToolResult(call.call_id, False, "표를 조회할 수 없습니다. 잠시 뒤 다시 시도해 주세요.")
        payload = {"doc_id": file_id, "file_id": file_id, "filename": found["filename"], **answer, "missing_pages": found["missing_pages"]}
        return ToolResult(call.call_id, True, json.dumps(payload, ensure_ascii=False), data=payload)
