"""ABAC 체커 · 규칙 캐시 · 감사 로그 가리기 (DB 없이)."""

from __future__ import annotations

import pytest

from permission.checker import AbacChecker, CachedPolicyChecker
from permission.contracts import Condition, Decision, Principal, PolicyRule, ToolCall
from permission.store import Clipper, load_permission_config

ALICE = Principal(user_id="alice", roles=("member",), attributes={"dept_id": 1, "security_grade": 2})


def call(tool="send_mail", args=None, context=None, principal=ALICE) -> ToolCall:
    return ToolCall(call_id="c", tool_name=tool, arguments=args or {}, principal=principal, session_id="s",
                    context=context or {})


def rule(id, decision=Decision.ALLOW, tool="*", roles=(), reason="", **cond):
    conditions = tuple(Condition(**c) for c in cond.get("conditions", ()))
    return PolicyRule(id=id, tool=tool, decision=decision, roles=roles, reason=reason, conditions=conditions)


async def check(rules, c, default=Decision.ASK):
    return await AbacChecker(rules, default).check(c)


async def test_first_matching_rule_wins():
    rules = [rule("deny-mail", Decision.DENY, tool="send_mail", reason="메일 금지"), rule("allow-all")]
    result = await check(rules, call())
    assert (result.decision, result.rule_id) == (Decision.DENY, "deny-mail")
    assert (await check(rules, call(tool="search_doc"))).rule_id == "allow-all"


async def test_roles_must_overlap():
    rules = [rule("admins", roles=("admin",))]
    result = await check(rules, call())
    assert (result.decision, result.rule_id) == (Decision.ASK, None) and "기본값" in result.reason


@pytest.mark.parametrize(("cond", "matched"), [
    ({"attr": "principal.security_grade", "op": "gte", "value": 2}, True),
    ({"attr": "args.to.dept", "op": "eq", "value_from": "principal.dept_id"}, True),
    ({"attr": "envelope.label", "op": "gt", "value_from": "principal.security_grade"}, True),
    ({"attr": "tool.effect", "op": "in", "value": ["send"]}, True),
    ({"attr": "principal.missing", "op": "eq", "value": 1}, False),  # 값이 없으면 거짓
    ({"attr": "args.to.dept", "op": "gt", "value": "1"}, False),     # 비교할 수 없으면 거짓
])
async def test_condition_paths(cond, matched):
    c = call(args={"to": {"dept": 1}}, context={"tool": {"effect": "send"}, "envelope": {"label": 3}})
    result = await check([rule("r", Decision.DENY, reason="x", conditions=[cond])], c)
    assert (result.rule_id == "r") is matched


@pytest.mark.parametrize("bad", [
    [rule("a"), rule("a")],                                              # id 중복
    [rule("d", Decision.DENY)],                                          # deny 인데 이유 없음
    [rule("p", conditions=[{"attr": "secret.x", "op": "eq", "value": 1}])],  # 모르는 경로
    [rule("o", conditions=[{"attr": "args.x", "op": "like", "value": 1}])],  # 모르는 연산자
])
def test_invalid_rules_fail_fast(bad):
    with pytest.raises(ValueError):
        AbacChecker(bad, Decision.ASK)


async def test_cached_checker_reloads_after_ttl_and_invalidate():
    loads = []
    now = [0.0]

    async def source():
        loads.append(now[0])
        return [rule("allow-all")]

    checker = CachedPolicyChecker(source, Decision.DENY, cache_seconds=30, clock=lambda: now[0])
    await checker.check(call())
    now[0] = 10
    await checker.check(call())
    assert loads == [0.0]
    now[0] = 31
    await checker.check(call())
    checker.invalidate()
    await checker.check(call())
    assert loads == [0.0, 31, 31]


async def test_cached_checker_raises_when_rules_cannot_load():
    async def broken():
        raise ConnectionError("db down")

    with pytest.raises(ConnectionError):
        await CachedPolicyChecker(broken, Decision.ALLOW, 30).check(call())


def test_clipper_masks_and_shortens():
    config = load_permission_config()
    clip = Clipper(20, config.mask_patterns, config.mask_text)
    out = clip({"body": "주민번호 900101-1234567 입니다", "list": ["010-1234-5678"], "n": 3})
    assert "900101" not in out["body"] and config.mask_text in out["body"]
    assert out["list"] == [config.mask_text] and out["n"] == 3
    assert clip("가" * 30).endswith("(+10자)")


async def test_model_checks_ignore_wildcard_tool_rules():
    """외부 모델 사용은 'model:<id>' 규칙만 본다. 툴용 '*' 허용 규칙이 모델 허용으로 새지 않는다."""
    rules = [rule("allow-all"), rule("ext-for-heads", tool="model:openai", roles=("dept_head",))]
    assert (await check(rules, call(tool="model:openai"), Decision.DENY)).decision is Decision.DENY
    head = Principal(user_id="bob", roles=("dept_head",))
    assert (await check(rules, call(tool="model:openai", principal=head), Decision.DENY)).rule_id == "ext-for-heads"
    assert (await check(rules, call(tool="search_doc"), Decision.DENY)).rule_id == "allow-all"
