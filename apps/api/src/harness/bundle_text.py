"""데이터 묶음(contracts/data.py)을 사람이 읽는 글로. 업무를 모른다 (항목 이름·단위·기준일만 쓴다).

답 쓰기가 검사에 걸렸을 때 조회 결과를 그대로 보여 주는 데 쓴다 (모델 없이, 숫자는 묶음 값 그대로).
"""

from __future__ import annotations

from typing import Any

from contracts.data import BUNDLE_KIND


def is_bundle(data: Any) -> bool:
    return isinstance(data, dict) and data.get("kind") == BUNDLE_KIND


def _number(value: Any) -> str:
    if isinstance(value, bool) or value is None:
        return "값 없음" if value is None else str(value)
    if isinstance(value, float):
        return f"{value:,.2f}"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


def _signed(value: Any) -> str:
    return f"{value:+,.2f}" if isinstance(value, (int, float)) and not isinstance(value, bool) else "—"


def bundle_markdown(bundle: dict) -> str:
    period = bundle.get("period")
    head = (f"## 조회 결과 · {period['start']} ~ {period['end']}" if isinstance(period, dict)
            else f"## 조회 결과 · 기준일 {bundle.get('as_of', '')}")
    lines = [head, "", "| 항목 | 값 | 단위 | 기준일 | 비교 값 | 증감 | 증감률 |", "|---|---:|---|---|---:|---:|---:|"]
    for item in bundle.get("items", []):
        previous = item.get("previous")
        compare = f"{_number(previous)} ({item.get('previous_as_of', '')})" if previous is not None else "—"
        pct = f"{item['change_pct']:+.2f}%" if isinstance(item.get("change_pct"), (int, float)) else "—"
        lines.append(f"| {item.get('label', item.get('key'))} | {_number(item.get('value'))} | {item.get('unit', '')} | "
                     f"{item.get('as_of', '—')} | {compare} | {_signed(item.get('change'))} | {pct} |")
    notes = [f"- {n}" for n in bundle.get("notes", [])]
    extra = [f"- {item.get('label', item.get('key'))}: {item['note']}" for item in bundle.get("items", []) if item.get("note")]
    tail = [*extra, *notes, f"\n출처: {bundle.get('source', '')}"]
    return "\n".join([*lines, "", *tail]).strip()
