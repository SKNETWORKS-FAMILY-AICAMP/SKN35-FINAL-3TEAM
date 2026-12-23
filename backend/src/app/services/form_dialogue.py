"""직원의 말 → 회사 양식의 칸. 양식 이름·칸 이름은 여기에 적지 않고 양식의 빈칸 목록(FileForm)만 받는다.

모델이 하는 일은 두 가지다.
- read_turn : 이번 말에서 알게 된 값을 칸마다 '들은 말'과 함께 적는다. 근거를 같이 적게 하면 지어낸 값이 크게 준다.
- ask       : 무엇을 물을지는 코드(to_ask)가 정하고, 질문 문장만 모델이 쓴다.
모델이 적은 값 가운데 미심쩍은 것은 코드(doubts)가 골라 직원에게 '맞나요?' 로 확인받는다. 확인받기 전 값은 문서에 적지 않는다.

칸 하나의 상태(cell): {"value", "heard": 들은 말, "status": filled·check·unknown·blank, "why": 확인받는 까닭들, 그 밖의 표시}
"""

from __future__ import annotations

import datetime
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from langchain_core.language_models import BaseChatModel

from app.services.file_forms import Blank, FileForm

EMPLOYEE, ASSISTANT = "직원", "비서"
STATUS_LABEL = {"filled": "채움", "check": "확인", "unknown": "모름", "blank": "비움"}  # 모델에게 보일 이름
NO_VALUE_WORDS = re.compile("비워|비우|비움|빼|없|모르|모름|몰라|혼자|아직|미정|나중")
WEEKDAYS = "월화수목금토일"
DAYS = {"오늘": 0, "지금": 0, "어제": -1, "그제": -2, "그저께": -2, "내일": 1, "모레": 2}
COUNTS = {"하나": "1", "한": "1", "둘": "2", "두": "2", "셋": "3", "세": "3", "넷": "4", "네": "4", "다섯": "5",
          "여섯": "6", "일곱": "7", "여덟": "8", "아홉": "9", "열": "10"}
_BLANKISH = re.compile(r"미정|미확인|미기재|미입력|미상|확인 ?(필요|요망)|추후|모름|알 수 없|없음|^\W*$|^N/?A$")
_EXAMPLE = re.compile(r" ?\(예:.*?0일\)| ?\(예:.*\)|예: [\d. ]+\(요일\)|예: 0000년[^;]*|예: \d{4}년[^;]*")
_DATE_WITH_DAY = re.compile(r"((\d{4})\D{1,3}(\d{1,2})\D{1,3}(\d{1,2})[.일]?) ?\(([월화수목금토일])(?:요일)?\)")

Cells = dict[str, dict[str, Any]]
Talk = Sequence[Sequence[str]]  # [(직원|비서, 말), …]


# ── 글 비교 ──

def norm(text: Any) -> str:
    return re.sub(r"[\s,.()'\"‘’“”·:~\-]+", "", str(text))


def numbers(text: Any) -> set[str]:
    return {found.lstrip("0") or "0" for found in re.findall(r"\d+", str(text))}


def _words(text: str) -> list[str]:
    return [word for word in map(norm, text.replace("…", " ").split()) if word]


def heard(quote: str, said: Sequence[str]) -> bool:
    """들은 말의 낱말이 모두 직원의 말에 있는지."""
    all_said, words = norm(" ".join(said)), _words(quote)
    return bool(words) and all(word in all_said for word in words)


def _mostly_heard(quote: str, said: Sequence[str]) -> bool:
    all_said, words = norm(" ".join(said)), _words(quote)
    return bool(words) and sum(word in all_said for word in words) * 5 >= len(words) * 3


def right_weekday(value: str) -> str:
    """값에 날짜와 요일이 함께 있으면 요일을 달력대로 고친다."""
    def fix(found: re.Match) -> str:
        try:
            day = datetime.date(int(found[2]), int(found[3]), int(found[4]))
        except ValueError:
            return found[0]
        return f"{found[1]}({WEEKDAYS[day.weekday()]})"

    return _DATE_WITH_DAY.sub(fix, value)


def known_numbers(said: Sequence[str], today: datetime.date) -> set[str]:
    """직원의 말에서 나올 수 있는 숫자 (말한 숫자, 한글 수, 오늘·어제의 날짜, 오후 시각)."""
    text = " ".join(said)
    out = numbers(text) | {str(today.year)}
    out |= {value for word, value in COUNTS.items() if re.search(rf"(?<![가-힣]){word}(?![가-힣]{{2}})", text)}
    for word, shift in DAYS.items():
        if word in text:
            day = today + datetime.timedelta(days=shift)
            out |= {str(day.year), str(day.month), str(day.day)}
    if "오후" in text:
        out |= {str(int(hour) + 12) for hour in re.findall(r"(\d{1,2}) ?시", text) if int(hour) < 12}
    if "내년" in text:
        out.add(str(today.year + 1))
    if "작년" in text or "지난해" in text:
        out.add(str(today.year - 1))
    return out


# ── 이번 말 읽기 ──

@dataclass
class Turn:
    """이번 말에서 알게 된 것."""

    cells: Cells = field(default_factory=dict)
    blank: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    right: list[str] = field(default_factory=list)  # 우리가 적은 값이 맞다고 한 칸
    overflow: list[str] = field(default_factory=list)  # 양식에 줄이 모자라 넣지 못한 사람·항목
    unplaced: list[str] = field(default_factory=list)  # 어느 칸 말인지 몰라 넣지 못한 말

    @property
    def empty(self) -> bool:
        return not (self.cells or self.blank or self.unknown or self.right or self.overflow)


def _function(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": required}}}


def _record_tool(names: list[str], groups: Sequence[str]) -> dict:
    def cells(what: str) -> dict:
        hint = ". 혼자 했거나 한 명도 없으면 '전체'를 고른다" if groups else ""
        return {"type": "array", "description": what + hint,
                "items": {"type": "string", "enum": [*(f"{group} 전체" for group in groups), *names]}}

    item = {"type": "object", "required": ["칸", "말", "값"], "properties": {
        "칸": {"type": "string", "enum": names},
        "말": {"type": "string", "description": "직원의 말에서 글자 그대로, 15자 안팎"},
        "값": {"type": "string", "description": "양식에 적을 글. 고르는 칸이 여러 개면 | 로 잇는다"},
        "짐작": {"type": "boolean", "description": "직접 듣지 않고 계산하거나 미루어 안 값일 때만 true"}}}
    return _function("record", "직원의 말에서 알게 된 것을 양식 칸에 적는다.", {
        "비울 칸": cells("직원이 이번 말에서 비워 두라고 했거나 없다고 한 칸. 없으면 빈 목록"),
        "모르는 칸": cells("직원이 이번 말에서 모르겠다고 한 칸. 없으면 빈 목록"),
        "맞다고 한 칸": cells("직원이 우리가 적은 값이 맞다고 한 칸. 없으면 빈 목록"),
        "적을 칸": {"type": "array", "items": item, "description": "이번 말로 알게 되었거나 직원이 고쳐 말한 칸"},
    }, ["비울 칸", "모르는 칸", "맞다고 한 칸", "적을 칸"])


def _blank_line(form: FileForm, blank: Blank) -> str:
    row, hint = form.row_of(blank.name), blank.hint
    if row:
        group = form.rows[row[0]]
        hint = f"{group.hint} {row[1]}번째 줄의 {group.columns[row[2]]}"
    sheet = f"[{blank.at['sheet']}] " if "sheet" in blank.at else ""
    choices = f" / 다음 중에서만: {', '.join(blank.choices)}" if blank.choices else ""
    prose = f" / 문장으로 {blank.max_chars}자 이내" if blank.max_chars else ""
    return f"- {blank.name}: {sheet}{hint}{choices}{prose}"


def _with_extra_rows(form: FileForm, extra: int) -> FileForm:
    """되풀이되는 줄을 몇 줄 더 늘린 양식. 늘린 줄에 값이 들어오면 자리가 모자란 것이다."""
    more = tuple(Blank(name=f"{name}{number}.{column}", hint=hint, at={"extra": name})
                 for name, group in form.rows.items()
                 for number in range(group.count + 1, group.count + 1 + extra)
                 for column, hint in group.columns.items())
    return replace(form, blanks=form.blanks + more)


def _as_list(value: Any) -> list:
    if isinstance(value, str):  # 작은 모델은 목록을 글로 감싸 보내기도 한다
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return value if isinstance(value, list) else []


async def _call(model: BaseChatModel, tool: dict, messages: list[dict]) -> dict:
    """도구 하나를 꼭 부르게 하고 그 인자를 돌려준다."""
    reply = await model.bind_tools([tool], tool_choice=tool["function"]["name"]).ainvoke(messages)
    return reply.tool_calls[0]["args"] if reply.tool_calls else {}


async def read_turn(model: BaseChatModel, form: FileForm, prompt: str, today: datetime.date, talk: Talk, cells: Cells,
                    *, extra_rows: int = 0, first: bool = False) -> Turn:
    """이번 말(talk 의 마지막)에서 알게 된 것. 양식의 모든 칸을 한꺼번에 보여 준다
    (칸을 나눠 읽히면 남의 칸 이야기를 제 칸에 넣는다)."""
    wide = _with_extra_rows(form, extra_rows)
    names = [blank.name for blank in wide.blanks]
    filled = "\n".join(f"- {name}: {cell['value']} ({STATUS_LABEL[cell['status']]})" for name, cell in cells.items())
    system = prompt.format(
        today=f"{today.year}년 {today.month}월 {today.day}일 {WEEKDAYS[today.weekday()]}요일", title=form.title,
        blanks="\n".join(_blank_line(wide, blank) for blank in wide.blanks), filled=filled or "- 아직 없음")
    args = await _call(model, _record_tool(names, list(form.rows)), [
        {"role": "system", "content": system},
        *({"role": "user" if who == EMPLOYEE else "assistant", "content": text} for who, text in talk)])

    said, last = [text for who, text in talk if who == EMPLOYEE], talk[-1][1]
    turn = Turn(cells=_written(wide, _as_list(args.get("적을 칸")), said, cells),
                blank=_picked(wide, args.get("비울 칸")), unknown=_picked(wide, args.get("모르는 칸")),
                right=[name for name in _picked(wide, args.get("맞다고 한 칸")) if name in form.by_name])
    if not NO_VALUE_WORDS.search(last):  # 그런 말을 하지 않았는데 비우지 않게
        turn.blank, turn.unknown = [], []
    if not first and not (turn.blank or turn.unknown or turn.right):
        title = norm(form.title)  # 양식을 고르는 말은 뺀다
        turn.unplaced = [text for text in _unused(last, turn.cells)
                         if sum(norm(word) in title for word in text.split()) * 2 < len(text.split())]
    over: dict[str, list[str]] = {}
    for name in [name for name in turn.cells if name not in form.by_name]:
        over.setdefault(name.split(".")[0], []).append(turn.cells.pop(name)["value"])
    turn.overflow = [" ".join(values) for values in over.values()]
    turn.blank = [name for name in turn.blank if name in form.by_name]
    turn.unknown = [name for name in turn.unknown if name in form.by_name]
    return turn


def _written(form: FileForm, items: list, said: Sequence[str], cells: Cells) -> Cells:
    out: Cells = {}
    for item in items:
        blank = form.by_name.get(item.get("칸")) if isinstance(item, dict) else None
        value = clean(item.get("값")) if blank else ""
        if not value:
            continue
        cell = {"value": right_weekday(value), "heard": clean(item.get("말")), "guess": item.get("짐작") in (True, "true")}
        if not heard(cell["heard"], said) and (
                len(value) <= 20 and _BLANKISH.search(value) or not heard(value, said) and not blank.max_chars):
            continue  # 직원이 하지 않은 말을 근거로 댄 값
        parts = [norm(part) for part in re.split(r"[\s()/·,]+", cell["value"]) if norm(part)]
        if (not blank.max_chars and not blank.choices and not numbers(cell["value"])
                and not any(part in norm(cell["heard"]) for part in parts)):
            others = {**cells, **out}
            if any(norm(other["value"]) == norm(cell["value"]) for name, other in others.items() if name != blank.name):
                continue  # 댄 근거에 없고 다른 칸에서 베낀 값
            cell["off_quote"] = True
        out[blank.name] = cell
    return out


def clean(value: Any) -> str:
    """파일에 넣을 수 없는 제어 문자와 미리보기 표시(⟦¦⟧)를 뺀 글."""
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f⟦⟧¦]", "", str(value or "")).strip()


def _picked(form: FileForm, value: Any) -> list[str]:
    whole: dict[str, list[str]] = {}
    for blank in form.blanks:
        if row := form.row_of(blank.name):
            whole.setdefault(f"{row[0]} 전체", []).append(blank.name)
    return [name for item in _as_list(value) if isinstance(item, str) for name in whole.get(item, [item]) if name in form.by_name]


def _unused(text: str, cells: Cells) -> list[str]:
    """이번 말 가운데 어느 칸에도 쓰이지 않은 문장."""
    quotes, out = [norm(cell["heard"]) for cell in cells.values()], []
    for part in re.split(r"(?<=[가-힣)])[.!?]\s*|\n|(?<=[가-힣]), ", text):
        words = [word for word in map(norm, part.split()) if len(word) > 1]
        used = any(quote and (quote in norm(part) or norm(part) in quote or sum(w in quote for w in words) * 2 >= len(words))
                   for quote in quotes)
        if len(words) > 1 and not used:
            out.append(part.strip())
    return out


# ── 합치고 미심쩍은 칸 고르기 ──

def merge(form: FileForm, cells: Cells, turn: Turn, talk: Talk, today: datetime.date) -> None:
    """이번에 알게 된 것을 지금까지 적은 것(cells)에 합치고, 확인받을 칸을 정한다."""
    said = [text for who, text in talk if who == EMPLOYEE]
    last = said[-1:]
    fresh = {}
    for name, cell in turn.cells.items():
        old = (cells.get(name) or {}).get("value")
        based = _mostly_heard(cell["heard"], last) or heard(cell["value"], last)
        if not old or based and norm(cell["value"]) != norm(old):  # 이미 적은 칸은 이번 말에 근거가 있을 때만 바꾼다
            fresh[name] = cell | {"earlier": not old and not based and not form.by_name[name].max_chars}
    for name in turn.right:
        if cells.get(name, {}).get("status") == "check":
            cells[name] |= {"status": "filled", "why": []}
    spot = {blank.name: _place(blank) for blank in form.blanks}
    changed = {spot[name] for name in fresh if (cells.get(name) or {}).get("value")}
    for name, cell in cells.items():  # 한 줄에서 하나를 고쳤으면 같은 줄의 나머지도 다시 확인받는다
        if name not in fresh and cell["value"] and spot[name] in changed:
            cell |= {"status": "check", "row_changed": True}
    for name, cell in fresh.items():
        cells[name] = cell | {"status": "check", "why": []}
    for status, names in (("unknown", turn.unknown), ("blank", turn.blank)):
        for name in names:
            words = [word in last[0] for word in re.split(r"[ .\d]+", name) if word]
            named = all(words) if status == "unknown" else any(words)
            if name in fresh or (cells.get(name) or {}).get("value") and not named:
                continue  # 이미 적은 칸은 직원이 그 칸을 짚어 말할 때만 지운다 ('나머지는 모르겠어' 에 지워지지 않게)
            cells[name] = {"value": "", "heard": last[0], "status": status, "why": []}
    waiting = {name: cell for name, cell in cells.items() if cell["status"] == "check"}
    why = doubts(form, waiting, said, today, cells)
    for name in waiting:
        cells[name] |= {"status": "check" if name in why else "filled", "why": why.get(name, [])}


def doubts(form: FileForm, waiting: Cells, said: Sequence[str], today: datetime.date, cells: Cells) -> dict[str, list[str]]:
    """직원에게 확인받을 칸 → 까닭들."""
    every = {**{name: cell for name, cell in cells.items() if cell["value"]}, **waiting}
    allowed, spoken = known_numbers(said, today), " ".join(said)
    words, out = norm(spoken), {}
    # 있었던 일을 문단으로 적는 양식은 이야기 속 사람·날짜가 다른 칸에 잘못 들어가기 쉬워 더 자주 확인받는다
    story = any(blank.max_chars and not blank.optional for blank in form.blanks)
    for name, cell in waiting.items():
        blank, value, quote = form.by_name[name], cell["value"], norm(cell["heard"])
        why = [reason for key, reason in (("off_quote", "differs"), ("row_changed", "row_changed"), ("earlier", "earlier"))
               if cell.get(key)]
        if not blank.choices and numbers(value) - allowed:
            why.append("new_number")
        if blank.max_chars:
            why.append("prose")  # 뜻이 바뀌었는지는 기계로 못 가린다. 직원이 읽어 본다
        else:
            if cell.get("guess"):
                why.append("guess")
            if not heard(cell["heard"], said):
                why.append("not_said")
            if not blank.choices and not numbers(value):
                if not heard(re.sub(r"[()\[\]/·,]", " ", value), said):
                    why.append("differs")
                elif _cut_word(value, spoken):
                    why.append("cut_word")
            if quote and norm(value) and _said_once_used_twice(form, name, cell, every, quote, words):
                why.append("used_twice")
            if story and _not_named(blank, cell):
                why.append("not_named")
            if norm(value) and norm(value) in norm(form.title):
                why.append("guess")  # 양식 이름에 있는 낱말을 값으로 적었다
        if why:
            out[name] = why
    return out


def _cut_word(value: str, spoken: str) -> bool:
    """직원의 말에서 낱말 중간부터 잘라 온 값인지 ('차은결' → '은결')."""
    parts = [part for part in re.split(r"[\s()\[\]/·,]+", value) if re.fullmatch("[가-힣]+", part)]
    return any(not re.search(rf"(?<![가-힣]){re.escape(part)}", spoken) for part in parts)


def _said_once_used_twice(form: FileForm, name: str, cell: dict, every: Cells, quote: str, words: str) -> bool:
    """한 번 한 말을 여러 칸에 적었는지. '전부 양호'처럼 묶어 말했거나 그 칸을 짚어 말한 것은 괜찮다."""
    value = norm(cell["value"])
    same = [other for other, found in every.items() if not form.by_name[other].max_chars
            and norm(found["heard"]) == quote and norm(found["value"]) == value]
    if len(same) <= max(quote.count(value), 1) * max(words.count(quote), 1):
        return False
    if numbers(value):
        return True
    together = re.search("전부|모두|다 ", cell["heard"] + " ")
    named = any(len(word) > 1 and word in cell["heard"] for word in name.split())
    return not together and (form.row_of(name) is not None or not named)


def _not_named(blank: Blank, cell: dict) -> bool:
    """직원이 그 칸을 짚어 말하지 않았는지. '어제 김 대리가 잃어버렸다'를 보고한 날·보고한 사람 칸에 옮기는 일이 잦다."""
    if blank.choices:
        return any(choice in cell["value"] and choice not in cell["heard"] for choice in blank.choices)
    return not any(len(word) > 1 and word in cell["heard"] for word in re.split(r"[ .\d]+", blank.name))


# ── 무엇을 물을지 ──

def _place(blank: Blank) -> tuple:
    """양식에서 같은 자리(같은 문단, 같은 표의 줄)인지 가르는 열쇠."""
    at = blank.at
    if "sheet" in at:
        return at["sheet"], re.sub("[A-Z]", "", at["cell"])
    if "cell" in at:
        return "cell", *(at["cell"][:3] if len(at["cell"]) > 3 else at["cell"][:2])
    return "paragraph", at["paragraph"]


def to_ask(form: FileForm, cells: Cells) -> list[dict[str, Any]]:
    """아직 모르는 칸을 양식에서 같은 자리끼리 묶는다 (optional 칸은 뺀다): [{"cells", "name", "hint"}]"""
    places: dict[tuple, list[Blank]] = {}
    rows: dict[str, dict[int, list[tuple[Blank, str]]]] = {}
    for blank in form.blanks:
        if row := form.row_of(blank.name):
            rows.setdefault(row[0], {}).setdefault(row[1], []).append((blank, row[2]))
        elif not blank.optional and blank.name not in cells:
            places.setdefault(_place(blank), []).append(blank)
    asks = [{"cells": [blank.name for blank in blanks], "name": ", ".join(blank.name for blank in blanks),
             "hint": "; ".join(blank.hint for blank in blanks)} for blanks in places.values()]

    def value(blank: Blank) -> str:
        return (cells.get(blank.name) or {}).get("value") or ""

    for name, lines in rows.items():
        group = form.rows[name]
        used = {number: line for number, line in lines.items() if any(value(blank) for blank, _ in line)}
        everything = [blank.name for line in lines.values() for blank, _ in line]
        if not used and not any(cell in cells for cell in everything):
            asks.append({"cells": everything, "name": name,
                         "hint": f"{group.hint}이 있는지, 있으면 {'·'.join(group.columns.values())}"})
        for line in used.values():
            missing = [(blank, column) for blank, column in line if blank.name not in cells]
            who = " ".join(value(blank) for blank, _ in line if value(blank))
            if missing:
                asks.append({"cells": [blank.name for blank, _ in missing],
                             "name": f"{name} {who}의 " + ", ".join(column for _, column in missing),
                             "hint": f"{who}의 " + "·".join(group.columns[column] for _, column in missing)})
    return asks


def plain_question(ask: Mapping[str, Any]) -> str:
    return f"{ask['name']}: 어떻게 적을까요?"


async def ask(model: BaseChatModel, form: FileForm, prompt: str, asks: Sequence[Mapping[str, Any]], cells: Cells) -> list[str]:
    """물어볼 것마다 질문 문장 하나."""
    if not asks:
        return []
    known = "\n".join(f"- {name}: {cell['value']}" for name, cell in cells.items()
                      if cell["status"] == "filled" and not form.by_name[name].max_chars)  # 확인받지 않은 값으로 묻지 않는다
    keys = [str(number) for number in range(1, len(asks) + 1)]
    tool = _function("ask", "번호마다 직원에게 할 질문을 하나씩 적는다.",
                     {key: {"type": "string", "description": "물음표로 끝나는 질문 한 문장"} for key in keys}, keys)
    listed = "\n".join(f"{key}. {item['name']} — {_EXAMPLE.sub('', item['hint'])}" for key, item in zip(keys, asks, strict=True))
    args = await _call(model, tool, [{"role": "system", "content": prompt}, {"role": "user", "content": (
        f"양식: {form.title}\n이미 아는 값:\n{known or '- 없음'}\n\n물어볼 것:\n{listed}")}])
    return [clean(args.get(key)) or plain_question(item) for key, item in zip(keys, asks, strict=True)]
