"""개인정보 검사 (가드레일 2단계). 규칙: config/guardrail/pii_ko.yaml.

1. 발송 메일 본문 검사 (PiiMailRule, 권한 판정 앞에 둔다. permission/customer_mail.py 와 같은 감싸기 방식)
   - 주민·외국인등록번호, 카드번호 → 거부 (업무상 메일로 보낼 일이 거의 없다)
   - 계좌·휴대전화·여권·운전면허 → 막지 않고 승인 카드에 경고를 붙인다 (HITL: 사람이 보고 정한다)
   - 사무실 전화·이메일·사업자번호는 서명·안내에 흔해서 표시하지 않는다
   어떤 종류를 거부·경고할지는 pii_ko.yaml 의 mail_policy 에서 정한다.
2. LLM 에 가는 도구 결과에서 고객 이메일 가리기 (mask_emails)
   - 고객 안내는 서버가 대출 ID 로 주소를 찾아 보내므로 LLM 은 주소를 알 필요가 없다.
   - 화면용 원본 데이터(ToolResult.data)는 그대로 둔다.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

import yaml

from contracts.permission import Decision, PermissionChecker, PermissionResult, ToolCall
from guardrail.engine import RULES_DIR, PiiHit, PiiRules, mask_piece

MAIL_TOOL = "send_mail"
ENTITY_NAMES = {
    "RRN": "주민등록번호", "FRN": "외국인등록번호", "CARD": "카드번호", "ACCOUNT": "계좌번호",
    "MOBILE": "휴대전화번호", "PHONE": "전화번호", "EMAIL": "이메일", "PASSPORT": "여권번호",
    "DRIVER": "운전면허번호", "BIZNO": "사업자등록번호", "CUSTOMER_NAME": "고객 이름",
}


@lru_cache(maxsize=1)
def _rules() -> PiiRules:
    return PiiRules(RULES_DIR / "pii_ko.yaml")


@lru_cache(maxsize=1)
def mail_policy() -> dict[str, frozenset[str]]:
    data = yaml.safe_load((RULES_DIR / "pii_ko.yaml").read_text(encoding="utf-8")).get("mail_policy", {})
    return {"block": frozenset(data.get("block", [])), "warn": frozenset(data.get("warn", []))}


def scan(text: str) -> list[PiiHit]:
    return _rules().detect(text or "")


def _describe(hits: list[PiiHit]) -> str:
    """'계좌번호 1개(******-**-**4567)' 처럼 종류·개수·가린 값. 원문 번호는 화면·로그에 다시 쓰지 않는다."""
    by_kind: dict[str, list[str]] = {}
    for hit in hits:
        by_kind.setdefault(hit.entity, []).append(mask_piece(hit.text, hit.mask_kind))
    return ", ".join(f"{ENTITY_NAMES.get(k, k)} {len(v)}개({', '.join(v[:3])})" for k, v in by_kind.items())


class PiiMailRule:
    """send_mail 의 제목·본문에서 개인정보를 찾아 거부하거나 승인 카드에 경고를 붙인다. 관리자도 예외 없다."""

    def __init__(self, inner: PermissionChecker) -> None:
        self.inner = inner

    async def check(self, call: ToolCall) -> PermissionResult:
        if call.tool_name != MAIL_TOOL:
            return await self.inner.check(call)
        text = "\n".join(str(call.arguments.get(key) or "") for key in ("subject", "body"))
        hits = scan(text)
        policy = mail_policy()
        blocked = [h for h in hits if h.entity in policy["block"]]
        if blocked:
            return PermissionResult(Decision.DENY, f"메일에 보내면 안 되는 개인정보가 있어 보낼 수 없습니다: {_describe(blocked)}",
                                    "pii-mail-block")
        result = await self.inner.check(call)
        warned = [h for h in hits if h.entity in policy["warn"]]
        if not warned or result.decision is Decision.DENY:
            return result
        # 막지 않고 사람에게 보여 준다 (원래 허용이었어도 승인 카드로 올린다)
        reason = (result.reason + "\n" if result.reason else "") + f"⚠ 본문에 개인정보로 보이는 값이 있습니다: {_describe(warned)}"
        return PermissionResult(Decision.ASK, reason, result.rule_id or "pii-mail-warn")


_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")


def mask_emails(value: Any) -> Any:
    """dict·list·문자열 안의 이메일 주소를 h***@example.com 처럼 가린다 (LLM 에 보내는 내용용)."""
    if isinstance(value, str):
        return _EMAIL.sub(lambda m: mask_piece(m.group(0), "email"), value)
    if isinstance(value, dict):
        return {k: mask_emails(v) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_emails(v) for v in value]
    return value
