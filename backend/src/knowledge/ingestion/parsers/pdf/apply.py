# -*- coding: utf-8 -*-
"""반영 층: 표 층에서 DoclingDocument 를 고치는 일을 한 곳에 모은다 (설계: 파서 구조 정리 3단계, 2026-12-01).

왜
  예전에는 표를 넣고·바꾸고·그 자리 문단을 지우고·표 밖 낱말을 되살리는 코드가 line_tables · rule_tables ·
  kordoc_tables(지금 clip_select) 등에 따로 있었다(표를 본문 순서에 넣는 _top_level 은 두 벌). 후보 층·고르기 층은 문서를
  읽기만 하고, 문서를 고치는 곳은 여기(와 쪽 넘김 합치기 table_merge)뿐이 되게 한다.
  이 단계는 '옮기기'만 한다 — 동작·기준값은 예전과 같다 (기준값은 부르는 쪽이 넘긴다).

  set_table               표 구조 바꾸기 (+ 자리 고치기)
  insert_table            표 새로 넣기 (그 자리 첫 글 항목 앞, 본문 순서)
  remove_items            항목 지우기
  drop_duplicates         새 표 자리 안 글·그림 중 글자가 이미 표에 든 것 지우기 (선 격자)
  drop_absorbed           주어진 글 항목 중 글자가 표에 든 것 지우기 (규칙선 표)
  restore_outside_words   예전 표 자리 안이었지만 새 표 밖인 낱말을 글로 되살리기 (선 격자)
"""
from __future__ import annotations

from collections import Counter

from docling_core.types.doc import (BoundingBox, CoordOrigin, DocItemLabel, DoclingDocument, PictureItem, ProvenanceItem,
                                    TableData, TableItem, TextItem)

from knowledge.ingestion.parsers.pdf.boxes import inside
from knowledge.ingestion.parsers.pdf.words import word_lines


# ------------------------------------------------------------------ 작은 도우미
def top_level(doc: DoclingDocument, it):
    """본문(body) 바로 아래 조상 — 표를 목록 묶음 안이 아니라 본문 순서에 넣으려고."""
    while it.parent is not None:
        par = it.parent.resolve(doc)
        if par is doc.body:
            return it
        it = par
    return it


def char_share(text: str, pool: Counter) -> float:
    """text 글자(공백 뺌) 중 pool 에 있는 비율."""
    c = Counter("".join(text.split()))
    n = sum(c.values())
    return sum((c & pool).values()) / n if n else 1.0


def _chars(text: str) -> Counter:
    return Counter("".join(text.split()))


def _prov(doc: DoclingDocument, page_no: int, box, like_origin) -> ProvenanceItem:
    """왼쪽 위 원점 box → 그 문서 항목들과 같은 원점의 쪽 위치."""
    H = doc.pages[page_no].size.height
    nb = BoundingBox(l=box[0], t=box[1], r=box[2], b=box[3], coord_origin=CoordOrigin.TOPLEFT)
    return ProvenanceItem(page_no=page_no, charspan=(0, 0), bbox=nb if like_origin == CoordOrigin.TOPLEFT else nb.to_bottom_left_origin(H))


# ------------------------------------------------------------------ 표 바꾸기·넣기·지우기
def set_table(doc: DoclingDocument, t: TableItem, data: TableData, box=None) -> None:
    """표 구조를 data 로 바꾼다. box(왼쪽 위 원점)를 주면 표 자리도 그 상자로 (뒤 단계 — 쪽 넘김 합치기·그림 글자 판단 —
    가 실제 표 자리를 쓰도록). 원점은 원래 표 위치의 원점을 따른다."""
    t.data = data
    if box is not None:
        p = t.prov[0]
        p.bbox = _prov(doc, p.page_no, box, p.bbox.coord_origin).bbox


def add_pages(t: TableItem, items: list) -> None:
    """뒤 쪽 조각(items: 흡수돼 지워질 표·문단)의 자리를 표 t 의 쪽 위치에 더한다 — 쪽마다 하나, 조각들을 감싼 상자.

    왜: 여러 쪽에 걸친 칸 클립 표로 바꾸면 뒤 쪽 조각은 지워지는데 위치를 옮기지 않아, 표가 첫 쪽에만 있는 것으로 남았다.
    출처 쪽이 틀리고, 쪽 넘김 합치기가 '이어진 쪽 아님'으로 다음 조각을 못 이었다 (v8 주택소유 59~61쪽, 2026-12-22)."""
    have = {p.page_no for p in t.prov}
    pages: dict[int, list] = {}
    for it in items:
        for p in it.prov:
            if p.page_no not in have:
                pages.setdefault(p.page_no, []).append(p)
    for pg in sorted(pages):
        ps = pages[pg]
        t.prov.append(ProvenanceItem(page_no=pg, charspan=(0, 0), bbox=BoundingBox.enclosing_bbox([p.bbox for p in ps])))


def insert_table(doc: DoclingDocument, page_no: int, box, data: TableData, first_item, after: bool = False) -> TableItem:
    """표를 그 자리 첫 글 항목(first_item) 앞(after=True 면 뒤), 본문 순서에 넣는다. 위치 원점은 그 항목을 따른다."""
    prov = _prov(doc, page_no, box, first_item.prov[0].bbox.coord_origin)
    return doc.insert_table(sibling=top_level(doc, first_item), data=data, prov=prov, after=after)


def remove_items(doc: DoclingDocument, items: list) -> None:
    """항목을 지운다. 같은 항목이 두 번 들어 있으면 한 번만 — Docling delete_items 는 두 번째에서 예외를 내고,
    그러면 문서 전체가 실패한다 (옛 시험셋 S2 Word PDF 2건: 표 두 개가 같은 글 항목을 흡수했다, 12-15)."""
    seen, once = set(), []
    for it in items:
        if it.self_ref not in seen:
            seen.add(it.self_ref)
            once.append(it)
    if once:
        doc.delete_items(node_items=once)


def drop_absorbed(doc: DoclingDocument, items: list, pool: Counter, dup_chars: float) -> list:
    """items 중 글자의 dup_chars 이상이 표 칸 글자(pool)에 있는 것을 지운다 → 지운 항목들 (규칙선 표)."""
    gone = [it for it in items if sum((_chars(it.text) & pool).values()) >= dup_chars * max(1, sum(_chars(it.text).values()))]
    remove_items(doc, gone)
    return gone


def drop_duplicates(doc: DoclingDocument, table: TableItem, page_no: int, box, dup_inside: float = 0.5,
                    dup_chars: float = 0.8) -> list[str]:
    """새 표 자리(box, 왼쪽 위 원점) 안의 본문 글자·그림 중 글자가 이미 표 칸에 있는 것을 지운다 (선 격자).

    왜: Docling이 표 일부(선 없는 정보 칸 등)를 그림·글자로 잡으면, 그 글자가 그림 글자 꺼내기(picture_text)로 본문에 나오고
    선 격자 표 안에도 들어가 두 번 나온다(시험셋 v2 기계설비 점검표: 정확도 0.894).
    지우는 조건: 상자의 dup_inside 이상이 표 자리 안 + 글자의 dup_chars 이상이 표 칸 글자에 있음.
    그림은 자식 글자까지 함께 지운다(자식 글자가 없거나 모두 표 글자일 때만)."""
    pool = Counter("".join("".join(c.text.split()) for c in table.data.table_cells))
    H = doc.pages[page_no].size.height
    gone, dropped = [], []
    for it, _ in doc.iterate_items():
        if it is table or not getattr(it, "prov", None) or it.prov[0].page_no != page_no:
            continue
        if not isinstance(it, (TextItem, PictureItem)):
            continue
        if isinstance(it.parent.resolve(doc), (TableItem, PictureItem)) if it.parent else False:
            continue                                          # 표·그림 안 자식은 부모와 함께 처리
        b = it.prov[0].bbox.to_top_left_origin(H)
        if inside((b.l, b.t, b.r, b.b), box) < dup_inside:
            continue
        if isinstance(it, PictureItem):
            kids = [c.resolve(doc) for c in it.children]
            text = " ".join(k.text for k in kids if isinstance(k, TextItem))
            # 글자 없는 그림은 진짜 그림이다(사진·그래프) — 지우지 않는다. 예전엔 빈 글자를 '모두 표 글자'로 보아 지웠다
            # (최종 비교 그림 채점에서 발견: v2 요양원 3쪽 사진이 선 격자 표와 겹쳐 사라짐)
            if not "".join(text.split()) or char_share(text, pool) < dup_chars:
                continue
            gone += kids + [it]
            dropped.append("그림")
        else:
            if char_share(it.text, pool) < dup_chars:
                continue
            gone.append(it)
            dropped.append(it.text[:20])
    remove_items(doc, gone)
    return dropped


def restore_outside_words(doc: DoclingDocument, table: TableItem, page_no: int, old_box, new_box, words) -> list[str]:
    """예전 Docling 표 자리 안이었지만 새 선 격자 밖인 낱말을 본문 글자로 되살린다 (표 위쪽은 표 앞, 아래쪽은 표 뒤).

    왜: Docling 표 상자가 표 아래 글자(서명란 등)까지 잡은 경우, 예전엔 그 글자가 표 칸에 들어 있었다.
    선 격자는 선 테두리 안 낱말만 칸에 넣으므로 그 글자가 아무 데도 안 나왔다(dev 붙임4: 보존율 0.995 → 0.961).
    다른 본문 글자 항목 자리와 겹치는 낱말은 이미 나온 글자로 보고 넣지 않는다."""
    H = doc.pages[page_no].size.height
    others = []
    for it, _ in doc.iterate_items():
        if it is not table and isinstance(it, TextItem) and getattr(it, "prov", None) and it.prov[0].page_no == page_no:
            b = it.prov[0].bbox.to_top_left_origin(H)
            others.append((b.l, b.t, b.r, b.b))

    def center_in(w, box):
        cx, cy = (w[1] + w[3]) / 2, (w[2] + w[4]) / 2
        return box[0] <= cx <= box[2] and box[1] <= cy <= box[3]

    out = [w for w in words if center_in(w, old_box) and not center_in(w, new_box)
           and not any(center_in(w, o) for o in others)]
    added = []
    for after, part in ((False, [w for w in out if (w[2] + w[4]) / 2 < new_box[1]]),
                        (True, [w for w in out if (w[2] + w[4]) / 2 > new_box[3]])):
        if not part:
            continue
        text = "\n".join(" ".join(w[0] for w in ln) for ln in word_lines(part))
        nb = BoundingBox(l=min(w[1] for w in part), t=min(w[2] for w in part), r=max(w[3] for w in part),
                         b=max(w[4] for w in part), coord_origin=CoordOrigin.TOPLEFT)
        prov = ProvenanceItem(page_no=page_no, charspan=(0, len(text)),
                              bbox=nb if table.prov[0].bbox.coord_origin == CoordOrigin.TOPLEFT else nb.to_bottom_left_origin(H))
        doc.insert_text(sibling=table, label=DocItemLabel.TEXT, text=text, prov=prov, after=after)
        added.append(text[:20])
    return added
