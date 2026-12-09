"""permission 구현 테스트 (정책 로더·감사 로그·승인). 계약 테스트는 test_permission_contract.py."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from contracts.permission import AuditRecord, Decision, PermissionResult, Principal, ToolCall
from permission import create_checker
from permission.approval import FutureApprovalHandler
from permission.audit import JsonlAuditLogger
from permission.policy import PolicyError, load_policy, parse_policy

ROOT = Path(__file__).parent.parent


def call(tool="query_db", args=None, user="u1", roles=("member",), attrs=None, call_id="c1"):
    return ToolCall(call_id, tool, args or {}, Principal(user, roles, attrs or {}), "s1")


# ── 정책 로더 ───────────────────────────────────────────────

def test_repo_policy_file_loads_and_works():
    rules, default = load_policy(ROOT / "config/permissions.yaml")
    assert default is Decision.ASK and rules


async def test_policy_yaml_drives_checker():
    """저장소 정책의 결재선 규칙: 역할 효과·검증 여부·라벨·업무시간을 ToolCall.context 로 판정한다."""
    rules, default = load_policy(ROOT / "config/permissions.yaml")
    checker = create_checker(rules=rules, default=default)

    def ctx(**context):
        return ToolCall("c1", "send_maturity_notice", {}, Principal("u1", ("member",), {"security_grade": 3}), "s1",
                        context=context)

    lookup = {"role": "lookup", "effects": ["read"]}
    executor = {"role": "executor", "effects": ["read", "write", "send"]}
    customer = {"external": True, "clearance": 1}
    cases = [
        (ctx(tool={"effect": "send"}, agent=lookup), Decision.DENY, "role-effect"),
        (ctx(tool={"effect": "send"}, agent=executor, envelope={"label": 1, "checked": False}), Decision.DENY,
         "unchecked-send"),
        (ctx(tool={"effect": "send"}, envelope={"label": 3}, recipient=customer), Decision.DENY, "label-external"),
        (ctx(tool={"effect": "send"}, envelope={"label": 1}, recipient=customer, env={"business_hours": False}),
         Decision.DENY, "after-hours-external"),
        (ctx(tool={"effect": "send"}, agent=executor, envelope={"label": 1, "checked": True}, recipient=customer,
             env={"business_hours": True}), Decision.ASK, "maturity-notice-confirm"),
    ]
    for c, decision, rule_id in cases:
        result = await checker.check(c)
        assert (result.decision, result.rule_id) == (decision, rule_id), rule_id
    mail = ToolCall("c2", "send_mail", {}, Principal("u1", ("member",), {}), "s1",
                    context={"tool": {"effect": "send"}, "envelope": {"label": 3},
                             "recipient": {"external": False, "clearance": 2}})
    assert (await checker.check(mail)).rule_id == "label-internal"
    admin = ToolCall("c3", "send_maturity_notice", {}, Principal("a", ("admin",), {}), "s1",
                     context={"tool": {"effect": "send"}, "agent": lookup})
    assert (await checker.check(admin)).rule_id == "role-effect"  # 관리자도 결재선 규칙을 따른다


@pytest.mark.parametrize(
    "data, msg",
    [
        ({"rules": [{"id": "a", "tool": "x", "decision": "deny"}]}, "reason"),
        ({"rules": [{"id": "a", "tool": "x"}]}, "decision"),
        ({"rules": [{"id": "a", "tool": "x", "decision": "allow", "typo": 1}]}, "알 수 없는 키"),
        ({"rules": [{"id": "a", "tool": "x", "decision": "allow"}, {"id": "a", "tool": "y", "decision": "allow"}]}, "중복"),
        ({"rules": [{"id": "a", "tool": "x", "decision": "allow",
                     "conditions": [{"attr": "user.level", "op": "eq", "value": 1}]}]}, "경로"),
        ({"rules": [{"id": "a", "tool": "x", "decision": "allow",
                     "conditions": [{"attr": "principal.level", "op": "like", "value": 1}]}]}, "연산자"),
    ],
)
def test_bad_policy_fails_fast(data, msg):
    with pytest.raises(PolicyError, match=msg):
        parse_policy(data)


def test_bad_decision_value_fails():
    with pytest.raises(ValueError):
        parse_policy({"default": "maybe", "rules": []})


def test_default_reason_is_filled():
    checker = create_checker(rules=[], default=Decision.DENY)
    result = asyncio.run(checker.check(call(tool="anything")))
    assert result.reason


# ── 감사 로그 ───────────────────────────────────────────────

async def test_jsonl_audit_writes_one_line_per_record(tmp_path):
    path = tmp_path / "logs/audit.jsonl"
    logger = JsonlAuditLogger(path)
    c = call(args={"dept_id": 3}, attrs={"dept_id": 3, "security_grade": 2})
    await asyncio.gather(*[
        logger.log(AuditRecord(c, PermissionResult(Decision.ALLOW, rule_id="r"), executed=True))
        for _ in range(20)
    ])
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 20
    row = json.loads(lines[0])
    assert row["decision"] == "allow" and row["executed"] is True and row["rule_id"] == "r"
    assert row["principal_snapshot"] == {"user_id": "u1", "roles": ["member"], "dept_id": 3, "security_grade": 2}
    assert row["ts"].endswith("+00:00")  # UTC


# ── 승인 ───────────────────────────────────────────────────

async def test_approval_resolved_by_user():
    handler = FutureApprovalHandler(timeout_seconds=5)
    c = call(tool="send_email")
    task = asyncio.create_task(handler.request_approval(c, PermissionResult(Decision.ASK, "메일")))
    await asyncio.sleep(0)
    assert [p.call.call_id for p in handler.pending("s1")] == ["c1"]
    assert handler.resolve("c1", True, user_id="someone-else") is False  # 다른 사람은 승인 불가
    assert handler.resolve("c1", True, user_id="u1") is True
    assert await task == "approved"
    assert handler.pending() == []


async def test_approval_times_out_as_timeout_not_rejected():
    handler = FutureApprovalHandler(timeout_seconds=0.01)
    assert await handler.request_approval(call(), PermissionResult(Decision.ASK, "x")) == "timeout"
    assert handler.pending() == []
    assert handler.resolve("c1", True) is False


async def test_approval_on_request_callback_sees_pending():
    seen = []

    async def notify(p):
        seen.append(p.call.call_id)
        handler.resolve(p.call.call_id, False)

    handler = FutureApprovalHandler(timeout_seconds=5, on_request=notify)
    assert await handler.request_approval(call(call_id="c9"), PermissionResult(Decision.ASK, "x")) == "rejected"
    assert seen == ["c9"]


def test_audit_clips_long_arguments():
    from permission.audit import to_dict

    args = {"body": "가" * 600, "to": ["a@b.c"], "nested": {"x": "y" * 501}}
    rec = AuditRecord(
        call(tool="send_email", args=args),
        PermissionResult(Decision.ALLOW), executed=True, tool_ok=True,
    )
    row = to_dict(rec)
    assert row["arguments"]["body"] == "가" * 500 + "…(+100 chars)"
    assert row["arguments"]["nested"]["x"].endswith("…(+1 chars)") and row["arguments"]["to"] == ["a@b.c"]
    assert row["tool_ok"] is True
    assert len(rec.call.arguments["body"]) == 600  # 원본은 그대로


# ── 판정 속성 (permission/context.py) · 실행 라벨 (harness/label.py) ─────────

async def test_context_marks_unknown_mail_recipient_external_and_staff_by_lowest_grade():
    from datetime import datetime

    from contracts.harness import ToolSpec
    from permission.context import build_context, business_hours

    staff = {"lee@bank.kr": 3, "kang@bank.kr": 2}

    async def clearance(address, _principal):
        return staff.get(address)

    spec = ToolSpec("send_mail", "메일", effect="send")
    internal = await build_context(call("send_mail", {"to": ["lee@bank.kr"], "cc": "kang@bank.kr"}), spec,
                                   label=3, sources=["D1"], clearance=clearance)
    assert internal["recipient"] == {"external": False, "clearance": 2}
    assert internal["envelope"] == {"label": 3, "sources": ["D1"], "checked": False}
    outside = await build_context(call("send_mail", {"to": "x@gmail.com"}), spec, clearance=clearance)
    assert outside["recipient"]["external"] is True
    # 호출자(워크플로)가 넣은 값과 합친다
    given = ToolCall("c", "send_mail", {}, Principal("u", (), {}), "s", context={"envelope": {"checked": True}})
    assert (await build_context(given, spec, label=2))["envelope"]["checked"] is True
    # 업무시간: 설정이 없으면 막지 않는다
    assert business_hours(datetime(2026, 12, 12, 23), "") is True
    assert business_hours(datetime(2026, 12, 9, 23), "09-18") is False
    assert business_hours(datetime(2026, 12, 9, 10), "09-18") is True
    assert business_hours(datetime(2026, 12, 12, 10), "09-18") is False  # 토요일


async def test_run_label_takes_highest_grade_of_documents_read():
    import json

    from harness.label import RunLabel, doc_ids

    assert doc_ids({"matches": [{"doc_id": "A"}, {"meta": {"doc_id": 7}}], "doc_id": True}) == {"A", "7"}
    label = RunLabel(lambda ids: _grades({"A": 2, "B": 4}, ids))
    await label.observe(json.dumps({"matches": [{"doc_id": "A"}]}))
    await label.observe("not json")
    await label.observe(json.dumps([{"doc_id": "B"}]))
    assert (label.level, label.sources) == (4, {"A", "B"})


async def _grades(table, ids):
    return {i: table[i] for i in ids if i in table}


async def test_caller_cannot_override_server_context():
    """워크플로가 넣는 값은 agent·envelope.checked 뿐이다. 라벨·받는 사람·업무시간은 서버 값이 이긴다."""
    from contracts.harness import ToolSpec
    from permission.context import build_context

    forged = ToolCall("c", "send_mail", {"to": "x@gmail.com"}, Principal("u", (), {}), "s",
                      context={"envelope": {"label": 1, "checked": True}, "recipient": {"external": False, "clearance": 5},
                               "env": {"business_hours": True}, "agent": {"role": "executor"}})
    context = await build_context(forged, ToolSpec("send_mail", "메일", effect="send"), label=3)
    assert context["envelope"]["label"] == 3 and context["envelope"]["checked"] is True
    assert context["recipient"]["external"] is True and context["agent"] == {"role": "executor"}
    empty = await build_context(ToolCall("c", "send_mail", {}, Principal("u", (), {}), "s"),
                                ToolSpec("send_mail", "메일", effect="send"))
    assert empty["recipient"]["external"] is True  # 받는 사람을 모르면 외부


async def test_run_label_fails_closed_and_restores_from_history():
    import json

    from contracts.harness import Message
    from harness.label import UNKNOWN, RunLabel

    async def broken(ids):
        raise RuntimeError("db down")

    label = RunLabel(broken)
    await label.observe(json.dumps({"doc_id": "A"}))
    assert label.level == UNKNOWN
    history = [Message("user", "규정"), Message("tool", json.dumps({"matches": [{"doc_id": "B"}]}), tool_call_id="t1")]
    restored = await RunLabel.restore(lambda ids: _grades({"B": 3}, ids), history)
    assert (restored.level, restored.sources) == (3, {"B"})
