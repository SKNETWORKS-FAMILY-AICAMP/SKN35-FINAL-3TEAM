# -*- coding: utf-8 -*-
"""번호 기호 알아보기: 글 앞머리의 '제3조(보고)', '①', '1.', '가.', '(1)' 같은 기호를 찾아 종류를 돌려준다.

기호는 세 집안으로 나눈다 (트리에서 위아래가 이 순서다: 일반 제목 > 법령 구조 > 항목)
  law   : 편·장·절·관·조 — 순서가 정해져 있다 (편이 장보다 위). 조는 '제N조(제목)' 꼴만 인정한다.
  root  : 부칙·별표·별지·서식 — 문서 맨 위 단계로 되돌아간다 (본문과 다른 섹션).
  item  : ①·1.·가.·1)·가)·(1)·(가)·㉮·Ⅰ.·1.1 — 단계가 정해져 있지 않다.
          문서마다 쓰는 순서가 달라서(법령: ① → 1. → 가. / 공문: 1. → 가. → 1) → 가) …),
          처음 나온 순서대로 쌓아 단계를 정한다 (tree.py 의 항목 스택).
bullet(○ ● □ - · ※ 등)은 기호로 보지 않는다 — 앞 항목에 딸린 글로 둔다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

HANGUL_ITEMS = "가나다라마바사아자차카타파하"          # 목(가.)·가) 등에 쓰는 글자 순서
CIRCLED = "".join(chr(c) for c in range(0x2460, 0x2474))   # ①~⑳
CIRCLED_HANGUL = "".join(chr(c) for c in range(0x326E, 0x327C))  # ㉮~㉻
ROMAN = "ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ"

LAW_ORDER = {"편": 0, "장": 1, "절": 2, "관": 3, "조": 4}

# 법령 구조: 편·장·절·관은 '제N장 총칙'처럼 뒤에 짧은 이름이 오거나 그것만 있는 줄.
# 본문 '제3장의 규정에 따라…' 같은 인용을 제목으로 잘못 보지 않도록, 바로 뒤가 공백·줄끝일 때만 인정한다.
_LAW_HEAD = re.compile(r"^제\s*(\d+)\s*(편|장|절|관)(?=\s|$)\s*(.{0,40})")
# 조: '제3조(보고)' 또는 '제3조의2(보고)'. 괄호 제목이 없으면 제목 항목(section_header)일 때만 인정한다.
_LAW_ARTICLE = re.compile(r"^제\s*(\d+)\s*조(?:\s*의\s*(\d+))?\s*(?:\(([^()]{1,40})\)|(?=\s|$))")
# 부칙·별표…: 뒤가 공백·줄끝·괄호일 때만 ('서식을 제출한다' 같은 본문은 아님)
_ROOT = re.compile(r"^[\[【<]?\s*(부\s*칙|별\s*표|별\s*지|서\s*식)(?:\s*(?:제\s*)?\d+(?:\s*호)?)?\s*[\]】>]?(?=\s|$|\()")

_ITEM_RULES = [
    # (종류 이름, 정규식) — 앞에서부터 처음 맞는 것. 종류 이름이 곧 '같은 단계' 판정 기준이다.
    ("circled", re.compile(rf"^([{CIRCLED}])\s*")),
    ("circled_hangul", re.compile(rf"^([{CIRCLED_HANGUL}])\s*")),
    ("roman", re.compile(rf"^([{ROMAN}]|[IVX]{{1,4}})\.\s+")),
    ("decimal2", re.compile(r"^(\d+\.\d+)\.?\s+")),                 # 1.1  (1.5배 같은 숫자는 뒤 공백으로 거른다)
    ("num_dot", re.compile(r"^(\d{1,2})\.(?!\d)\s*")),              # 1.
    ("hangul_dot", re.compile(rf"^([{HANGUL_ITEMS}])\.\s+")),       # 가.
    ("num_paren", re.compile(r"^(\d{1,2})\)\s*")),                  # 1)
    ("hangul_paren", re.compile(rf"^([{HANGUL_ITEMS}])\)\s+")),     # 가)
    ("paren_num", re.compile(r"^\((\d{1,2})\)\s*")),                # (1)
    ("paren_hangul", re.compile(rf"^\(([{HANGUL_ITEMS}])\)\s+")),   # (가)
]


@dataclass
class Mark:
    family: str          # law / root / item
    kind: str            # law: 편·장·절·관·조 / root: 부칙·별표… / item: circled, num_dot …
    label: str           # 기호를 포함한 제목 줄 (예: '제3조(보고)', '제1장 총칙', '①')
    rest: str            # 기호 뒤에 남은 본문 ('제3조(보고) 부서장은…' → '부서장은…')


def find_mark(text: str, is_heading: bool = False) -> Mark | None:
    """글 앞머리 기호를 찾는다. is_heading: 파서가 제목으로 본 항목이면 느슨하게(괄호 없는 '제3조'도) 인정."""
    s = text.strip()
    if not s:
        return None
    m = _ROOT.match(s)
    if m and (is_heading or len(s) <= 40):
        kind = re.sub(r"\s+", "", m.group(1))
        return Mark("root", kind, s if len(s) <= 60 else s[:m.end()].strip(), s[m.end():].strip() if len(s) > 60 else "")
    m = _LAW_ARTICLE.match(s)
    if m and (m.group(3) is not None or is_heading):
        return Mark("law", "조", s[:m.end()].strip(), s[m.end():].strip())
    m = _LAW_HEAD.match(s)
    if m:
        name = m.group(3).strip()
        # 장 이름은 짧다. 뒤가 길게 이어지면(문장) 본문 인용으로 본다 — 단 제목 항목이면 그대로 인정
        if is_heading or len(name) <= 20:
            return Mark("law", m.group(2), s, "")
    for kind, rx in _ITEM_RULES:
        m = rx.match(s)
        if m:
            return Mark("item", kind, s[:m.end()].strip(), s[m.end():].strip())
    return None


def split_inline_circled(text: str) -> list[str]:
    """한 덩어리로 붙어 나온 '① … ② … ③ …'를 항마다 나눈다.
    번호가 1씩 이어질 때만 자른다 — 본문 속 '①에 따른'처럼 앞 항을 가리키는 인용은 순서가 맞지 않아 그대로 둔다."""
    s = text
    first = s.lstrip()[:1]
    if first not in CIRCLED:
        return [text]
    expect = CIRCLED.index(first) + 1
    cuts = []
    for i, ch in enumerate(s):
        if i == 0 or ch not in CIRCLED:
            continue
        if CIRCLED.index(ch) == expect and s[i - 1].isspace():
            cuts.append(i)
            expect += 1
    if not cuts:
        return [text]
    parts, prev = [], 0
    for c in cuts:
        parts.append(s[prev:c].strip())
        prev = c
    parts.append(s[prev:].strip())
    return [p for p in parts if p]
