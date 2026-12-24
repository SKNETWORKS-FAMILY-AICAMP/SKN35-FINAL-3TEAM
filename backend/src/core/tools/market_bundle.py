"""시장 MCP 결과(market_snapshot·market_history) → 데이터 묶음(contracts/data.py).

시장 MCP 서버(팀원 코드)는 바꾸지 않고 플랫폼이 감싼다. 숫자는 MCP 가 준 값 그대로 옮기고,
기간 조회의 처음·마지막·최고·최저·평균·증감과 기준값을 넘은 날은 여기서 코드로 계산한다 (모델이 계산하지 않게).
codes 로 질문한 항목만 남긴다 (예: ["USD"]). 비우면 전부.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from core.tools.data import BUNDLE_KIND, DataBundle

# 시장 MCP 계열 코드 → 묶음 key (기준금리는 영문 key 로)
KEYS = {"USD": "USD", "JPY": "JPY", "EUR": "EUR", "CNY": "CNY", "기준금리": "BASE_RATE"}
CODES = tuple(KEYS.values())
SOURCE = "한국은행 경제통계시스템(ECOS) · 사내 시장 DB"
GAP_DAYS = 14  # 관측이 이보다 오래 비면 수집하지 않은 기간으로 본다 (고시가 없는 가장 긴 연휴는 열흘쯤)
MAX_DAILY_ROWS = 31  # 기간 조회에서 날짜별 값을 다 넣는 최대 행 수 (넘으면 값이 바뀐 날만, 그래도 넘으면 일정 간격으로 줄인다)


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


def _runs(rows: list[dict]) -> list[list[dict]]:
    """수집이 끊긴 곳에서 나눈 묶음들. 주말·연휴로 며칠 비는 것은 끊긴 것이 아니다."""
    runs: list[list[dict]] = []
    for row in rows:
        if runs and (date.fromisoformat(row["date"]) - date.fromisoformat(runs[-1][-1]["date"])).days <= GAP_DAYS:
            runs[-1].append(row)
        else:
            runs.append([row])
    return runs


def _changes(run: list[dict]) -> list[dict]:
    """처음 값과, 앞 관측과 값이 달라진 날들. 며칠씩 같은 값이 이어지는 자료(금리)는 이것만으로 빠진 날이 없다."""
    return [row for before, row in zip([None, *run], run) if before is None or row["value"] != before["value"]]


def _daily(rows: list[dict]) -> tuple[list[dict], str | None]:
    """날짜별 표와, 줄였으면 어떻게 줄였는지. 간격으로 솎으면 값이 바뀐 날이 빠지므로 바뀐 날만 남기는 쪽을 먼저 본다."""
    if len(rows) <= MAX_DAILY_ROWS:
        return rows, None
    runs = _runs(rows)
    changes = [row for run in runs for row in _changes(run)]
    if len(changes) <= MAX_DAILY_ROWS:
        return changes, (f"관측 {len(rows)}일 가운데 수집을 시작한 날과 값이 바뀐 날만 표에 넣었습니다. 날짜를 아는 변경은 {len(changes) - len(runs)}번이고, "
                         f"수집한 날 가운데 표에 없는 날은 표의 바로 앞 날짜와 같은 값입니다 (마지막 관측일 {rows[-1]['date']}).")
    step = -(-len(rows) // MAX_DAILY_ROWS)
    picked = rows[::step]
    picked = picked if picked[-1] is rows[-1] else [*picked, rows[-1]]
    return picked, (f"관측 {len(rows)}일 중 {len(picked)}일만 표에 넣었습니다 (처음·마지막 포함). "
                    "표만으로는 어떤 값을 넘거나 내려간 날을 알 수 없으니, 그 값을 level 에 넣어 다시 조회하세요.")


def _collected(rows: list[dict], start: str) -> str | None:
    """요청한 기간에 수집하지 않은 부분이 있으면, 자료가 있는 기간을 알린다."""
    runs = _runs(rows)
    if len(runs) == 1 and (date.fromisoformat(rows[0]["date"]) - date.fromisoformat(start)).days <= GAP_DAYS:
        return None
    spans = ", ".join(f"{run[0]['date']}~{run[-1]['date']}" for run in runs)
    moved = "".join(f" {a[-1]['date']} {a[-1]['value']}에서 {b[0]['date']} {b[0]['value']}로 달라졌지만, 그 사이 언제 몇 번 바뀌었는지는 알 수 없습니다."
                    for a, b in zip(runs, runs[1:]) if a[-1]["value"] != b[0]["value"])
    return f"수집한 자료는 {spans}뿐이고 그 밖의 날짜는 값을 모릅니다.{moved}"


def _crossings(rows: list[dict], level: float) -> str:
    """level 을 넘거나 내려간 날 (이어서 수집한 앞 관측과 견준다)."""
    ups, downs = [], []
    for run in _runs(rows):
        for before, row in zip(run, run[1:]):
            if (before["value"] >= level) != (row["value"] >= level):
                (ups if row["value"] >= level else downs).append(row)

    def told(name: str, found: list[dict]) -> str:
        return f"{name} 날은 {len(found)}번이고 첫날은 {found[0]['date']} ({found[0]['value']})" if found else f"{name} 날 없음"

    def last(name: str, days: list[dict]) -> str:
        return f"{name}이었던 날은 {len(days)}일이고 마지막은 {days[-1]['date']} ({days[-1]['value']})" if days else f"{name}이었던 날 없음"

    above, below = [r for r in rows if r["value"] >= level], [r for r in rows if r["value"] < level]
    return (f"기준 {level:g}: 기간 첫 관측일({rows[0]['date']})에는 {'이상' if rows[0]['value'] >= level else '미만'}. "
            f"{told('이상으로 올라간', ups)}. {told('미만으로 내려간', downs)}. {last('이상', above)}. {last('미만', below)}.")


def history_bundle(history: dict, codes: list[str] | None = None, level: float | None = None) -> DataBundle:
    """기간 조회 결과. 첫날과 견준 값은 period_ 칸에 둔다: previous·change 는 직전 관측과 견준 값이라,
    거기에 첫날 값을 넣으면 답과 문서 양식이 '전일 대비'로 쓴다."""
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
        item.update(value=rows[-1]["value"], as_of=rows[-1]["date"])
        if len(rows) > 1:
            item.update(period_first=rows[0]["value"], period_first_as_of=rows[0]["date"], period_change=_round(last - first))
            if first:
                item["period_change_pct"] = _round((last - first) / first * 100)
        high_day = rows[values.index(high)]["date"]
        low_day = rows[values.index(low)]["date"]
        item["note"] = (f"기간 최고 {_round(high)} ({high_day}), 최저 {_round(low)} ({low_day}), "
                        f"평균 {_round(sum(values) / len(values))}, 관측 {len(rows)}일")
        if level is not None:
            item["level_note"] = _crossings(rows, level)
        items.append(item)
        tables[key], shortened = _daily(rows)
        notes += [f"{key}: {text}" for text in (_collected(rows, history["start"]), shortened) if text]
    notes += list(history.get("notes", []))
    notes.append("시장 기준 통계이며 개별 은행이 고시하는 고객 환율·금리와 다릅니다.")
    return {"kind": BUNDLE_KIND, "domain": "market", "source": SOURCE, "as_of": history["end"],
            "period": {"start": history["start"], "end": history["end"]}, "items": items, "tables": tables, "notes": notes}
