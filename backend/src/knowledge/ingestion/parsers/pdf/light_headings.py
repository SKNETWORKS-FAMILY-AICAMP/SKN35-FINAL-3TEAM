# -*- coding: utf-8 -*-
"""글자층 쪽의 제목 찾기 + 나눠 읽은 문서의 제목 단계 맞추기 (2026-12-15).

왜
  긴 문서는 일부 쪽을 모델 없이 글자층으로 채운다(light_read). 글자층 문단에는 제목 표시가 없고, 묶음으로 나눠 읽은 쪽은
  제목 단계가 묶음마다 따로 정해진다 → 청크의 제목 경로가 빠지거나 어긋난다.
  장래인구추계(99쪽): 제목 150개 중 57~99개만 남고, 남은 것도 단계가 22~29개만 맞았다.

방법
  글자 모양   docling-parse 로 모든 쪽의 글줄(글꼴 이름·높이)과 북마크를 읽는다 (99쪽 15초). Docling 제목 단계 모델이 쓰는 것과 같은 정보다.
  제목 찾기   규칙을 정해 두지 않고 같은 문서에서 배운다: 모델이 읽은 쪽에서 글줄마다 (글꼴, 크기, 머리 기호)를 세고,
              그 모양이 제목인 비율이 MIN_SHARE 이상이면 글자층 쪽의 같은 모양 짧은 줄도 제목으로 본다.
              배우지 못한 모양은 일반 규칙: 홀로 선 짧은 줄이고, 본문보다 크거나 제목에만 쓰는 머리(Ⅰ. 붙임1 <…>)일 때만.
              v7 이 아닌 문서 22개로 정했다 (5쪽씩 번갈아 모델 쪽·글자층 쪽인 척, 모델 제목과 비교): 정밀도 0.65, 재현율 0.45.
              '틀림'에는 모델이 놓친 진짜 제목도 들어 있다.
  단계 맞추기 Docling HeadingHierarchyModel 을 문서 전체에 다시 돌린다 — 글자 모양·북마크를 같이 넘겨야 한 번에 읽은 것과 같은 단계가 나온다.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from io import BytesIO
from math import log
from statistics import median

from docling_core.types.doc import DocItemLabel, DoclingDocument, TableItem

from knowledge.ingestion.parsers.pdf.words import word_lines

MIN_SHARE = 0.6           # 모델 쪽에서 이 모양의 줄 중 제목인 비율이 이 이상이어야 제목
MIN_COUNT = 2             # 모델 쪽에 이 모양의 제목이 이만큼은 있어야 배운다
MAX_CHARS = 80            # 제목 한 줄의 최대 글자 수 (공백 뺌)
MIN_SEEN = 2              # 모델 쪽에서 이만큼 나온 모양이면 배운 결과를 따르고, 그보다 드물면 일반 규칙을 쓴다
RULE_CHARS = 45           # 일반 규칙으로 제목이 될 수 있는 최대 글자 수 (공백 뺌)
BIG = 2                   # 본문보다 이만큼(크기 묶음 수) 크면 제목 크기
FULL = 0.08               # 줄 오른쪽 끝이 글 영역 너비의 이 비율 안까지 오면 꽉 찬 줄
JOIN_GAP = 0.9            # 앞줄과의 빈칸이 줄 높이의 이 배수 이하면 이어진 줄
SIZE_STEP = 0.08          # 크기 차이를 이 비율 단위로 묶는다 (글자 높이는 같은 글꼴에서도 조금씩 다르게 재진다)

_MARKS = (("box", r"[□■▣◇◆▢☐]"), ("circle", r"[○ㅇ◦●•ᄋ❍‣▪➊-➓✔]"), ("dash", r"[-–―·]"), ("note", r"[*※]"), ("bracket", r"[<〈《【\[「『(]"),
          ("attach", r"(붙임|참고|별첨|별표|부록)"), ("article", r"제\s*\d+\s*[편장절관조]"), ("dotted", r"\d+\.\d"), ("num", r"\d+\s*[.)]"),
          ("roman", r"[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]"), ("korean", r"[가-하]\s*[.)]"), ("circled", r"[①-⑳]"), ("digit", r"\d"))
_MARKS = tuple((n, re.compile(p)) for n, p in _MARKS)


# 제목에만 쓰는 머리: Ⅰ. / 붙임1 / 제1장 / 1. (짧은 줄) / <…> 로 통째로 묶인 줄
_STRONG = re.compile(r"(?:[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]|(?:붙임|참고|별첨|별표|부록)\s*\d*\b|제\s*\d+\s*[편장절관]|\d{1,2}\s*\.\s*[^\d\s]|[<〈《【\[][^<>]*[>〉》】\]]$)")
_SENTENCE_END = re.compile(r"(?:다|[세어아해에예]요|음|함|임|됨|것)\s*[.。]?$|[,;:]$|\d+\s*부\s*\.|끝\s*\.$|^[\[<〈]?\s*(?:표|그림)\s*\d")


def mark_of(text: str) -> str:
    """줄 머리 기호의 종류."""
    s = text.strip()
    return next((n for n, p in _MARKS if p.match(s)), "none")


@dataclass
class PageStyles:
    """모든 쪽의 글줄 모양과 북마크."""
    pages: dict = field(default_factory=dict)       # {쪽: SegmentedPdfPage}
    outline: list | None = None
    cells: dict = field(default_factory=dict)       # {쪽: [(l, t, r, b, 글꼴, 높이, 글자 수)]} 왼쪽 위 원점
    body: float = 1.0                               # 글줄 높이의 중앙값 (글자 수 가중)


def read_styles(raw: bytes) -> PageStyles:
    from docling.backend.docling_parse_backend import _make_docling_parse_page_content_config
    from docling.utils.pdf_outline import extract_outline_from_docling_parse
    from docling_parse.pdf_parser import DoclingPdfParser

    pdf = DoclingPdfParser().load(BytesIO(raw), content_config=_make_docling_parse_page_content_config(
        create_words=False, create_textlines=True, compute_shapes=False))
    st, sizes = PageStyles(), []
    try:
        ann = pdf.get_annotations()
        st.outline = extract_outline_from_docling_parse(ann.table_of_contents if ann else None)
        for no, page in pdf.iterate_pages():
            st.pages[no] = page
            out = []
            for c in page.textline_cells:
                n = len("".join((c.text or "").split()))
                if n:
                    b = c.rect.to_bounding_box().to_top_left_origin(page.dimension.height)
                    out.append((b.l, b.t, b.r, b.b, getattr(c, "font_name", "") or "", c.rect.height, n))
                    sizes += [c.rect.height] * n
            st.cells[no] = out
    finally:
        pdf.unload()
    st.body = median(sizes) if sizes else 1.0
    return st


def _style(st: PageStyles, page: int, box) -> tuple | None:
    """줄 상자에 걸친 글줄들의 (대표 글꼴, 크기 묶음). 겹치는 글줄이 없으면 None."""
    fonts, hs = Counter(), []
    for l, t, r, b, font, h, n in st.cells.get(page) or []:
        cy = (t + b) / 2
        if box[1] <= cy <= box[3] and min(r, box[2]) - max(l, box[0]) > 0:
            fonts[font] += n
            hs.append(h)
    if not hs:
        return None
    return fonts.most_common(1)[0][0], round(log(max(median(hs), 0.1) / st.body) / log(1 + SIZE_STEP))


def _line(ln) -> tuple[str, tuple]:
    return " ".join(w[0] for w in ln), (min(w[1] for w in ln), min(w[2] for w in ln), max(w[3] for w in ln), max(w[4] for w in ln))


class HeadingLearner:
    """모델이 읽은 쪽에서 제목 모양을 배워 글자층 줄이 제목인지 답한다."""

    def __init__(self, doc: DoclingDocument, model_pages, words: dict, styles: PageStyles):
        self.styles = styles
        heads, tables = defaultdict(list), defaultdict(list)
        for it, _ in doc.iterate_items():
            kind = (heads if it.label in (DocItemLabel.SECTION_HEADER, DocItemLabel.TITLE) else
                    tables if isinstance(it, TableItem) else None)
            for p in (it.prov if kind is not None else []):
                b = p.bbox.to_top_left_origin(doc.pages[p.page_no].size.height)
                kind[p.page_no].append((b.l, b.t, b.r, b.b))
        yes, total, body = Counter(), Counter(), Counter()
        for pg in model_pages:
            for ln in word_lines(words.get(pg) or []):
                text, box = _line(ln)
                cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2

                def hit(bs):
                    return any(b[0] - 2 <= cx <= b[2] + 2 and b[1] - 2 <= cy <= b[3] + 2 for b in bs)

                if hit(tables[pg]):
                    continue
                key = self._key(pg, text, box)
                if key is not None:
                    total[key] += 1
                    if hit(heads[pg]):
                        yes[key] += 1
                    else:
                        body[key[1]] += len(text)
        self.yes, self.total = yes, total
        self.body = body.most_common(1)[0][0] if body else 0      # 표 밖 본문에서 가장 많은 글자 크기

    def _key(self, page, text, box):
        s = _style(self.styles, page, box)
        return None if s is None else (*s, mark_of(text))

    def page_headings(self, page: int, lines: list[tuple[str, tuple]]) -> list[bool]:
        """한 쪽의 (표 밖) 줄 [(글, 상자)] 위→아래 → 줄마다 제목인가. 앞뒤 줄을 봐야 해서 쪽 단위로 답한다."""
        if not lines:
            return []
        right = max(b[2] for _, b in lines)
        left = min(b[0] for _, b in lines)
        full = [b[2] >= right - FULL * (right - left) for _, b in lines]      # 오른쪽 끝까지 찬 줄 = 다음 줄로 이어지는 본문
        out = []
        for i, (text, box) in enumerate(lines):
            goes_on = i > 0 and full[i - 1] and box[1] - lines[i - 1][1][3] <= JOIN_GAP * (box[3] - box[1]) and mark_of(text) == "none"
            out.append(self._is_heading(page, text, box, alone=not full[i] and not goes_on))
        return out

    def _is_heading(self, page: int, text: str, box, alone: bool) -> bool:
        s = "".join(text.split())
        if not 2 <= len(s) <= MAX_CHARS or not any(c.isalpha() for c in s):
            return False
        key = self._key(page, text, box)
        if key is None:
            return False
        n = self.total[key]
        if n >= MIN_SEEN:                                        # 이 문서에서 배운 모양이면 배운 대로
            return self.yes[key] >= MIN_COUNT and self.yes[key] / n >= MIN_SHARE
        return alone and _looks_like_heading(text.strip(), s, key[1] - self.body, key[2])   # 처음 보거나 드문 모양이면 일반 규칙


def _looks_like_heading(text: str, s: str, size: int, mark: str) -> bool:
    """문서에서 배우지 못한 모양에 쓰는 일반 규칙: 홀로 선 짧은 줄이고, 문장 끝이 아니고, 본문보다 크거나 제목에만 쓰는 머리."""
    if len(s) > RULE_CHARS or size < 0 or mark in ("dash", "note", "circled", "circle") or _SENTENCE_END.search(text):
        return False
    return size >= BIG or bool(_STRONG.match(text))


def relevel(doc: DoclingDocument, options, styles: PageStyles | None) -> None:
    """제목 단계를 문서 전체로 다시 정한다 (북마크 → 번호 → 글자 모양)."""
    from docling.models.stages.heading_hierarchy.heading_hierarchy_model import HeadingHierarchyModel
    HeadingHierarchyModel(options).assign_heading_levels(doc, parsed_pages=styles.pages if styles else None,
                                                         outline=styles.outline if styles else None)
