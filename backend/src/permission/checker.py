"""ABAC 권한 체커: 규칙을 순서대로 보고 처음 맞는 규칙의 결정을 돌려준다. 옛 레포 permission/checker.py 에서 옮겨 왔다.

매칭·조건 평가 규칙은 permission/contracts.py 의 '공통 정책 규칙 (ABAC)' 주석을 따른다.
규칙은 정책 저장소(permission/store.py 의 DB 표 policy_rule)에서 읽고, 정해진 시간 동안 캐시한다.
"""

from __future__ import annotations

import asyncio
import operator
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from typing import Any

from permission.contracts import MODEL_RULE_PREFIX, Condition, Decision, PermissionResult, PolicyRule, ToolCall

_MISSING = object()
_ROOTS = ("principal", "args")
# ToolCall.context 에서 읽는 경로 (contracts.ToolCall.context 참고)
CONTEXT_ROOTS = ("tool", "agent", "envelope", "recipient", "env", "model", "destination", "content")


def _compare(op: Callable[[Any, Any], bool]) -> Callable[[Any, Any], bool]:
    def run(left: Any, right: Any) -> bool:
        try:
            return bool(op(left, right))
        except TypeError:  # "3" > 2 같은 비교 불가는 거짓
            return False

    return run


def _is_in(left: Any, right: Any) -> bool:
    return isinstance(right, (list, tuple, set, frozenset)) and left in right


def _contains(left: Any, right: Any) -> bool:
    if isinstance(left, str):
        return isinstance(right, str) and right in left
    if isinstance(left, (list, tuple, set, frozenset)):
        return right in left
    return False


OPS: dict[str, Callable[[Any, Any], bool]] = {
    "eq": operator.eq,
    "ne": operator.ne,
    "gt": _compare(operator.gt),
    "gte": _compare(operator.ge),
    "lt": _compare(operator.lt),
    "lte": _compare(operator.le),
    "in": _is_in,
    "not_in": lambda left, right: isinstance(right, (list, tuple, set, frozenset)) and left not in right,
    "contains": _contains,
}


def _validate_path(path: str, rule_id: str) -> None:
    root, _, rest = path.partition(".")
    if root not in _ROOTS + CONTEXT_ROOTS or not rest:
        raise ValueError(f"규칙 '{rule_id}': 경로 '{path}' 는 principal·args·{'·'.join(CONTEXT_ROOTS)}.<키> 형식이어야 합니다")


def validate_rules(rules: Iterable[PolicyRule]) -> None:
    """잘못된 규칙은 불러올 때 바로 실패시킨다 (판정 중에 조용히 무시하지 않음)."""
    seen: set[str] = set()
    for rule in rules:
        if rule.id in seen:
            raise ValueError(f"규칙 id '{rule.id}' 가 중복됩니다")
        seen.add(rule.id)
        if rule.decision is not Decision.ALLOW and not rule.reason:
            raise ValueError(f"규칙 '{rule.id}': deny·ask 규칙은 reason 이 필요합니다")
        for cond in rule.conditions:
            if cond.op not in OPS:
                raise ValueError(f"규칙 '{rule.id}': 알 수 없는 연산자 '{cond.op}'")
            _validate_path(cond.attr, rule.id)
            if cond.value_from is not None:
                _validate_path(cond.value_from, rule.id)


def resolve(path: str, call: ToolCall) -> Any:
    """'principal.dept_id' / 'args.target.id' / 'envelope.label' 경로의 값. 없으면 _MISSING."""
    root, _, rest = path.partition(".")
    keys = rest.split(".")
    principal = call.principal
    if root == "principal":
        head = keys[0]
        if head == "user_id":
            cur: Any = principal.user_id
        elif head == "roles":
            cur = principal.roles
        else:
            cur = principal.attributes.get(head, _MISSING)
        keys = keys[1:]
    elif root == "args":
        cur = call.arguments or {}
    else:
        cur = (call.context or {}).get(root, _MISSING)
    for key in keys:
        if not isinstance(cur, Mapping) or key not in cur:
            return _MISSING
        cur = cur[key]
    return _MISSING if cur is None else cur


def condition_holds(cond: Condition, call: ToolCall) -> bool:
    left = resolve(cond.attr, call)
    if left is _MISSING:
        return False
    if cond.value_from is not None:
        right = resolve(cond.value_from, call)
        if right is _MISSING:
            return False
    else:
        right = cond.value
    return OPS[cond.op](left, right)


def rule_matches(rule: PolicyRule, call: ToolCall) -> bool:
    if rule.tool == "*":
        if call.tool_name.startswith(MODEL_RULE_PREFIX):  # 모델 판정은 'model:<id>' 규칙만 본다
            return False
    elif rule.tool != call.tool_name:
        return False
    if rule.roles and not set(rule.roles) & set(call.principal.roles):
        return False
    return all(condition_holds(c, call) for c in rule.conditions)


def decide(rules: Iterable[PolicyRule], default: Decision, call: ToolCall) -> PermissionResult:
    for rule in rules:
        if rule_matches(rule, call):
            return PermissionResult(rule.decision, reason=rule.reason, rule_id=rule.id)
    reason = "" if default is Decision.ALLOW else f"'{call.tool_name}' 에 맞는 정책 규칙이 없어 기본값({default.value})을 적용했습니다"
    return PermissionResult(default, reason=reason, rule_id=None)


class AbacChecker:
    """고정된 규칙 목록으로 판정한다 (테스트·정책 미리보기용)."""

    def __init__(self, rules: list[PolicyRule], default: Decision) -> None:
        validate_rules(rules)
        self.rules = tuple(rules)
        self.default = Decision(default)

    async def check(self, call: ToolCall) -> PermissionResult:
        return decide(self.rules, self.default, call)


RuleSource = Callable[[], Awaitable[list[PolicyRule]]]


class CachedPolicyChecker:
    """저장소에서 규칙을 읽어 cache_seconds 동안 쓴다. 규칙을 바꾸면 그 시간 안에 반영된다.

    규칙을 읽지 못하면 판정하지 않고 예외를 낸다 (권한 검사를 건너뛰고 실행하지 않게)."""

    def __init__(self, source: RuleSource, default: Decision, cache_seconds: float,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.source = source
        self.default = Decision(default)
        self.cache_seconds = cache_seconds
        self.clock = clock
        self._rules: tuple[PolicyRule, ...] | None = None
        self._loaded_at = 0.0
        self._lock = asyncio.Lock()

    async def rules(self) -> tuple[PolicyRule, ...]:
        if self._rules is not None and self.clock() - self._loaded_at < self.cache_seconds:
            return self._rules
        async with self._lock:
            if self._rules is None or self.clock() - self._loaded_at >= self.cache_seconds:
                rules = await self.source()
                validate_rules(rules)
                self._rules, self._loaded_at = tuple(rules), self.clock()
        return self._rules

    def invalidate(self) -> None:
        """관리자가 규칙을 바꾼 직후 부른다."""
        self._rules = None

    async def check(self, call: ToolCall) -> PermissionResult:
        return decide(await self.rules(), self.default, call)
