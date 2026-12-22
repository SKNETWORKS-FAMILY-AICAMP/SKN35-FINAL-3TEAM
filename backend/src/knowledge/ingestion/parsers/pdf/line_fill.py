# -*- coding: utf-8 -*-
"""모델이 표로 읽지 못한 자리를 선 격자 표로 채운다 (12-16, light_read·stacked_cells 에 흩어져 있던 것을 모았다).

  line_tables_on_page  글자층으로 채우는 쪽의 표 전부 (light_read.fill_light 가 부른다)
  pictures_to_tables   모델이 그림으로 읽은 숫자 표·단계 상자 → 표 (그림 글자 꺼내기보다 먼저)
  add_side_by_side     모델이 글로 읽은 나란한 상자('올해 ▷ 내년') → 표 (고르기가 끝난 뒤 남은 자리)
이미 표가 있는 자리는 건드리지 않는다. 모델이 표로 읽은 자리를 고르는 일은 arbiter, 양옆이 트인 서식표는 rule_tables 가 맡는다.
선 격자 후보는 모두 같은 LineCandidates 에서 온다.
"""
from __future__ import annotations

from docling_core.types.doc import DoclingDocument, PictureItem, TableData, TableItem, TextItem

from knowledge.ingestion.parsers.pdf import apply
from knowledge.ingestion.parsers.pdf.boxes import inside, item_box
from knowledge.ingestion.parsers.pdf.line_tables import SNAP, LineCandidates, _clusters, _drop_thin, grid_table
from knowledge.ingestion.parsers.pdf.stacked_cells import VALUE, split_lumps, split_stacked

BOX_ROW_TOL = 3.0         # 나란한 상자: 행 경계 높이가 이만큼(pt) 안으로 같아야 한 표로 본다
MIN_TABLE_CELLS = 2       # 글자 든 칸이 이보다 적은 선 격자는 표로 보지 않는다 (글 상자·밑줄 묶음)
# 그림 → 표
PIC_OVERLAP = 0.6      # 그림 자리와 선 격자 표 자리가 서로 이만큼 겹쳐야 한다
PIC_ROWS, PIC_COLS = 5, 3
PIC_VALUES = 0.7       # 글자 있는 칸 중 숫자 칸 비율
PIC_FILLED = 0.3       # 전체 칸 중 글자 있는 칸 비율


def side_by_side_boxes(cands: list, ws: list) -> list[tuple[tuple, object]]:
    """떨어져 나란히 놓인 한 열짜리 선 상자들 → 표 하나 (상자 사이 빈 폭도 열).

    왜: '2026년 ▷ 2027년' 비교표나 단계표는 상자 사이를 띄워 그린다. 선 묶음이 상자마다 따로라 한 열짜리로 버려지고,
      두 상자의 같은 높이 글이 한 줄로 섞였다 (옛 시험셋 공연예술제 5쪽, 정신의료기관 3쪽, f88308 11쪽).
    조건: 두 행 이상인 한 열 상자 둘 이상이 행 경계까지 모두 같은 높이이고, 사이 폭이 가장 좁은 상자보다 좁다."""
    boxes = []
    for c in cands:
        data = grid_table(c.raw["hs"], c.raw["vs"], ws)       # 뭉친 칸을 나누기 전 모양으로 한 열인지 본다
        if data is not None and data.num_cols == 1 and data.num_rows >= 2:
            boxes.append((c, _drop_thin(_clusters([h[0] for h in c.raw["hs"]], SNAP))))
    out, used = [], set()
    for i, (c, ys) in enumerate(boxes):
        if i in used:
            continue
        row = [j for j, (_, other) in enumerate(boxes) if j not in used and len(other) == len(ys)
               and all(abs(a - b) <= BOX_ROW_TOL for a, b in zip(ys, other))]
        row.sort(key=lambda j: boxes[j][0].box[0])
        bs = [boxes[j][0].box for j in row]
        gaps = [b[0] - a[2] for a, b in zip(bs, bs[1:])]
        if len(bs) < 2 or min(gaps) <= 0 or max(gaps) >= min(b[2] - b[0] for b in bs):
            continue
        used.update(row)
        hs = [(y, bs[0][0], bs[-1][2]) for y in ys]          # 상자 사이도 같은 행 경계로 잇는다
        vs = [(x, ys[0], ys[-1]) for b in bs for x in (b[0], b[2])]
        data = grid_table(hs, vs, ws)
        if data is not None and sum(1 for cell in data.table_cells if cell.text.strip()) >= MIN_TABLE_CELLS:
            out.append(((bs[0][0], ys[0], bs[-1][2], ys[-1]), data))
    return out


def add_side_by_side(doc: DoclingDocument, lc: LineCandidates) -> tuple[list[dict], list]:
    """모델이 읽은 쪽에서 나란한 상자 표를 찾아 넣는다 → (기록, 새 표). 모델은 상자마다 글로 읽어 왼쪽·오른쪽이 이어지지 않는다.
    이미 표가 있거나 그림과 겹치는 자리는 건드리지 않는다. 표에 들어간 본문 글은 지운다 (apply.drop_duplicates)."""
    log, made = [], []
    for p in lc.words:
        if p not in doc.pages:
            continue
        for box, data in page_boxes(p, lc):
            texts, taken = [], False
            for it, _ in doc.iterate_items():
                for pr in getattr(it, "prov", None) or []:
                    if pr.page_no != p:
                        continue
                    b = item_box(doc, pr)
                    if isinstance(it, (TableItem, PictureItem)):
                        taken = taken or inside(b, box) > 0.1 or inside(box, b) > 0.1
                    elif inside(b, box) >= 0.5:
                        texts.append(it)
            if taken or not texts:
                continue
            t = apply.insert_table(doc, p, box, data, texts[0])
            apply.drop_duplicates(doc, t, p, box)
            made.append(t)
            log.append({"page": p, "size": f"{data.num_rows}x{data.num_cols}"})
    return log, made


def page_boxes(page_no: int, lc: LineCandidates) -> list[tuple[tuple, object]]:
    """한 쪽의 나란한 상자 표. 뭉친 칸은 다른 선 격자와 같은 조건으로 나눈다."""
    ws = lc.words.get(page_no) or []
    found = side_by_side_boxes([c for c in lc.get(page_no) if c.source == "line"], ws)
    return [(box, (split_lumps(data, ws) if lc.splits else None) or data) for box, data in found]


def line_tables_on_page(page_no: int, lc: LineCandidates) -> list[tuple[tuple, object]]:
    """한 쪽의 선 묶음 → [(상자 l,t,r,b 왼쪽 위 원점, TableData)] — 겹치지 않게 큰 것부터.
    후보는 고르기 층과 같은 것이다 (LineCandidates). 묶음마다 엄격 격자 → 안 되면 늘려 만들기."""
    by_group: dict = {}
    for c in lc.get(page_no):
        by_group.setdefault(c.raw["group"], []).append(c)
    found = []
    for cands in by_group.values():
        for c in sorted(cands, key=lambda c: c.source != "line"):      # 엄격 격자 먼저
            data = c.get_data()
            # 한 행짜리는 글상자일 수 있어 뺀다. 위·아래가 모두 트인 표(쪽 넘김 중간 쪽)는 열끼리 글이 섞이지 않게 받는다
            if data is None or data.num_cols < 2 or (data.num_rows < 2 and not c.flags.get("open_ends")):
                continue
            if sum(1 for cell in data.table_cells if cell.text.strip()) < MIN_TABLE_CELLS:
                continue
            found.append((c.box, data.model_copy(deep=True)))
            break
    found += page_boxes(page_no, lc)
    found.sort(key=lambda x: -(x[0][2] - x[0][0]) * (x[0][3] - x[0][1]))
    kept: list = []
    for box, data in found:
        if all(inside(box, k[0]) < 0.5 and inside(k[0], box) < 0.5 for k in kept):
            kept.append((box, data))
    return kept


# ------------------------------------------------------------------ 그림으로 읽힌 표
def _number_table(data: TableData, words: list) -> bool:
    """(뭉친 칸을 나눠 보았을 때) 숫자 표인가 — 그래프·흐름도·글상자를 표로 만들지 않으려고."""
    d = split_stacked(data, words) or data
    filled = [c for c in d.table_cells if c.text.strip()]
    if d.num_rows < PIC_ROWS or d.num_cols < PIC_COLS or len(filled) < PIC_FILLED * d.num_rows * d.num_cols:
        return False
    return sum(all(VALUE.match(x) for x in c.text.split()) for c in filled) >= PIC_VALUES * len(filled)


def pictures_to_tables(doc: DoclingDocument, lc: LineCandidates) -> tuple[list[dict], list[TableItem]]:
    """본문 그림 중 같은 자리에 선 격자 숫자 표가 있는 것을 표로 바꾼다 → (기록, 새 표). 그림 글자 꺼내기보다 먼저 부른다.
    그림에 딸린 글자 중 표 밖 글자(제목·단위)는 본문 글자로 남긴다."""
    log, made, cache, boxes = [], [], {}, {}
    pics = [p for p, _ in doc.iterate_items() if isinstance(p, PictureItem) and len(p.prov) == 1]
    for pic in pics:
        pg = pic.prov[0].page_no
        if not lc.get(pg):
            continue
        ws, pbox = lc.words[pg], item_box(doc, pic.prov[0])
        if pg not in cache:
            cache[pg] = line_tables_on_page(pg, lc)
            # 나란한 상자(단계도)는 숫자가 아니어도 표로 바꾼다: 그림으로 두면 상자 제목과 설명의 짝이 사라진다 (12-16)
            boxes[pg] = {b for b, _ in page_boxes(pg, lc)}
        hit = next((x for x in cache[pg] if inside(x[0], pbox) >= PIC_OVERLAP and inside(pbox, x[0]) >= PIC_OVERLAP), None)
        if hit is None or not (hit[0] in boxes[pg] or _number_table(hit[1], ws)):
            continue
        box, data = hit
        taken = [t for t, _ in doc.iterate_items() if isinstance(t, TableItem) and any(p.page_no == pg for p in t.prov)]
        if any(inside(item_box(doc, p), box) > 0.1 for t in taken for p in t.prov if p.page_no == pg):
            continue                                         # 이미 표가 있는 자리
        table = apply.insert_table(doc, pg, box, data.model_copy(deep=True), pic)
        kids = [k.resolve(doc) for k in pic.children]
        for k in kids:
            if isinstance(k, TextItem) and k.prov and k.text.strip() and inside(item_box(doc, k.prov[0]), box) < 0.5:
                below = item_box(doc, k.prov[0])[1] >= box[3]
                doc.insert_text(sibling=table, label=k.label, text=k.text, orig=k.orig, prov=k.prov[0], after=below)
        apply.remove_items(doc, kids + [pic])
        apply.drop_duplicates(doc, table, pg, box)
        cache[pg].remove(hit)
        made.append(table)
        log.append({"page": pg, "size": f"{data.num_rows}x{data.num_cols}"})
    return log, made
