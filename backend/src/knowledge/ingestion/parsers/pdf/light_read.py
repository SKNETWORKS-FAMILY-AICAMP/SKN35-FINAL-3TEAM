# -*- coding: utf-8 -*-
"""가벼운 읽기·쪽 계획: 모델 없이 PDF 글자층으로 쪽을 채우고, 모델 시간을 어느 쪽에 쓸지 정한다 (2026-12-15, B안).

왜
  Docling 은 제한 시간이 지나면 남은 쪽을 통째로 버린다 (v7 생명표: 40쪽 중 34~40쪽 없음). 시간이 지난 뒤 읽힌 쪽은
  읽기 순서 보정도 건너뛴다. kordoc 은 모델 없이 글자층만 읽어 긴 문서도 금방 끝낸다 — 대신 스캔·선 없는 표·그림 글자에 약하다.
  → 두 방식을 섞는다: 모든 쪽을 글자층으로 먼저 채울 수 있게 해 두고, 모델은 시간이 허락하는 만큼 '모델이 이득이 큰 쪽'부터 돌린다.

흐름 (pipeline._parse_pdf_planned 가 쓴다)
  classify_pages   쪽 종류: scan(글자층 없음) / rich(표·그림 선이 많음) / text(글만)
  estimate_seconds 종류별 쪽당 예상 시간의 합
  read_whole       짧은 문서(WHOLE_PAGES 쪽 이하)거나 예상 시간이 제한 시간 안이면 한 번에, 아니면 쪽 묶음으로
  plan_runs        모델 돌릴 순서: scan → rich → text, 같은 종류 안에서는 이어진 쪽을 최대 RUN_PAGES 쪽씩 묶는다
  pad_pages        묶음 문서들을 쪽 번호 그대로 잇기 위해(DoclingDocument.concatenate 는 앞 문서 마지막 쪽 다음부터 번호를 붙인다)
                   묶음 사이 빈 쪽을 앞 묶음에 빈 쪽으로 넣어 둔다
  fill_light       모델이 읽지 못한 쪽(글자층 있음)을 채운다:
                   ① 선 표: 그려진 선 묶음마다 선 격자 표를 만든다 (line_tables — 엄격 격자, 안 되면 늘려 만들기, 트인 변은 가상 테두리).
                      12-15 첫 실험에서 표를 뒤 후처리(arbiter)에 맡겼더니 통계표가 거의 표가 되지 않았다 — arbiter 가 새 표를
                      넣는 것은 한컴 칸 클립·체크박스 서식표뿐이라서. 표 글자가 문단으로 쏟아져 읽기 순서가 0.80 → 0.20.
                   ② 표 밖 낱말 → 문단. 표와 문단을 위→아래 순서로 본문에 넣는다.
"""
from __future__ import annotations

from statistics import median

from docling_core.types.doc import ContentLayer, CoordOrigin, DocItemLabel, DoclingDocument, Size

from knowledge.ingestion.parsers.pdf.apply import _prov, inside
from knowledge.ingestion.parsers.pdf.words import word_lines

# 쪽당 예상 모델 시간(초, CPU). v7·12-15 재실험 관찰값: 글만 있는 쪽 ~10, 스캔(OCR) ~20, 큰 통계표 쪽 ~30 (생명표 1,001초/33쪽).
COST = {"scan": 20.0, "rich": 30.0, "text": 10.0}
COST_BASE = 30.0          # 문서당 고정 비용 (첫 변환 준비 등)
WHOLE_PAGES = 20          # 이 쪽수 이하면 예상 시간과 상관없이 한 번에 읽는다. COST 는 큰 통계표 기준이라 짧은 보도자료에는 크게 잡힌다
                          # (예상 330초 → 실제 44초). 나눠 읽으면 제목 단계가 어긋날 수 있다 (12-15: 붙임1~3은 2단계, 붙임4만 3단계)
RUN_PAGES = 5             # 모델 묶음 하나의 최대 쪽 수 — 묶음 사이에서만 멈추므로 작을수록 시간을 촘촘히 쓰고, 클수록 호출이 적다
RICH_H, RICH_V = 6, 3     # 가로선·세로선이 이만큼 있으면 표·도형이 있는 쪽으로 본다
PRIORITY = ("scan", "rich", "text")
EDGE_BAND = 0.06          # 쪽 위·아래 이 비율 안의 짧은 줄 = 머리말·꼬리말 후보
EDGE_MAX_CHARS = 40
PARA_GAP = 0.8            # 줄 사이 빈칸이 줄 높이 중앙값의 이 배수를 넘으면 새 문단
MIN_TABLE_CELLS = 2       # 글자 든 칸이 이보다 적은 선 격자는 표로 보지 않는다 (글 상자·밑줄 묶음)


# ------------------------------------------------------------------ 쪽 계획
def classify_pages(n_pages: int, words: dict | None, lines: dict | None) -> dict[int, str]:
    """쪽 번호(1부터) → scan / rich / text."""
    kinds = {}
    for p in range(1, n_pages + 1):
        if not (words or {}).get(p):
            kinds[p] = "scan"
            continue
        pl = (lines or {}).get(p)
        nh, nv = (len(pl.h), len(pl.v)) if pl is not None else (0, 0)
        kinds[p] = "rich" if nh >= RICH_H and nv >= RICH_V else "text"
    return kinds


def estimate_seconds(kinds: dict[int, str]) -> float:
    return COST_BASE + sum(COST[k] for k in kinds.values())


def read_whole(kinds: dict[int, str], limit: float) -> bool:
    """한 번에 읽을까 — 짧은 문서이거나 예상 시간이 제한 시간 안. 시간이 모자라 빠진 쪽은 어느 쪽이든 글자층으로 채운다."""
    return len(kinds) <= WHOLE_PAGES or estimate_seconds(kinds) <= limit


def plan_runs(kinds: dict[int, str]) -> list[tuple[int, int]]:
    """모델 묶음 (첫 쪽, 끝 쪽)을 돌릴 순서대로. 종류 순서 scan → rich → text, 종류 안에서는 앞쪽부터 이어진 쪽끼리."""
    runs = []
    for kind in PRIORITY:
        pages = sorted(p for p, k in kinds.items() if k == kind)
        start = prev = None
        for p in pages:
            if start is not None and p == prev + 1 and p - start < RUN_PAGES:
                prev = p
                continue
            if start is not None:
                runs.append((start, prev))
            start = prev = p
        if start is not None:
            runs.append((start, prev))
    return runs


def page_sizes(raw: bytes) -> dict[int, tuple[float, float]]:
    """쪽 번호 → (너비, 높이) pt (pypdfium2)."""
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(raw)
    try:
        return {i + 1: tuple(pdf[i].get_size()) for i in range(len(pdf))}
    finally:
        pdf.close()


def pad_pages(doc: DoclingDocument, first: int, last: int, sizes: dict) -> None:
    """doc 에 first~last 쪽 중 없는 쪽을 빈 쪽으로 넣는다 (쪽 번호를 그대로 이어 붙이려고)."""
    for p in range(first, last + 1):
        if p not in doc.pages and p in sizes:
            w, h = sizes[p]
            doc.add_page(page_no=p, size=Size(width=w, height=h))


# ------------------------------------------------------------------ 가벼운 읽기
def line_tables_on_page(page_no: int, pl, ws: list) -> list[tuple[tuple, object]]:
    """한 쪽의 선 묶음 → [(상자 l,t,r,b 왼쪽 위 원점, TableData)] — 겹치지 않게 큰 것부터.
    후보는 arbiter 와 같은 line_candidates (가상 테두리 포함). 묶음마다 엄격 격자 → 안 되면 늘려 만들기."""
    from knowledge.ingestion.parsers.pdf.line_tables import line_candidates
    if pl is None or not ws:
        return []
    by_group: dict = {}
    for c in line_candidates(page_no, pl, ws, virtual=True):
        by_group.setdefault(c.raw["group"], []).append(c)
    found = []
    for cands in by_group.values():
        for c in sorted(cands, key=lambda c: c.source != "line"):      # 엄격 격자 먼저
            data = c.get_data()
            if data is None or data.num_rows < 2 or data.num_cols < 2:
                continue
            if sum(1 for cell in data.table_cells if cell.text.strip()) < MIN_TABLE_CELLS:
                continue
            found.append((c.box, data))
            break
    found.sort(key=lambda x: -(x[0][2] - x[0][0]) * (x[0][3] - x[0][1]))
    kept: list = []
    for box, data in found:
        if all(inside(box, k[0]) < 0.5 and inside(k[0], box) < 0.5 for k in kept):
            kept.append((box, data))
    return kept


def paragraphs(words: list, height: float, headings=None) -> list[tuple[str, tuple, DocItemLabel]]:
    """한 쪽 낱말 [(글자, l, t, r, b)] → [(글, 상자 l,t,r,b, 종류)] 위→아래.
    줄 = 세로로 겹치는 낱말 (words.word_lines, 표 칸 글자와 같은 방법). 문단 = 줄 사이 빈칸이 작으면 잇는다.
    쪽 위·아래 띠 안의 짧은 줄은 머리말·꼬리말(쪽 번호 등). headings(줄 목록) → 줄마다 제목인가 (light_headings) —
    제목 줄은 앞뒤 문단과 잇지 않고 따로 낸다."""
    lines = []
    for ln in word_lines(words):
        box = (min(w[1] for w in ln), min(w[2] for w in ln), max(w[3] for w in ln), max(w[4] for w in ln))
        lines.append((" ".join(w[0] for w in ln), box))
    if not lines:
        return []
    lh = median(b[3] - b[1] for _, b in lines) or 10.0
    out: list[tuple[str, tuple, DocItemLabel]] = []
    cur_text, cur_box = None, None
    is_head = headings(lines) if headings else [False] * len(lines)
    for (text, box), head in zip(lines, is_head):
        if len(text) <= EDGE_MAX_CHARS and (box[3] <= height * EDGE_BAND or box[1] >= height * (1 - EDGE_BAND)):
            if cur_text is not None:
                out.append((cur_text, cur_box, DocItemLabel.TEXT))
                cur_text = None
            out.append((text, box, DocItemLabel.PAGE_HEADER if box[3] <= height * EDGE_BAND else DocItemLabel.PAGE_FOOTER))
            continue
        if head:
            if cur_text is not None:
                out.append((cur_text, cur_box, DocItemLabel.TEXT))
                cur_text = None
            out.append((text, box, DocItemLabel.SECTION_HEADER))
            continue
        if cur_text is not None and box[1] - cur_box[3] <= PARA_GAP * lh:
            cur_text += " " + text
            cur_box = (min(cur_box[0], box[0]), cur_box[1], max(cur_box[2], box[2]), max(cur_box[3], box[3]))
            continue
        if cur_text is not None:
            out.append((cur_text, cur_box, DocItemLabel.TEXT))
        cur_text, cur_box = text, box
    if cur_text is not None:
        out.append((cur_text, cur_box, DocItemLabel.TEXT))
    return out


def _first_item_after(doc: DoclingDocument, page_no: int):
    """본문 바로 아래 항목 중 page_no 보다 뒤 쪽에서 시작하는 첫 항목 (그 앞에 끼워 넣는다). 없으면 None (끝에 붙임)."""
    for ref in doc.body.children:
        it = ref.resolve(doc)
        prov = getattr(it, "prov", None)
        if not prov:                                   # 묶음(목록 등): 첫 자식의 쪽
            for ch in getattr(it, "children", []) or []:
                c = ch.resolve(doc)
                if getattr(c, "prov", None):
                    prov = c.prov
                    break
        if prov and prov[0].page_no > page_no:
            return it
    return None


def fill_light(doc: DoclingDocument, pages: list[int], words: dict, sizes: dict, lines: dict | None = None, learner=None):
    """pages 쪽(글자층 있음)에 선 표와 글자층 문단을 본문 순서에 맞춰 넣는다 → ({쪽: 넣은 항목 수}, [넣은 표 객체]).
    learner(light_headings.HeadingLearner)가 있으면 제목 줄을 제목 항목으로 넣는다 (단계는 뒤에서 문서 전체로 정한다).
    위치 원점은 Docling 본문과 같은 왼쪽 아래(BOTTOMLEFT)."""
    added, tables = {}, []
    for p in sorted(pages):
        ws = words.get(p) or []
        if not ws or p not in sizes:
            continue
        pad_pages(doc, p, p, sizes)
        H = doc.pages[p].size.height
        sib = _first_item_after(doc, p)
        tbls = line_tables_on_page(p, (lines or {}).get(p), ws)

        def in_table(w):
            cx, cy = (w[1] + w[3]) / 2, (w[2] + w[4]) / 2
            return any(b[0] <= cx <= b[2] and b[1] <= cy <= b[3] for b, _ in tbls)

        blocks = [(box[1], "text", (text, box, label)) for text, box, label in paragraphs(
            [w for w in ws if not in_table(w)], H, (lambda lns, p=p: learner.page_headings(p, lns)) if learner else None)]
        blocks += [(box[1], "table", (box, data)) for box, data in tbls]
        n = 0
        for _, kind, val in sorted(blocks, key=lambda b: b[0]):
            if kind == "table":
                box, data = val
                prov = _prov(doc, p, box, CoordOrigin.BOTTOMLEFT)
                t = (doc.insert_table(sibling=sib, data=data, prov=prov, after=False) if sib is not None
                     else doc.add_table(data=data, prov=prov))
                tables.append(t)
            else:
                text, box, label = val
                prov = _prov(doc, p, box, CoordOrigin.BOTTOMLEFT)
                layer = ContentLayer.FURNITURE if label in (DocItemLabel.PAGE_HEADER, DocItemLabel.PAGE_FOOTER) else None
                if sib is not None:
                    doc.insert_text(sibling=sib, label=label, text=text, orig=text, prov=prov, content_layer=layer, after=False)
                else:
                    doc.add_text(label=label, text=text, orig=text, prov=prov, content_layer=layer)
            n += 1
        added[p] = n
    return added, tables
