"""제조 재고 MCP 서버 (시연용 가상 데이터). 플랫폼의 '다른 산업 붙이기 시험'용.

결과는 플랫폼 공통 데이터 묶음 형식(contracts/data.py)으로 돌려준다. 그래서 플랫폼은 이 서버를 위한 코드 없이
EXTRA_MCP_URLS · config/domains/inventory.yaml · 문서 양식 · 에이전트 템플릿 · 권한 규칙만으로 붙인다.

  get_stock_snapshot  기준일의 공장·품목별 재고 (전일 대비, 그날 입고·출고, 안전재고 미달)
  get_stock_history   기간의 공장·품목별 재고 추이 (처음·마지막·증감·최고·최저, 날짜별 값)

실행: PYTHONPATH=mcp-servers/inventory/src uv run --no-sync python -m inventory_mcp.server   (기본 127.0.0.1:9200/mcp)
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from .data import ITEMS, SITES, START, series

SOURCE = "가상 제조 MES (시연용 데이터)"
# 안내 문장은 지시문처럼 읽히지 않게 쓴다 ("…가 아닙니다." 꼴은 지시문 검사 모델(Kanana)이 지시 주입으로 잘못 판정했다, 2026-12-10)
DEMO_NOTE = "자료 구분: 시연용 가상 재고 (실제 공장 값 아님)"
MAX_ROWS = 31
Site = Literal["PT", "GM"]
Item = Literal["SUB", "CON", "CEL"]
Day = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$", description="YYYY-MM-DD")]
READ = ToolAnnotations(read_only_hint=True)


def today() -> date:
    return datetime.now(ZoneInfo("Asia/Seoul")).date()


def _day(value: str | None, default: date) -> date:
    if not value:
        return default
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ToolError("날짜는 YYYY-MM-DD 로 주세요.") from exc


def _pairs(sites: list[str] | None, items: list[str] | None) -> list[tuple[str, str]]:
    return [(s, i) for s in (sites or list(SITES)) for i in (items or list(ITEMS))]


def _pct(now: int, before: int) -> float | None:
    return round((now - before) / before * 100, 2) if before else None


def snapshot(base_date: str | None = None, sites: list[str] | None = None, items: list[str] | None = None) -> dict:
    end = _day(base_date, today())
    if end > today():
        raise ToolError("미래 날짜의 재고는 조회할 수 없습니다.")
    if end < START:
        raise ToolError(f"{START.isoformat()} 이전 재고는 없습니다.")
    rows, flows, notes = [], [], []
    for site, item in _pairs(sites, items):
        name, unit, safety, _ = ITEMS[item]
        days = series(site, item, end)
        today_row, before = days[-1], days[-2] if len(days) > 1 else days[-1]
        row = {"key": f"{site}-{item}", "label": f"{SITES[site]} {name}", "value": today_row.stock, "unit": unit,
               "as_of": end.isoformat(), "previous": before.stock, "previous_as_of": before.day.isoformat(),
               "change": today_row.stock - before.stock}
        if (pct := _pct(today_row.stock, before.stock)) is not None:
            row["change_pct"] = pct
        if today_row.stock < safety:
            row["note"] = f"안전재고 {safety:,}{unit} 미달"
            notes.append(f"{SITES[site]} {name}: 재고 {today_row.stock:,}{unit}, 안전재고 {safety:,}{unit} 미달")
        rows.append(row)
        flows.append({"site": SITES[site], "item": name, "inbound": today_row.inbound, "outbound": today_row.outbound,
                      "stock": today_row.stock, "safety_stock": safety, "unit": unit})
    # 개수도 조회 단계에서 센다: 답을 쓰는 모델이 센 숫자는 조회 결과와 대조할 수 없다 (2026-12-10 "4건"이 숫자 검사에 걸림)
    short = sum("note" in row for row in rows)
    notes.insert(0, f"안전재고 미달 {short}건 (조회한 {len(rows)}건 중)")
    notes.append(DEMO_NOTE)
    return {"kind": "data_bundle", "domain": "inventory", "source": SOURCE, "as_of": end.isoformat(),
            "items": rows, "tables": {"flows": flows}, "notes": notes}


def history(start: str, end: str, sites: list[str] | None = None, items: list[str] | None = None) -> dict:
    first, last = _day(start, today()), min(_day(end, today()), today())
    if first > last or (last - first).days > 400:
        raise ToolError("기간은 시작일이 종료일보다 앞이고 400일 이내여야 합니다.")
    first = max(first, START)
    rows, tables, notes = [], {}, []
    for site, item in _pairs(sites, items):
        name, unit, safety, _ = ITEMS[item]
        days = [d for d in series(site, item, last) if d.day >= first]
        key = f"{site}-{item}"
        stocks = [d.stock for d in days]
        high, low = max(stocks), min(stocks)
        high_day, low_day = days[stocks.index(high)].day, days[stocks.index(low)].day
        row = {"key": key, "label": f"{SITES[site]} {name}", "value": days[-1].stock, "unit": unit,
               "as_of": days[-1].day.isoformat(), "previous": days[0].stock, "previous_as_of": days[0].day.isoformat(),
               "change": days[-1].stock - days[0].stock,
               "note": (f"기간 최고 {high:,} ({high_day}), 최저 {low:,} ({low_day}), 입고 합계 {sum(d.inbound for d in days):,}, "
                        f"출고 합계 {sum(d.outbound for d in days):,}, 안전재고 미달 {sum(d.stock < safety for d in days)}일")}
        if (pct := _pct(days[-1].stock, days[0].stock)) is not None:
            row["change_pct"] = pct
        rows.append(row)
        step = max(1, -(-len(days) // MAX_ROWS))
        picked = days[::step] if days[::step][-1] is days[-1] else [*days[::step], days[-1]]
        tables[key] = [{"date": d.day.isoformat(), "stock": d.stock, "inbound": d.inbound, "outbound": d.outbound} for d in picked]
        if len(picked) < len(days):
            notes.append(f"{key}: {len(days)}일 중 {len(picked)}일만 표에 넣었습니다 (처음·마지막 포함).")
    notes.append(DEMO_NOTE)
    return {"kind": "data_bundle", "domain": "inventory", "source": SOURCE, "as_of": last.isoformat(),
            "period": {"start": first.isoformat(), "end": last.isoformat()}, "items": rows, "tables": tables, "notes": notes}


def build_server() -> MCPServer:
    server = MCPServer("inventory", version="0.1.0", instructions="공장·품목별 재고 조회 (시연용 가상 데이터).")

    @server.tool(title="공장 재고 조회", annotations=READ)
    async def get_stock_snapshot(base_date: Day | None = None, sites: list[Site] | None = None,
                                 items: list[Item] | None = None) -> dict:
        """기준일(생략하면 오늘)의 공장·품목별 재고를 조회합니다. 전일 대비 증감, 그날 입고·출고, 안전재고 미달 여부를 반환합니다.
        sites: PT=평택 공장, GM=구미 공장. items: SUB=반도체 기판, CON=커넥터, CEL=배터리 셀. 생략하면 전부."""
        return snapshot(base_date, sites, items)

    @server.tool(title="재고 기간 추이 조회", annotations=READ)
    async def get_stock_history(start: Day, end: Day, sites: list[Site] | None = None,
                                items: list[Item] | None = None) -> dict:
        """기간(최대 400일)의 공장·품목별 재고 추이를 조회합니다. 처음·마지막 재고와 증감·증감률, 최고·최저, 입고·출고 합계,
        안전재고 미달 일수를 계산해 반환합니다."""
        return history(start, end, sites, items)

    return server


def main():
    import uvicorn

    host, port = os.environ.get("INVENTORY_MCP_HOST", "127.0.0.1"), int(os.environ.get("INVENTORY_MCP_PORT", "9200"))
    print(f"[inventory-mcp] 가상 재고 · http://{host}:{port}/mcp", flush=True)
    uvicorn.run(build_server().streamable_http_app(host=host), host=host, port=port)


if __name__ == "__main__":
    main()
