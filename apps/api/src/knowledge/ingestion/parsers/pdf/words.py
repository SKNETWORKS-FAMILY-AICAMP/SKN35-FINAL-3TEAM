# -*- coding: utf-8 -*-
"""낱말 읽는 순서 — 칸 안 낱말을 줄(위→아래)·줄 안(왼→오른) 순서로 (선 격자·규칙선·칸 클립·반영이 같은 방법으로 칸 글자를 채운다).
예전 위치: table_backends/fill.py (표 인식기 바꿔 끼우기 뼈대 — 쓰지 않아 5단계에서 지움)."""
from __future__ import annotations

LINE_OVERLAP = 0.5    # 두 낱말의 세로 겹침이 낮은 쪽 높이의 이 비율 이상이면 같은 줄


def order_words(words) -> list:
    """word_lines를 이어 붙인 한 줄 목록."""
    return [w for ln in word_lines(words) for w in ln]


def word_lines(words) -> list[list]:
    """칸 안 낱말 [(글자, l, t, r, b)] → 읽는 순서 (줄은 위→아래, 줄 안은 왼→오른).

    줄 묶기는 세로로 겹치는 정도로 한다. 예전 방식(가운데 y ÷ 글자 높이를 반올림)은 같은 줄 낱말이
    반올림 경계에 걸리면 다른 줄로 갈라져 '중량물 취급작업은'이 '취급작업은 중량물'로 뒤집혔다
    (시험셋 v2 작업장 점검표, 칸 단위 채점 score_cells로 발견)."""
    lines: list[list] = []
    for w in sorted(words, key=lambda w: (w[2] + w[4]) / 2):
        if lines:
            cur = lines[-1]
            t, b = min(x[2] for x in cur), max(x[4] for x in cur)
            ov = min(b, w[4]) - max(t, w[2])
            if ov >= LINE_OVERLAP * min(b - t, w[4] - w[2]):
                cur.append(w)
                continue
        lines.append([w])
    return [sorted(ln, key=lambda w: w[1]) for ln in lines]
