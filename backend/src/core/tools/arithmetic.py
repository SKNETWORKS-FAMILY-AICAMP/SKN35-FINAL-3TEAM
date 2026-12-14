"""데모용 사칙연산 툴 (add, subtract, multiply). 프론트엔드 데모와 같은 ID 를 쓴다."""

from __future__ import annotations

import operator
from collections.abc import Callable
from numbers import Real

from core.tools.contracts import ToolResult, ToolSpec
from permission.contracts import ToolCall

_PARAMS = {
    "type": "object",
    "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
    "required": ["a", "b"],
}


class ArithmeticTool:
    def __init__(
        self, name: str, display_name: str, description: str, op: Callable[[float, float], float]
    ) -> None:
        self.spec = ToolSpec(
            name=name, description=description, parameters=_PARAMS, display_name=display_name,
            effect="read", domain="계산",
        )
        self._op = op

    async def run(self, call: ToolCall) -> ToolResult:
        a, b = call.arguments.get("a"), call.arguments.get("b")
        if not all(isinstance(x, Real) and not isinstance(x, bool) for x in (a, b)):
            return ToolResult(call.call_id, False, "a, b 는 숫자여야 합니다")
        value = self._op(a, b)
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        return ToolResult(call.call_id, True, str(value), data=value)


def arithmetic_tools() -> list[ArithmeticTool]:
    return [
        ArithmeticTool("add", "합계 계산", "두 금액을 더해 합계를 구합니다.", operator.add),
        ArithmeticTool("subtract", "차액 계산", "a 에서 b 를 빼 차액을 구합니다.", operator.sub),
        ArithmeticTool("multiply", "곱셈 계산", "두 수를 곱합니다. 금액에 율(%)을 적용할 때 씁니다.", operator.mul),
    ]
