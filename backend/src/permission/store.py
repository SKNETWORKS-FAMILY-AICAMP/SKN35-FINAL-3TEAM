"""권한·감사의 DB 저장소: 정책 규칙 읽기 · 감사 로그 쓰기 · 문서 등급 조회.

- Principal.user_id 는 로그인 ID(users.login_id)다 (툴 서비스들과 같은 약속). DB 의 users.id 는 여기서 찾아 넣는다.
- ToolCall.agent_id · session_id · run_id 는 문자열로 오므로, DB 칸 형식(정수·UUID)에 맞지 않으면 비워 둔다.
- 세션은 session_factory() 가 여는 비동기 컨텍스트 매니저로 받는다 (기본: db.engine.session_scope).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import load_yaml
from db.models import AuditLog, Doc, PolicyRule as PolicyRuleRow, User
from permission.checker import CachedPolicyChecker, rule_matches
from permission.contracts import AuditRecord, Condition, Decision, PermissionResult, PolicyRule, ToolCall

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


def _default_sessions() -> AbstractAsyncContextManager[AsyncSession]:
    from db.engine import session_scope

    return session_scope()


@dataclass(frozen=True)
class PermissionConfig:
    default_decision: Decision
    policy_cache_seconds: float
    audit_max_chars: int
    mask_patterns: Mapping[str, str]
    mask_text: str


def load_permission_config(path: str | Path | None = None) -> PermissionConfig:
    raw = load_yaml("permission.yaml", path)
    audit = raw["audit"]
    return PermissionConfig(
        default_decision=Decision(raw["default_decision"]),
        policy_cache_seconds=float(raw["policy_cache_seconds"]),
        audit_max_chars=int(audit["max_chars"]),
        mask_patterns=dict(audit.get("mask_patterns") or {}),
        mask_text=audit["mask_text"],
    )


# ── 정책 규칙 ───────────────────────────────────────────

def rule_from_row(row: PolicyRuleRow) -> PolicyRule:
    conditions = tuple(
        Condition(attr=c["attr"], op=c["op"], value=c.get("value"), value_from=c.get("value_from"))
        for c in row.conditions or ()
    )
    return PolicyRule(id=row.policy_rule_id, tool=row.tool, decision=Decision(row.decision),
                      roles=tuple(row.roles or ()), reason=row.reason or "", conditions=conditions)


def db_rule_source(sessions: SessionFactory = _default_sessions):
    """켜진 규칙을 priority 순으로 읽는다."""

    async def load() -> list[PolicyRule]:
        async with sessions() as session:
            rows = await session.scalars(
                select(PolicyRuleRow).where(PolicyRuleRow.enabled, PolicyRuleRow.mode == "enforce")
                .order_by(PolicyRuleRow.priority, PolicyRuleRow.policy_rule_id))
            return [rule_from_row(r) for r in rows]

    return load


STRICTNESS = {Decision.ALLOW: 0, Decision.ASK: 1, Decision.DENY: 2}
SUPERVISED_RULES = {"org-internal-mail", "org-credit-submit"}  # 이 규칙의 승인은 상급 승인자가 본다


# (세션, 볼 사람 users.id, 문서 번호들, 보내는 사람 users.id) → 그중 볼 수 없는 문서 번호 (app/services/attachments.unreadable_docs)
UnreadableDocs = Callable[[AsyncSession, int, Iterable[str], int], Awaitable[Collection[str]]]


async def recipient_denial(session: AsyncSession, envelope: Mapping[str, Any], recipient_ids: Collection[int], sender_id: int,
                           unreadable: UnreadableDocs | None) -> PermissionResult | None:
    """이번 실행이 읽은 문서(envelope: label·sources)를 받는 사람에게 보내도 되는지. 안 되면 거부, 되면 None.
    등급이 맞아도 받는 사람이 직접 찾아 볼 수 없는 문서(다른 부서 문서·지운 문서)면 막는다. unreadable 이 없으면 확인할 수 없으므로 막는다.
    메일 발송과 워크플로 알림·승인 요청이 같이 쓴다."""
    grade, sources = envelope.get("label"), envelope.get("sources") or []
    recipient_grades = (await session.scalars(select(User.security_grade).where(User.id.in_(recipient_ids)))).all()
    if (grade is not None and type(grade) is not int) or (grade is None and sources):
        return PermissionResult(Decision.DENY, "읽은 문서의 등급을 확인할 수 없어 보낼 수 없습니다.", "org-recipient-grade")
    if grade is not None and grade > min(recipient_grades):
        # 누구의 등급이 낮은지는 알리지 않는다 (남의 열람 등급을 떠볼 수 없게)
        return PermissionResult(Decision.DENY, "읽은 문서의 등급이 받는 사람의 열람 등급보다 높아 보낼 수 없습니다. "
                                "받는 사람이 여러 명이면 한 명만 등급이 낮아도 보낼 수 없습니다.", "org-recipient-grade")
    if sources:
        for recipient_id in recipient_ids:
            if unreadable is None or await unreadable(session, recipient_id, sources, sender_id):
                return PermissionResult(Decision.DENY, "받는 사람이 볼 수 없는 문서를 읽은 내용이라 보낼 수 없습니다. "
                                        "받는 사람이 여러 명이면 한 명만 볼 수 없어도 보낼 수 없습니다.", "org-recipient-access")
    return None


class DepartmentPolicyChecker(CachedPolicyChecker):
    """Resolve department-policy approvals using current staff and mail records."""

    def __init__(self, sessions: SessionFactory, config: PermissionConfig, unreadable: UnreadableDocs | None = None) -> None:
        super().__init__(db_rule_source(sessions), config.default_decision, config.policy_cache_seconds)
        self.sessions = sessions
        self.unreadable = unreadable

    async def _matching(self, call: ToolCall, modes: tuple[str, ...]) -> list[tuple[str, PolicyRule]]:
        async with self.sessions() as session:
            rows = await session.scalars(select(PolicyRuleRow).where(
                PolicyRuleRow.enabled, PolicyRuleRow.mode.in_(modes),
            ).order_by(PolicyRuleRow.priority, PolicyRuleRow.policy_rule_id))
            matches = [(row.mode, rule_from_row(row)) for row in rows]
        return [(mode, rule) for mode, rule in matches if rule_matches(rule, call)]

    async def supplemental_rules(self, call: ToolCall) -> list[tuple[str, PolicyRule]]:
        return await self._matching(call, ("observe", "mask"))

    async def _escalate(self, call: ToolCall, result: PermissionResult) -> tuple[PermissionResult, bool]:
        """올리기(escalate) 규칙: 적용 규칙으로 정한 결정을 더 엄하게만 바꾼다 (예: 보낼 글의 Siren 위험 분류).
        거부는 그대로, 허용은 그 규칙의 결정으로, 승인은 승인 흐름(수신자 확인·상급 승인자)을 그대로 두고 사유만 덧붙인다.
        돌려주는 bool: 올리기 규칙이 결정을 바꿨는지 (바꾼 승인은 상급 승인자가 본다)."""
        raised = False
        for _, rule in await self._matching(call, ("escalate",)):
            if STRICTNESS[rule.decision] <= STRICTNESS[result.decision]:
                if rule.decision is Decision.ASK and result.decision is Decision.ASK and rule.reason not in result.reason:
                    result = replace(result, reason=f"{result.reason} {rule.reason}".strip())
                continue
            result, raised = PermissionResult(rule.decision, rule.reason, rule.id), True
        return result, raised

    async def check(self, call: ToolCall) -> PermissionResult:
        result, raised = await self._escalate(call, await super().check(call))
        if result.decision is not Decision.ASK or not (raised or result.rule_id in SUPERVISED_RULES):
            return result
        async with self.sessions() as session:
            if result.rule_id == "org-internal-mail":
                # Fail closed for unverified recipients and unknown document grades.
                recipients = [address for key in ("to", "cc", "bcc") for address in (call.arguments.get(key) or [])]
                if not recipients or any(not isinstance(address, str) for address in recipients):
                    return PermissionResult(Decision.DENY, "내부 수신자를 확인할 수 없습니다.", "org-unverified-recipient")
                owners = (await session.execute(text("""
                    SELECT lower(m.email) AS email, u.id
                    FROM mail_account m JOIN users u ON u.id = m.owner_user_id
                    WHERE u.is_active AND lower(m.email) = ANY(:addresses)
                """), {"addresses": [address.strip().lower() for address in recipients]})).all()
                known = {row.email for row in owners}
                if any(address.strip().lower() not in known for address in recipients):
                    return PermissionResult(Decision.DENY, "확인된 내부 메일 주소로만 발송할 수 있습니다.", "org-unverified-recipient")
                sender_id = await session.scalar(select(User.id).where(User.login_id == call.principal.user_id))
                if denied := await recipient_denial(session, call.context.get("envelope", {}), {row.id for row in owners},
                                                    sender_id, self.unreadable):
                    return denied

            approver = await session.scalar(text("""
                SELECT candidate.login_id
                FROM users requester
                JOIN dept d ON d.id = requester.dept_id
                JOIN users candidate ON candidate.is_active AND candidate.id <> requester.id
                JOIN user_role r ON r.user_id = candidate.id
                WHERE requester.is_active AND requester.login_id = :requester
                  AND (
                    (d.head_user_id IS DISTINCT FROM requester.id AND candidate.id = d.head_user_id
                     AND candidate.dept_id = requester.dept_id AND r.role = 'dept_head')
                    OR (d.head_user_id = requester.id AND r.role = 'admin')
                  )
                ORDER BY candidate.id LIMIT 1
            """), {"requester": call.principal.user_id})
        if approver is None:
            return PermissionResult(Decision.DENY, "지정할 수 있는 상급 승인자가 없습니다.", "org-no-approver")
        return replace(result, approver=approver)


# ── 감사 로그 ───────────────────────────────────────────

class Clipper:
    """긴 값은 앞부분만, 개인정보 패턴은 가려서 남긴다."""

    def __init__(self, max_chars: int, patterns: Mapping[str, str], mask_text: str) -> None:
        self.max_chars = max_chars
        self.patterns = [re.compile(p) for p in patterns.values()]
        self.mask_text = mask_text

    def __call__(self, value: Any) -> Any:
        if isinstance(value, str):
            for pattern in self.patterns:
                value = pattern.sub(self.mask_text, value)
            if len(value) > self.max_chars:
                return value[: self.max_chars] + f"…(+{len(value) - self.max_chars}자)"
            return value
        if isinstance(value, Mapping):
            return {k: self(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self(v) for v in value]
        return value


def audit_clipper(config: PermissionConfig) -> Clipper:
    return Clipper(config.audit_max_chars, config.mask_patterns, config.mask_text)


@cache
def _default_clipper() -> Clipper:
    return audit_clipper(load_permission_config())


def audit_text(value: str | None) -> str | None:
    """사람이 적은 글(승인·거절 사유)을 감사 로그에 남길 모양으로. 고칠 수 없는 기록이라 개인정보를 가리고 남긴다."""
    return _default_clipper()((value or "").strip()) or None


def _as_int(value: str | None) -> int | None:
    return int(value) if value is not None and value.isdigit() else None


def as_uuid(value: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None


class DbAuditLogger:
    """AuditRecord 1건 = audit_log 1행 (추가만 된다)."""

    def __init__(self, clip: Clipper, sessions: SessionFactory = _default_sessions) -> None:
        self.clip = clip
        self.sessions = sessions

    def row(self, record: AuditRecord, user_pk: int) -> dict[str, Any]:
        call, p = record.call, record.call.principal
        return {
            "event_type": record.event_type,
            "call_id": call.call_id,
            "session_id": as_uuid(call.session_id),
            "run_id": as_uuid(call.run_id),
            "user_id": user_pk,
            "agent_id": _as_int(call.agent_id),
            "tool_name": call.tool_name,
            "arguments": self.clip(call.arguments),
            "principal_snapshot": self.clip({"user_id": p.user_id, "roles": list(p.roles), **p.attributes}),
            "context": self.clip(call.context),
            "decision": record.result.decision.value,
            "reason": record.result.reason or None,
            "rule_id": record.result.rule_id,
            "approval": record.approval,
            "executed": record.executed,
            "tool_ok": record.tool_ok,
            "ts": record.timestamp,
        }

    async def log(self, record: AuditRecord) -> None:
        login_id = record.call.principal.user_id
        async with self.sessions() as session:
            user_pk = await session.scalar(text("SELECT id FROM users WHERE login_id = :u"), {"u": login_id})
            if user_pk is None:
                raise LookupError(f"감사 로그를 남길 사용자를 찾을 수 없습니다: {login_id}")
            session.add(AuditLog(**self.row(record, user_pk)))
            await session.commit()


# ── 문서 등급 (core/middleware/label.py 의 DocGrades) ─────

def db_doc_grades(sessions: SessionFactory = _default_sessions):
    """doc_id 목록 → {doc_id: 보안등급}. 숫자가 아니거나 없는(지운) 문서는 결과에 없다 (라벨은 가장 높은 등급으로 본다)."""

    async def grades(ids: list[str]) -> dict[str, int]:
        numeric = sorted({int(i) for i in ids if i.isdigit()})
        if not numeric:
            return {}
        async with sessions() as session:
            rows = await session.execute(
                select(Doc.id, Doc.security_grade).where(Doc.id.in_(numeric), Doc.deleted_at.is_(None)))
            return {str(doc_id): grade for doc_id, grade in rows}

    return grades


# ── 한 번에 만들기 ──────────────────────────────────────

@dataclass(frozen=True)
class PermissionStores:
    checker: CachedPolicyChecker
    audit: DbAuditLogger
    doc_grades: Callable


def build_permission_stores(config: PermissionConfig, sessions: SessionFactory = _default_sessions, *,
                            unreadable: UnreadableDocs | None = None) -> PermissionStores:
    """서버가 뜰 때 한 번 만든다. GuardDeps(checker, audit, doc_grades=…) 에 넣는다.
    unreadable: 받는 사람이 볼 수 없는 문서를 찾는 함수. 없으면 사내 문서를 읽은 실행의 메일은 모두 막는다."""
    return PermissionStores(
        checker=DepartmentPolicyChecker(sessions, config, unreadable),
        audit=DbAuditLogger(audit_clipper(config), sessions),
        doc_grades=db_doc_grades(sessions),
    )

