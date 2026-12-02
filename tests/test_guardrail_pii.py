"""가드레일 2단계: 개인정보 (발송 메일 본문 검사, LLM 에 가는 고객 이메일 가리기).

확인하는 것
- 주민·카드번호가 든 메일은 관리자여도 거부한다. 거부 이유에 원래 번호를 다시 쓰지 않는다.
- 계좌·휴대전화는 막지 않고 승인 카드로 올리며 경고를 붙인다 (원래 허용이어도).
- 사무실 전화·이메일만 있는 평범한 업무 메일은 원래 판정 그대로다 (오탐 없음).
- 메일 말고 다른 도구는 검사하지 않는다.
- 이메일 가리기는 중첩된 dict·list 안까지 적용된다.
"""

from __future__ import annotations

from contracts.permission import Decision, PermissionResult, Principal, ToolCall
from guardrail.pii import PiiMailRule, mask_emails

ADMIN = Principal("admin", ("admin",), {"dept_id": 1})


class Fixed:
    def __init__(self, decision: Decision, reason: str = "원래 판정") -> None:
        self.result = PermissionResult(decision, reason, "base-rule")

    async def check(self, call: ToolCall) -> PermissionResult:
        return self.result


def mail(body: str, subject: str = "안내") -> ToolCall:
    return ToolCall("c1", "send_mail", {"to": ["kim@bank.example"], "subject": subject, "body": body}, ADMIN, "s1")


async def test_rrn_and_card_are_blocked_even_for_admin():
    rule = PiiMailRule(Fixed(Decision.ALLOW))
    r = await rule.check(mail("고객 주민번호 900101-1234567 확인 부탁드립니다"))
    assert r.decision is Decision.DENY and r.rule_id == "pii-mail-block"
    assert "1234567" not in r.reason and "900101-1******" in r.reason  # 원래 번호를 다시 쓰지 않는다
    r = await rule.check(mail("결제 카드 4111-1111-1111-1111 로 처리"))
    assert r.decision is Decision.DENY


async def test_account_and_mobile_raise_to_approval_with_warning():
    rule = PiiMailRule(Fixed(Decision.ALLOW, ""))
    r = await rule.check(mail("입금 계좌: 국민 123456-01-234567, 연락처 010-1234-5678"))
    assert r.decision is Decision.ASK
    assert "계좌번호" in r.reason and "휴대전화번호" in r.reason and "234567" not in r.reason

    asked = PiiMailRule(Fixed(Decision.ASK, "메일이 발송됩니다"))
    r = await asked.check(mail("입금 계좌: 국민 123456-01-234567"))
    assert r.decision is Decision.ASK and r.reason.startswith("메일이 발송됩니다") and r.rule_id == "base-rule"


async def test_inner_deny_wins_over_warning():
    r = await PiiMailRule(Fixed(Decision.DENY, "받는 사람 불가")).check(mail("계좌 국민 123456-01-234567"))
    assert r.decision is Decision.DENY and r.reason == "받는 사람 불가"


async def test_plain_business_mail_keeps_original_decision():
    body = "내일 회의 자료 첨부합니다. 문의는 help@bank.example 또는 사무실 전화 02-123-4567 로 주세요. 금리 3.5%, 2026-12-02 기준."
    r = await PiiMailRule(Fixed(Decision.ASK, "메일이 발송됩니다")).check(mail(body))
    assert (r.decision, r.reason) == (Decision.ASK, "메일이 발송됩니다")


async def test_other_tools_are_not_scanned():
    call = ToolCall("c2", "search_doc", {"query": "900101-1234567"}, ADMIN, "s1")
    r = await PiiMailRule(Fixed(Decision.ALLOW)).check(call)
    assert r.decision is Decision.ALLOW


def test_mask_emails_nested():
    payload = {"items": [{"customer": "홍*동", "email": "hong.gd@example.com"}], "note": "x@y.co 로"}
    masked = mask_emails(payload)
    assert masked["items"][0]["email"] == "h***@example.com"
    assert masked["note"] == "x***@y.co 로"
    assert payload["items"][0]["email"] == "hong.gd@example.com"  # 원본(화면용)은 그대로
