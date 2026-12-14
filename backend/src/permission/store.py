"""권한·감사의 DB 저장소: 정책 규칙 읽기 · 감사 로그 쓰기 · 문서 등급 조회.

- Principal.user_id 는 로그인 ID(users.login_id)다 (툴 서비스들과 같은 약속). DB 의 users.id 는 여기서 찾아 넣는다.
- ToolCall.agent_id · session_id · run_id 는 문자열로 오므로, DB 칸 형식(정수·UUID)에 맞지 않으면 비워 둔다.
- 세션은 session_factory() 가 여는 비동기 컨텍스트 매니저로 받는다 (기본: db.engine.session_scope).
"""

from __future__ import annotations

import os
import re
import uuid
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import AuditLog, Doc, PolicyRule as PolicyRuleRow
from permission.checker import CachedPolicyChecker
from permission.contracts import AuditRecord, Condition, Decision, PolicyRule

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "permission.yaml"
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
    path = Path(path or os.environ.get("PERMISSION_CONFIG") or DEFAULT_CONFIG_PATH)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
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
                select(PolicyRuleRow).where(PolicyRuleRow.enabled)
                .order_by(PolicyRuleRow.priority, PolicyRuleRow.policy_rule_id))
            return [rule_from_row(r) for r in rows]

    return load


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


def _as_int(value: str | None) -> int | None:
    return int(value) if value is not None and value.isdigit() else None


def _as_uuid(value: str | None) -> uuid.UUID | None:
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
            "event_type": "tool_call",
            "call_id": call.call_id,
            "session_id": _as_uuid(call.session_id),
            "run_id": _as_uuid(call.run_id),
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


def build_permission_stores(config: PermissionConfig, sessions: SessionFactory = _default_sessions) -> PermissionStores:
    """서버가 뜰 때 한 번 만든다. GuardDeps(checker, audit, doc_grades=…) 에 넣는다."""
    return PermissionStores(
        checker=CachedPolicyChecker(db_rule_source(sessions), config.default_decision, config.policy_cache_seconds),
        audit=DbAuditLogger(Clipper(config.audit_max_chars, config.mask_patterns, config.mask_text), sessions),
        doc_grades=db_doc_grades(sessions),
    )

