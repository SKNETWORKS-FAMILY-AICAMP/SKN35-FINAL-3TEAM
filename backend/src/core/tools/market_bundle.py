"""시장 MCP 결과(market_snapshot·market_history) → 데이터 묶음(contracts/data.py).

시장 MCP 서버(팀원 코드)는 바꾸지 않고 플랫폼이 감싼다. 숫자는 MCP 가 준 값 그대로 옮기고,
기간 조회의 처음·마지막·최고·최저·증감은 여기서 코드로 계산한다 (모델이 계산하지 않게).
codes 로 질문한 항목만 남긴다 (예: ["USD"]). 비우면 전부.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from core.tools.data import BUNDLE_KIND, DataBundle

# 시장 MCP 계열 코드 → 묶음 key (기준금리는 영문 key 로)
KEYS = {"USD": "USD", "JPY": "JPY", "EUR": "EUR", "CNY": "CNY", "기준금리": "BASE_RATE"}
CODES = tuple(KEYS.values())
SOURCE = "한국은행 경제통계시스템(ECOS) · 사내 시장 DB"
MAX_DAILY_ROWS = 31  # 기간 조회에서 날짜별 값을 다 넣는 최대 행 수 (넘으면 일정 간격으로 줄인다)


def _unit(unit: str) -> str:
    return {"원/1달러": "원", "원/100엔": "원(100엔당)", "원/1유로": "원", "원/1위안": "원", "연 %": "%"}.get(unit, unit)


def _round(value: Decimal) -> float:
    return float(value.quantize(Decimal(".01"), rounding=ROUND_HALF_UP))


def _wanted(code: str, codes: list[str] | None) -> bool:
    return not codes or KEYS.get(code, code) in codes


def snapshot_bundle(snapshot: dict, codes: list[str] | None = None) -> DataBundle:
    items, notes = [], []
    for row in [*snapshot.get("fx", []), *snapshot.get("rates", [])]:
        if not _wanted(row["code"], codes):
            continue
        item = {"key": KEYS.get(row["code"], row["code"]), "label": row.get("name", row["code"]), "unit": _unit(row.get("unit", ""))}
        if row.get("missing"):
            item["value"] = None
            item["note"] = "값 없음"
            item["status"] = "값 없음"
        else:
            item.update(value=row["value"], as_of=row["actual_date"])
            item["status"] = "요청일 자료 확인" if row["actual_date"] == snapshot["base_date"] else "요청일과 관측일 다름"
            if row.get("prev_value") is not None:
                item["previous"] = row["prev_value"]
            if row.get("prev_date"):
                item["previous_as_of"] = row["prev_date"]
            for name in ("change", "change_pct"):
                if row.get(name) is not None:
                    item[name] = row[name]
            if row.get("observed_since"):
                item["since"] = row["observed_since"]
                item["note"] = (f"수집 범위 처음({row['observed_since']})부터 같은 값" if row.get("since_is_range_start")
                                else f"{row['observed_since']}부터 같은 값")
                if row.get("prev_value") is not None and not row.get("prev_date") and not row.get("since_is_range_start"):
                    # 직전 값의 날짜가 없으면 모델이 '전일 값'으로 읽는다 (2026-12-10 '전일 3.0%에서 변동'). 언제 값인지 적는다
                    item["note"] += f" (그 전 값 {row['prev_value']}{item['unit']}, {row['observed_since']} 이전)"
        items.append(item)
    wanted_keys = {i["key"] for i in items}
    for warning in snapshot.get("warnings", []):
        code = warning.split(":", 1)[0].strip()
        if not codes or KEYS.get(code, code) in wanted_keys or code not in KEYS:
            notes.append(warning)
    notes.append("시장 기준 통계이며 개별 은행이 고시하는 고객 환율·금리와 다릅니다.")
    return {"kind": BUNDLE_KIND, "domain": "market", "source": SOURCE, "as_of": snapshot["base_date"],
            "items": items, "tables": {}, "notes": notes}


def _sample(rows: list[dict]) -> list[dict]:
    if len(rows) <= MAX_DAILY_ROWS:
        return rows
    step = -(-len(rows) // MAX_DAILY_ROWS)
    picked = rows[::step]
    return picked if picked[-1] is rows[-1] else [*picked, rows[-1]]


def history_bundle(history: dict, codes: list[str] | None = None) -> DataBundle:
    items, tables, notes = [], {}, []
    for series in history.get("series", []):
        if not _wanted(series["code"], codes):
            continue
        key = KEYS.get(series["code"], series["code"])
        rows = series.get("rows", [])
        item = {"key": key, "label": series.get("name", key), "unit": _unit(series.get("unit", ""))}
        if not rows:
            items.append({**item, "value": None, "note": "기간 안에 값 없음"})
            continue
        values = [Decimal(str(r["value"])) for r in rows]
        first, last = values[0], values[-1]
        high, low = max(values), min(values)
        item.update(value=rows[-1]["value"], as_of=rows[-1]["date"], previous=rows[0]["value"],
                    previous_as_of=rows[0]["date"], change=_round(last - first))
        if first:
            item["change_pct"] = _round((last - first) / first * 100)
        high_day = rows[values.index(high)]["date"]
        low_day = rows[values.index(low)]["date"]
        item["note"] = f"기간 최고 {_round(high)} ({high_day}), 최저 {_round(low)} ({low_day}), 관측 {len(rows)}일"
        items.append(item)
        daily = _sample(rows)
        tables[key] = daily
        if len(daily) < len(rows):
            notes.append(f"{key}: 관측 {len(rows)}일 중 {len(daily)}일만 표에 넣었습니다 (처음·마지막 포함).")
    notes += list(history.get("notes", []))
    notes.append("시장 기준 통계이며 개별 은행이 고시하는 고객 환율·금리와 다릅니다.")
    return {"kind": BUNDLE_KIND, "domain": "market", "source": SOURCE, "as_of": history["end"],
            "period": {"start": history["start"], "end": history["end"]}, "items": items, "tables": tables, "notes": notes}
