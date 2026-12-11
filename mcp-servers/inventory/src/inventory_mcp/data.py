"""시연용 가상 제조 재고 (공장 2곳 × 품목 3개, 2025-01-01부터 오늘까지 날마다).

같은 날짜면 언제 만들어도 같은 값이 나온다 (날짜·공장·품목으로 정한 난수). 실제 MES 를 붙일 때는 이 파일만 바꾼다.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, timedelta

SITES = {"PT": "평택 공장", "GM": "구미 공장"}
ITEMS = {  # 코드: (이름, 단위, 안전재고, 하루 평균 출고)
    "SUB": ("반도체 기판", "장", 8000, 1200),
    "CON": ("커넥터", "개", 20000, 3500),
    "CEL": ("배터리 셀", "개", 5000, 900),
}
START = date(2025, 1, 1)


@dataclass(frozen=True)
class Day:
    day: date
    stock: int
    inbound: int
    outbound: int


def _series(site: str, item: str, until: date) -> list[Day]:
    _, _, safety, daily = ITEMS[item]
    stock = int(safety * 1.6)
    days: list[Day] = []
    current = START
    while current <= until:
        rng = random.Random(f"{site}-{item}-{current.isoformat()}")
        weekend = current.weekday() >= 5
        outbound = 0 if weekend else int(daily * rng.uniform(0.6, 1.4))
        # 재고가 안전재고 근처로 떨어지면 입고를 늘린다 (발주 시차를 흉내 내려고 가끔 건너뛴다)
        need = stock < safety * 1.2
        inbound = 0 if weekend or rng.random() < 0.35 else int(daily * (rng.uniform(1.3, 2.2) if need else rng.uniform(0.4, 1.3)))
        stock = max(0, stock + inbound - outbound)
        days.append(Day(current, stock, inbound, outbound))
        current += timedelta(days=1)
    return days


_CACHE: dict[tuple[str, str, date], list[Day]] = {}


def series(site: str, item: str, until: date) -> list[Day]:
    key = (site, item, until)
    if key not in _CACHE:
        _CACHE.clear() if len(_CACHE) > 64 else None
        _CACHE[key] = _series(site, item, until)
    return _CACHE[key]
