# -*- coding: utf-8 -*-
"""양옆이 트인 표 닫기: 좌·우 바깥 세로 테두리를 생략한 표에 가상 테두리를 합성한다.

이식 출처와 고지
  kordoc (https://github.com/chrisryugj/kordoc) — MIT License, Copyright 2026 chrisryugj.
  pdf/line-extract.ts closeOpenTableEdges · chainCollinearRules 를 Python 으로 옮겼다.
  변경 사항: 선 형식을 우리 PageLines((y, x0, x1) / (x, y0, y1), 왼쪽 위 원점)로 바꿨다. 선 굵기 정보가 없어
  '굵은 바깥 테두리 · 가는 안쪽 선' 으로 쌓인 표를 가르는 판정(EDGE_FRAME_WIDTH_K)은 옮기지 않았다(간격 판정만).

왜 필요한가
  한국 행정문서 표는 좌·우 바깥 테두리를 긋지 않는 모양이 흔하다(가로 괘선은 전폭, 세로선은 안쪽 구분선만).
  우리 선 격자(line_tables)는 이런 표의 바깥 열을 잃어 일부러 건너뛰고(WIDTH_COVER·한쪽 트임) TableFormer 결과를 썼다.
  시험셋 v2 서울 공연예술제 13x5·19x5, 요양원 11x5 가 이 모양이고 kordoc 은 가상 테두리로 다 맞혔다.

방법 (원본과 같다)
  1) 같은 y 에 끊어 그은 가로선 조각을 논리 괘선 하나로 잇는다(체인).
  2) 양끝 x 가 EDGE_ALIGN_TOL 안으로 같은 괘선끼리 묶는다. 같은 폭 표가 위아래로 쌓였으면 큰 세로 간격에서 가른다
     (간격이 중앙값의 EDGE_YGAP_SPLIT_K 배 넘고, 그 띠를 건너지르는 세로선이 없을 때만).
  3) 괘선 EDGE_MIN_RULES 개 이상·높이 EDGE_MIN_SPAN 이상 묶음에, 안쪽(양끝에서 EDGE_INSET 안) 세로선이 괘선 둘 이상과
     실제로 교차하면 표다. 그 묶음의 왼끝·오른끝 근처에 세로선이 없으면 그 자리에 가상 세로 테두리를 합성한다.
  원본과 다른 점 (12-16): 변 전체가 아니라 괘선 사이마다 판단한다 — 표 사이 문단 띠에는 긋지 않고(_cut_bands),
     일부 높이에만 세로선이 있는 변은 나머지 높이에 긋는다.
"""
from __future__ import annotations

EDGE_ALIGN_TOL = 3.0      # 끝점 정렬 묶음 허용 오차 (pt)
EDGE_MIN_RULES = 3        # 묶음 최소 괘선 수
EDGE_MIN_SPAN = 12.0      # 묶음 최소 높이 (pt)
EDGE_INSET = 15.0         # 안쪽 세로선: 묶음 좌우 끝에서 이만큼 안
EDGE_NEAR = 10.0          # 변 근처에 이미 세로선이 있다고 보는 거리
EDGE_CONNECT_TOL = 5.0    # 교차·닿음 판정 여유
EDGE_YGAP_SPLIT_K = 2.5   # 쌓인 표 가르기 — 간격 중앙값의 이 배
EDGE_YGAP_ABS_MIN = 30.0  # 〃 최소 간격 (pt)
BAND_LINES = 3.0          # 표 사이 띠: 높이가 글자 높이의 이 배수 이상이어야 한다 ('휴식'·소제목 같은 진짜 전폭 행은 한 줄 높이)
BAND_CROSS = 0.9          # 세로선이 띠 높이의 이 비율 이상을 지나면 열 구분선이 있는 행이다
EDGE_OUTSIDE = 3.0        # 세로선이 괘선 끝에서 바깥으로 이만큼(pt)까지만 닿은 것으로 본다 (line_tables.TOUCH 와 같은 값)
OPEN_END_LINES = 3        # 위·아래가 트인 표: 같은 높이에서 끝나는 세로선 수 (바깥 변 둘 + 안쪽 하나 이상)
OPEN_END_LEN = 60.0       # 그 세로선들이 마지막 가로선보다 이만큼(pt) 더 나가 있어야 한다
OPEN_END_COL = 20.0       # 그 세로선 사이 간격(열 너비)의 최솟값
EDGE_DRAWN = 0.5          # 괘선 사이 높이의 이 비율 이상을 실제 세로선이 지나면 그 자리는 닫힌 변이다
CHAIN_Y_TOL = 1.5         # 체인: 같은 괘선으로 보는 y 오차
CHAIN_GAP = 3.0           # 체인: 잇는 최대 틈


def chain_collinear(hs):
    """같은 y 의 이어진 가로선 조각을 논리 괘선 하나로 (판정 전용 — 원래 선은 바꾸지 않는다)."""
    if len(hs) <= 1:
        return list(hs)
    srt = sorted(hs, key=lambda h: (h[0], h[1]))
    rules, start = [], 0

    def flush(end):
        band = sorted(srt[start:end], key=lambda h: h[1])
        y, x0, x1 = band[0]
        for hy, a, b in band[1:]:
            if a - x1 <= CHAIN_GAP:
                x1 = max(x1, b)
            else:
                rules.append((y, x0, x1))
                y, x0, x1 = hy, a, b
        rules.append((y, x0, x1))
    for i in range(1, len(srt) + 1):
        if i == len(srt) or srt[i][0] - srt[start][0] > CHAIN_Y_TOL:
            flush(i)
            start = i
    return rules


def _cut_bands(ys, left, right, vs, words) -> tuple[list[bool], list[bool]]:
    """괘선 ys 사이마다 ('표 사이 띠'인가, 세로선이 지나는가). 띠에는 가상 테두리를 긋지 않는다.

    왜: 같은 폭의 글상자·표가 위아래로 맞붙은 쪽(통계 보도자료)에서 가상 테두리가 표 사이 문단까지 관통해, 표 두세 개와
      그 사이 글이 한 표로 붙었다 (옛 시험셋 k250315 13쪽: 17x20 한 개 → 원래 표 세 개).
    띠: 실제 세로선이 하나도 지나지 않고, 높이가 글자 높이의 BAND_LINES 배 이상인 곳. 낮은 것은 표 안의 전폭 행
      (소제목·'휴식')일 수 있어 그대로 둔다. 글자가 없는 띠는 다른 띠나 묶음 끝에 붙어 있을 때만 함께 끊는다."""
    cut, empty, columns = [], [], []
    for a, b in zip(ys, ys[1:]):
        crossed = any(left - EDGE_CONNECT_TOL <= v[0] <= right + EDGE_CONNECT_TOL
                      and min(v[2], b) - max(v[1], a) >= BAND_CROSS * (b - a) for v in vs)
        ws = [w for w in words if a <= (w[2] + w[4]) / 2 <= b and left <= (w[1] + w[3]) / 2 <= right]
        size = sorted(w[4] - w[2] for w in ws)[len(ws) // 2] if ws else 0.0
        cut.append(bool(ws) and not crossed and b - a >= BAND_LINES * size)
        empty.append(not ws and not crossed)
        columns.append(crossed)
    for order in (range(len(cut)), range(len(cut) - 1, -1, -1)):
        before = True                                         # 묶음 끝은 끊긴 것으로 본다
        for i in order:
            cut[i] = cut[i] or (empty[i] and before)
            before = cut[i]
    return cut, columns


def close_open_edges(hs, vs, words=()):
    """가로선 hs [(y, x0, x1)], 세로선 vs [(x, y0, y1)], 그 쪽 낱말 → 합성한 가상 세로 테두리 목록 [(x, y0, y1)]."""
    if len(hs) < EDGE_MIN_RULES:
        return []
    # 1) 끝점 정렬 묶음
    groups: list[list] = []
    for hl in chain_collinear(hs):
        for g in groups:
            if abs(g[0][1] - hl[1]) <= EDGE_ALIGN_TOL and abs(g[0][2] - hl[2]) <= EDGE_ALIGN_TOL:
                g.append(hl)
                break
        else:
            groups.append([hl])
    # 1b) 같은 폭으로 위아래 쌓인 표를 큰 간격에서 가른다 (사이 본문을 관통하는 가상 테두리 방지)
    split, cuts = [], []
    for g in groups:
        srt = sorted(g, key=lambda h: h[0])
        gaps = sorted(srt[i][0] - srt[i - 1][0] for i in range(1, len(srt)))
        median = gaps[len(gaps) >> 1] if gaps else 0.0
        cur = [srt[0]] if srt else []
        for i in range(1, len(srt)):
            lo, hi = srt[i - 1][0], srt[i][0]
            gx1, gx2 = min(srt[i - 1][1], srt[i][1]), max(srt[i - 1][2], srt[i][2])
            # 그 띠를 건너지르는 세로선(병합 큰 행의 좌우변·안쪽 구분선)이 있으면 표 안 큰 행이다
            bridged = any(v[1] <= lo + EDGE_NEAR and v[2] >= hi - EDGE_NEAR and gx1 - EDGE_CONNECT_TOL <= v[0] <= gx2 + EDGE_CONNECT_TOL
                          for v in vs)
            if median > 0 and hi - lo > median * EDGE_YGAP_SPLIT_K and hi - lo > EDGE_YGAP_ABS_MIN and not bridged \
                    and len(cur) >= EDGE_MIN_RULES and len(srt) - i >= EDGE_MIN_RULES:
                split.append(cur)
                cur = []
                cuts.append((lo, hi, gx1, gx2))
            cur.append(srt[i])
        if cur:
            split.append(cur)
    # 한 묶음에서 가른 띠는 겹쳐 놓인 다른 묶음도 가른다
    if cuts:
        parts = []
        for g in split:
            gx1, gx2 = min(h[1] for h in g), max(h[2] for h in g)
            own = [c for c in cuts if min(c[3], gx2) - max(c[2], gx1) >= (gx2 - gx1) * 0.5]
            cur = []
            for h in g:
                if cur and any(cur[-1][0] <= c[0] + EDGE_CONNECT_TOL and h[0] >= c[1] - EDGE_CONNECT_TOL for c in own):
                    parts.append(cur)
                    cur = []
                cur.append(h)
            if cur:
                parts.append(cur)
        split = parts
    # 2)·3) 안쪽 세로선이 실존하는 묶음의 열린 변에 가상 테두리
    out = []
    for g in split:
        if len(g) < EDGE_MIN_RULES:
            continue
        y_min, y_max = min(h[0] for h in g), max(h[0] for h in g)
        x1 = sum(h[1] for h in g) / len(g)
        x2 = sum(h[2] for h in g) / len(g)
        if y_max - y_min < EDGE_MIN_SPAN:
            continue

        def cross(v):
            return sum(1 for h in g if h[1] - EDGE_CONNECT_TOL <= v[0] <= h[2] + EDGE_CONNECT_TOL
                       and v[1] - EDGE_CONNECT_TOL <= h[0] <= v[2] + EDGE_CONNECT_TOL)
        if not any(x1 + EDGE_INSET < v[0] < x2 - EDGE_INSET and cross(v) >= 2 for v in vs):
            continue
        # 변마다 괘선 사이를 하나씩 본다: 표 사이 띠는 건너뛰고, 실제 세로선이 없는 자리에만 긋는다.
        # (kordoc 원본은 묶음 높이 안 아무 데나 세로선이 있으면 닫힌 변으로 본다 — 위쪽 결재란의 세로선 하나 때문에
        #  아래 표의 바깥 열을 통째로 잃었다. 옛 시험셋 시니어클럽 성과평가 2쪽 12x4 → 12x2)
        ys = []
        for h in sorted(g):
            if not ys or h[0] - ys[-1] > EDGE_CONNECT_TOL:
                ys.append(h[0])
        cut, columns = _cut_bands(ys, x1, x2, vs, words)
        for ex, inward in ((x1, 1), (x2, -1)):
            # 괘선 끝보다 바깥에 떨어져 있는 세로선은 이 표의 변이 아니라 표를 둘러싼 글상자 테두리다
            near = [v for v in vs if -EDGE_OUTSIDE <= (v[0] - ex) * inward <= EDGE_NEAR]
            run, after_drawn = [], False                      # 이어서 그을 구간들 [(위, 아래, 세로선이 지나는가)]
            for a, b, c, col in list(zip(ys, ys[1:], cut, columns)) + [(y_max, y_max, True, False)]:
                drawn = any(min(v[2], b) - max(v[1], a) >= EDGE_DRAWN * (b - a) for v in near)
                # 이 구간 안을 더 넓은 가로선이 지나가면 ex 는 바깥 변이 아니라 표 안쪽 열 경계다 — 그으면 병합 칸이 갈라진다
                c = c or any(a + EDGE_CONNECT_TOL < h[0] < b - EDGE_CONNECT_TOL and h[1] < ex - EDGE_NEAR and h[2] > ex + EDGE_NEAR for h in hs)
                if not c and not drawn:
                    run.append((a, b, col))
                    continue
                # 닫힌 표와 맞닿은 쪽의 세로선 없는 구간은 표 사이 틈이다 (제목 띠 '붙임1 | …' 과 아래 표가 붙는 것 방지)
                while run and after_drawn and not run[0][2]:
                    run.pop(0)
                while run and drawn and not c and not run[-1][2]:
                    run.pop()
                if any(col_ for _, _, col_ in run):
                    out.append((ex, run[0][0], run[-1][1]))
                run, after_drawn = [], drawn and not c
    return out


def close_open_ends(hs, vs, words=()):
    """위나 아래 가로선이 없는 표의 그 자리에 놓을 가상 가로선 [(y, x0, x1)].

    왜: 쪽을 넘어가는 표는 쪽 끝에서 가로 테두리를 긋지 않는 일이 많다. 선 묶음이 닫히지 않아 표가 되지 못하고,
      나란한 열의 글이 한 줄로 섞였다 (옛 시험셋 r4182 23쪽 신구조문표: 머리 행만 있고 아래가 트임).
    조건: 세로선 셋 이상이 같은 높이에서 끝나고, 그 끝에 가로선이 없고, 마지막 가로선에서 멀리 나가 있고,
      세로선 사이 칸 둘 이상에 글이 있다 (그래프 눈금선·장식 선은 글이 없다)."""
    cols: list[list[float]] = []                              # 같은 x 의 이어진 세로선 조각 → 한 줄
    for x, y0, y1 in sorted(vs):
        if cols and abs(cols[-1][0] - x) <= CHAIN_GAP and y0 <= cols[-1][2] + CHAIN_GAP and y1 >= cols[-1][1] - CHAIN_GAP:
            cols[-1][1], cols[-1][2] = min(cols[-1][1], y0), max(cols[-1][2], y1)
        else:
            cols.append([x, y0, y1])
    out = []
    for end, sign in ((1, -1), (2, 1)):                       # 1 = 위쪽 끝, 2 = 아래쪽 끝
        done = set()
        for i, c in enumerate(cols):
            if i in done:
                continue
            same = [j for j, d in enumerate(cols) if abs(d[end] - c[end]) <= EDGE_ALIGN_TOL and d[2] - d[1] >= OPEN_END_LEN]
            done.update(same)
            xs = [cols[j][0] for j in same]
            if len(xs) < OPEN_END_LINES or min(b - a for a, b in zip(xs, xs[1:])) < OPEN_END_COL:
                continue
            y = sum(cols[j][end] for j in same) / len(same)
            touching = [h for h in hs if h[1] < xs[-1] - EDGE_CONNECT_TOL and h[2] > xs[0] + EDGE_CONNECT_TOL]
            if any((y - h[0]) * sign < OPEN_END_LEN and (h[0] - y) * sign <= EDGE_CONNECT_TOL for h in touching):
                continue                                      # 그 끝(또는 가까이)에 가로선이 있다
            top, bottom = max(cols[j][1] for j in same), min(cols[j][2] for j in same)
            a, b = (y, min([h[0] for h in touching if h[0] > y] + [bottom])) if end == 1 else (max([h[0] for h in touching if h[0] < y] + [top]), y)
            filled = sum(any(l <= (w[1] + w[3]) / 2 <= r and a <= (w[2] + w[4]) / 2 <= b for w in words) for l, r in zip(xs, xs[1:]))
            if filled >= 2:
                out.append((y, xs[0], xs[-1]))
    return out
