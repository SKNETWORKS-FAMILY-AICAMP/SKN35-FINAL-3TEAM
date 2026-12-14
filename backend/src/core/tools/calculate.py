"""계산 도구 (calculate): 식 여러 개를 한 번에 정확하게 계산한다 (2026-12-10).

왜: 첨부 엑셀의 합계·차액·증가율을 물으면 모델이 암산했고(증가율 13.82% → 13.84%),
답 검사는 원문에 없는 숫자라 막아 사용자는 표 원문만 받았다. 계산은 이 도구가 하고,
답 검사는 이 도구 결과를 근거로 본다 (harness/plan_runner.py).

- 식은 숫자, + - * /, 괄호만 쓴다. eval 을 쓰지 않고 ast 로 풀어 직접 계산한다 (코드 실행 없음).
- Decimal 로 계산한다 (돈 계산에서 0.1 + 0.2 같은 오차가 없게).
- 결과에는 중간값(괄호 안 계산 결과)도 넣는다. 모델이 답에 "45,300,000,000 - 39,800,000,000 = 5,500,000,000"처럼
  중간 단계를 쓰면 그 숫자도 근거가 있어야 하기 때문이다.
- 식에 쓴 숫자가 첨부 원문에 있는지는 하네스가 실행 전에 확인한다 (harness/steps.py check_calculate).
"""

from __future__ import annotations

import ast
import json
import re
from decimal import ROUND_HALF_UP, Decimal, DivisionByZero, InvalidOperation, localcontext

from core.tools.contracts import ToolResult, ToolSpec
from permission.contracts import ToolCall

MAX_EXPRESSIONS = 20
MAX_LENGTH = 500  # 식 하나의 글자 수
MAX_NUMBERS = 60  # 식 하나에 쓸 수 있는 숫자 개수
MAX_DIGITS = 30
PLACES = 6  # 나눗셈 결과의 소수 자리 (보여 줄 때)

_OPS = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/"}


class CalcError(ValueError):
    pass


def _number(text: str) -> Decimal:
    value = Decimal(text)
    if not value.is_finite() or len(value.as_tuple().digits) > MAX_DIGITS:
        raise CalcError(f"숫자가 너무 큽니다: {text}")
    return value


_LITERAL = re.compile(r"\d+(?:\.\d+)?")


def parse(expression: str) -> tuple[ast.expr, list[Decimal]]:
    """식을 문법 트리와 숫자 목록으로 바꾼다. 쉼표(1,250,000)·%·×÷ 표기는 받아 준다.
    숫자는 float 를 거치지 않게 n0, n1… 이름으로 바꿔 두고 Decimal 로 따로 읽는다 (큰 금액의 자릿수 손실 방지)."""
    text = expression.strip()
    if not text:
        raise CalcError("식이 비어 있습니다")
    if len(text) > MAX_LENGTH:
        raise CalcError(f"식이 너무 깁니다 ({MAX_LENGTH}자 이내)")
    text = text.replace("×", "*").replace("÷", "/").replace("−", "-").replace("–", "-")
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)  # 천 단위 쉼표만 지운다
    text = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"(\1/100)", text)
    if re.search(r"[A-Za-z_]", text):
        raise CalcError("숫자와 + - * / ( ) 만 쓸 수 있습니다")
    values: list[Decimal] = []

    def name(match: re.Match) -> str:
        values.append(_number(match.group()))
        return f"n{len(values) - 1}"

    text = _LITERAL.sub(name, text)
    if len(values) > MAX_NUMBERS:
        raise CalcError(f"숫자가 너무 많습니다 ({MAX_NUMBERS}개 이내)")
    try:
        tree = ast.parse(text, mode="eval").body
    except SyntaxError as error:
        raise CalcError("식을 읽을 수 없습니다. 숫자와 + - * / ( ) 만 쓰세요") from error
    return tree, values


def numbers(expression: str) -> list[Decimal]:
    """식에 쓴 숫자들 (근거 확인용). 식을 못 읽으면 CalcError."""
    return parse(expression)[1]


def _eval(node: ast.expr, values: list[Decimal], steps: list[Decimal]) -> Decimal:
    if isinstance(node, ast.Name) and re.fullmatch(r"n\d+", node.id) and int(node.id[1:]) < len(values):
        return values[int(node.id[1:])]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        value = _eval(node.operand, values, steps)
        return -value if isinstance(node.op, ast.USub) else value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        left, right = _eval(node.left, values, steps), _eval(node.right, values, steps)
        op = _OPS[type(node.op)]
        if op == "/" and right == 0:
            raise CalcError("0으로 나눌 수 없습니다")
        value = left + right if op == "+" else left - right if op == "-" else left * right if op == "*" else left / right
        steps.append(value)
        return value
    raise CalcError("숫자와 + - * / ( ) 만 쓸 수 있습니다")


def show(value: Decimal, places: int = PLACES) -> str:
    """보여 줄 값: 소수는 places 자리에서 반올림하고 끝의 0 을 뗀다. 정수는 그대로."""
    if value == value.to_integral_value():
        return str(value.quantize(Decimal(1)))
    text = str(value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP).normalize())
    return text if "E" not in text else format(value, "f")


def evaluate(expression: str) -> tuple[Decimal, list[Decimal]]:
    """(결과, 중간값들). 중간값은 계산한 순서대로이고 마지막이 결과다."""
    tree, values = parse(expression)
    steps: list[Decimal] = []
    with localcontext() as ctx:
        ctx.prec = 40
        try:
            value = _eval(tree, values, steps)
        except (InvalidOperation, DivisionByZero, OverflowError) as error:
            raise CalcError("계산할 수 없는 식입니다") from error
    return value, steps


_PARAMS = {
    "type": "object",
    "properties": {
        "expressions": {
            "type": "array",
            "maxItems": MAX_EXPRESSIONS,
            "description": "계산할 식 목록. 필요한 계산을 한 번에 모두 넣는다.",
            "items": {
                "type": "object",
                "properties": {
                    "label": {"type": "string", "description": "무엇을 계산하는지 (예: '3분기 이자수익 합계')"},
                    "expression": {"type": "string",
                                   "description": "숫자와 + - * / ( ) 만 쓴 식. 숫자는 자료에 있는 값을 그대로 쓴다. "
                                                  "예: (45300000000 - 39800000000) / 39800000000 * 100"},
                },
                "required": ["label", "expression"],
            },
        },
    },
    "required": ["expressions"],
}


class CalculateTool:
    spec = ToolSpec(
        name="calculate",
        display_name="계산",
        description="합계·차액·증감률·비율 같은 계산을 식으로 정확하게 계산합니다. 숫자와 + - * / ( ) 만 씁니다. "
                    "여러 식을 한 번에 넣을 수 있습니다.",
        parameters=_PARAMS,
        effect="read",
        domain="계산",
    )

    async def run(self, call: ToolCall) -> ToolResult:
        items = call.arguments.get("expressions")
        if isinstance(items, dict):  # 식 하나를 목록 없이 넘긴 경우
            items = [items]
        if not isinstance(items, list) or not items:
            return ToolResult(call.call_id, False, "expressions 에 계산할 식을 하나 이상 넣어 주세요")
        results, errors = [], []
        for item in items[:MAX_EXPRESSIONS]:
            label = str(item.get("label", "")).strip()[:100] if isinstance(item, dict) else ""
            expression = item.get("expression") if isinstance(item, dict) else item
            if not isinstance(expression, str):
                errors.append({"label": label, "error": "식은 글자여야 합니다"})
                continue
            try:
                value, steps = evaluate(expression)
            except CalcError as error:
                errors.append({"label": label, "expression": expression[:MAX_LENGTH], "error": str(error)})
                continue
            entry = {"label": label, "expression": expression.strip(), "result": show(value)}
            if value != value.to_integral_value():
                entry["rounded_2"] = show(value, 2)  # 답에 흔히 쓰는 소수 둘째 자리
            middle = list(dict.fromkeys(show(s) for s in steps[:-1]))
            if middle:
                entry["intermediate"] = middle[:20]
            results.append(entry)
        if not results:
            return ToolResult(call.call_id, False, "계산하지 못했습니다: " + "; ".join(e["error"] for e in errors))
        data = {"results": results, **({"errors": errors} if errors else {})}
        return ToolResult(call.call_id, True, json.dumps(data, ensure_ascii=False), data=data)
