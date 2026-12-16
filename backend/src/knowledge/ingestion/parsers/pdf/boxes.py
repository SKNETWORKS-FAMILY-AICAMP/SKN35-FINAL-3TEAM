# -*- coding: utf-8 -*-
"""상자 계산 도우미. 상자 = (왼쪽, 위, 오른쪽, 아래), 왼쪽 위 원점 (pt). 파일마다 따로 있던 같은 계산을 모았다 (12-16)."""
from __future__ import annotations


def item_box(doc, prov) -> tuple:
    """문서 항목의 위치(prov) → 상자."""
    b = prov.bbox.to_top_left_origin(doc.pages[prov.page_no].size.height)
    return (b.l, b.t, b.r, b.b)


def area(a) -> float:
    return max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])


def inter(a, b) -> float:
    """겹친 넓이."""
    return area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def inside(a, box) -> float:
    """상자 a 넓이 중 box 안에 든 비율."""
    n = area(a)
    return inter(a, box) / n if n > 0 else 0.0


def iou(a, b) -> float:
    i = inter(a, b)
    u = area(a) + area(b) - i
    return i / u if u > 0 else 0.0
