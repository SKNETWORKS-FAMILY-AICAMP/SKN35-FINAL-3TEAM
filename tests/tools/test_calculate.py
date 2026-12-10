"""계산 도구 (tools/calculate.py): 식 계산, 안전한 식만, 중간값·반올림 값."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from contracts.permission import Principal, ToolCall
from tools.calculate import CalcError, CalculateTool, evaluate, numbers, show


def run(expressions):
    call = ToolCall("c1", "calculate", {"expressions": expressions}, Principal("E1001"), "s")
    return CalculateTool().run(call)


def test_evaluates_with_decimal_precision_and_bank_formats():
    assert show(evaluate("1,250,000,000 + 1310000000 + 1285000000")[0]) == "3845000000"
    assert show(evaluate("0.1 + 0.2")[0]) == "0.3"
    assert show(evaluate("1250000000 * 3.5%")[0]) == "43750000"
    assert show(evaluate("12345678901234567890.123 + 1")[0]) == "12345678901234567891.123"  # float 를 거치지 않음
    value, steps = evaluate("(45300000000 - 39800000000) / 39800000000 * 100")
    assert show(value) == "13.819095" and show(steps[0]) == "5500000000"


@pytest.mark.parametrize("expression", ["__import__('os')", "2 ** 8", "1e5", "abs(-1)", "1 // 2", "", "1 +"])
def test_rejects_anything_but_numbers_and_four_operators(expression):
    with pytest.raises(CalcError):
        evaluate(expression)


def test_division_by_zero_is_an_error_not_a_crash():
    with pytest.raises(CalcError, match="0으로"):
        evaluate("1 / (2 - 2)")


def test_numbers_lists_every_literal():
    assert numbers("(1,250 - 640) / 640 * 100") == [Decimal(1250), Decimal(640), Decimal(640), Decimal(100)]


async def test_tool_returns_results_rounded_value_and_intermediates():
    result = await run([{"label": "증가율", "expression": "(45300000000 - 39800000000) / 39800000000 * 100"},
                        {"label": "합계", "expression": "1 + 2 + 3"}])
    data = json.loads(result.content)
    assert result.ok and data["results"][0]["result"] == "13.819095" and data["results"][0]["rounded_2"] == "13.82"
    assert "5500000000" in data["results"][0]["intermediate"]
    assert data["results"][1] == {"label": "합계", "expression": "1 + 2 + 3", "result": "6", "intermediate": ["3"]}


async def test_tool_reports_bad_expressions_and_fails_when_none_work():
    partial = await run([{"label": "a", "expression": "1+1"}, {"label": "b", "expression": "x+1"}])
    assert partial.ok and json.loads(partial.content)["errors"][0]["label"] == "b"
    failed = await run([{"label": "b", "expression": "1/0"}])
    assert not failed.ok and "0으로" in failed.content
    assert not (await run([])).ok
