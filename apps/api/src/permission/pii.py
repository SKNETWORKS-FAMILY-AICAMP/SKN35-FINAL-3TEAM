"""고유식별정보·금융 식별번호 가리기 (주민·외국인등록번호, 카드번호, 계좌번호).

모델(원격 LLM)·대화 기록·화면·감사 로그 어디에도 원래 번호가 남지 않게, 들어오는 길목에서 가린다.
  - 직원이 입력한 질문 (services/chat.py)
  - 툴 결과: 첨부 문서 읽기·메일 읽기 등 모든 툴 (harness/runner.py _handle_tool_call, mask_tool_output)
  - 화면에 나가는 답 (services/chat.py) · 감사 로그의 툴 인자 (permission/audit.py)
틀릴 때는 가리는 쪽으로 틀린다: 날짜처럼 생긴 13자리, 하이픈으로 묶인 10~14자리 숫자는 실제 번호가 아니어도 가린다.
전화번호(0으로 시작하는 2~3묶음)와 사업자등록번호(3-2-5)는 업무에 필요해서 가리지 않는다.
"""
from __future__ import annotations

import json
import re

# 숫자 묶음의 경계: 앞뒤가 영문·숫자·하이픈이 아니면 된다 (한글 조사가 바로 붙어도 잡는다: "…-234로 입금")
_L, _R = r"(?<![0-9A-Za-z-])", r"(?![0-9A-Za-z-])"
# 주민·외국인등록번호: 앞 6자리가 날짜(YYMMDD)이고 뒷자리 첫 숫자가 1~8. 앞 7자리만 남긴다 (900101-1******)
_RRN = re.compile(_L + r"(\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))(?:\s?[-–]\s?|)([1-8])\d{6}" + _R)
# 카드번호: 4-4-4-4 / 4-6-5(아멕스) 묶음, 또는 붙여 쓴 15~16자리(룬 검사 통과). 앞 4자리·끝 4자리만 남긴다
_CARD_GROUPED = re.compile(_L + r"(?:\d{4}([- ])\d{4}\1\d{4}\1\d{4}|\d{4}([- ])\d{6}\2\d{5})" + _R)
_CARD_PLAIN = re.compile(_L + r"\d{15,16}" + _R)
# 계좌번호: 하이픈으로 3~4묶음, 숫자 10~14자리. 또는 '계좌' 바로 뒤의 붙여 쓴 10~14자리
_ACCOUNT = re.compile(_L + r"\d{2,6}(?:-\d{1,6}){2,3}" + _R)
_ACCOUNT_LABELED = re.compile(r"(계좌(?:번호)?\s*[:：]?\s*)(\d{10,14})(?!\d)")
_PHONE = re.compile(r"0\d{1,2}-\d{3,4}-\d{4}")
_BIZ_NO = re.compile(r"\d{3}-\d{2}-\d{5}")


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def _keep_ends(number: str, head: int, tail: int) -> str:
    """숫자만 세어 앞 head 자리와 끝 tail 자리를 남기고 나머지 숫자를 * 로 바꾼다 (하이픈·공백은 그대로)."""
    count = sum(ch.isdigit() for ch in number)
    out, seen = [], 0
    for ch in number:
        if ch.isdigit():
            seen += 1
            out.append(ch if seen <= head or seen > count - tail else "*")
        else:
            out.append(ch)
    return "".join(out)


def _account(match: re.Match) -> str:
    number = match.group(0)
    digits = sum(ch.isdigit() for ch in number)
    if not 10 <= digits <= 14 or _PHONE.fullmatch(number) or _BIZ_NO.fullmatch(number):
        return number
    return _keep_ends(number, min(len(number.split("-")[0]), 3), 3)


def _card_plain(match: re.Match) -> str:
    number = match.group(0)
    return _keep_ends(number, 4, 4) if _luhn(number) else number


def mask_pii(text: str) -> str:
    """주민·외국인등록번호, 카드번호, 계좌번호를 가린다. 없으면 받은 문자열 그대로."""
    if not text or not any(ch.isdigit() for ch in text):
        return text
    text = _RRN.sub(lambda m: f"{m.group(1)}-{m.group(2)}******", text)
    text = _CARD_GROUPED.sub(lambda m: _keep_ends(m.group(0), 4, 4), text)
    text = _CARD_PLAIN.sub(_card_plain, text)
    text = _ACCOUNT_LABELED.sub(lambda m: m.group(1) + _keep_ends(m.group(2), 3, 3), text)
    return _ACCOUNT.sub(_account, text)


def mask_tool_output(text: str) -> str:
    """툴 결과용. JSON 이면 문자열 값만 가리고 소수·구조는 그대로 둔다. JSON 이 아니면 mask_pii 와 같다.

    글 전체에 mask_pii 를 씌우면 검색 점수 0.3406370161516381 의 소수점 뒤 16자리가 카드번호(룬 검사 통과)로
    가려져 JSON 이 깨진다 (2026-12-04 평가: 규정 질문의 약 19%에서 검색 결과를 못 읽어 '근거 없음'이 됨).
    정수 값은 예전처럼 번호 모양이면 가린 문자열로 바꾼다 (계좌·카드번호를 숫자로 돌려주는 툴 대비).
    """
    if not text or not any(ch.isdigit() for ch in text) or text.lstrip()[:1] not in ("{", "["):
        return mask_pii(text)
    try:
        data = json.loads(text)
    except ValueError:
        return mask_pii(text)
    return json.dumps(_mask_values(data), ensure_ascii=False)


def _mask_values(value):
    if isinstance(value, str):
        return mask_pii(value)
    if isinstance(value, list):
        return [_mask_values(v) for v in value]
    if isinstance(value, dict):
        return {k: _mask_values(v) for k, v in value.items()}
    if isinstance(value, int) and not isinstance(value, bool):
        masked = mask_pii(str(value))
        return value if masked == str(value) else masked
    return value   # 소수·참거짓·null 은 번호가 아니다
