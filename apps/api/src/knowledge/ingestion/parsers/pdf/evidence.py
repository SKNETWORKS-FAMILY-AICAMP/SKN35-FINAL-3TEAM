# -*- coding: utf-8 -*-
"""읽기 층: PDF·이미지 원본에서 후처리가 쓰는 근거를 한 번에 읽는다 (설계: 파서 구조 정리 1단계, 2026-12-01).

왜
  예전에는 근거 읽기가 흩어져 있었다 — _postprocess 맨 앞(선·낱말·따옴표 글자), 중간(한컴 PDF 여부),
  clip_tables_for_pdf 안(칸 클립 그래픽). 뒤 단계(후보 → 고르기 → 반영)가 같은 근거를 같은 방법으로 보게 하려고
  읽기를 여기 한 곳에 모은다. 이 층은 DoclingDocument 를 고치지 않는다.

근거
  lines    {쪽: PageLines}  글자층 선. 글자층 선이 없는 쪽(스캔)은 그림에서 찾은 선 (image_lines.read_lines)
  words    {쪽: [(글자, l, t, r, b)]}  글자층 낱말, 왼쪽 위 원점 — 따옴표·원문자·한컴 기호를 바로잡은 것 (text_fidelity)
  quotes   {쪽: [...]}  pdfium 글자 상자의 원본 글자 — 문서 글자 바로잡기(fix_doc)에 다시 쓴다
  hancom   한컴 PDF 인가 (만든 프로그램 메타데이터) — 칸 클립·선 격자 설정이 갈린다
  graphics {쪽: PageGraphics}  칸 클립·획·채움 (pypdf) — 처음 쓸 때 한 번만 읽는다
이미지 파일은 근거가 없다(모두 None) — 스캔 다시 읽기만 탄다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class DocEvidence:
    fmt: str
    path: Path
    raw: bytes
    lines: dict | None = None
    words: dict | None = None
    quotes: dict | None = None
    tflog: object | None = None          # text_fidelity.FidelityLog — 낱말 바로잡기 기록 (문서 바로잡기가 이어 쓴다)
    hancom: bool = False
    _graphics: dict | None = field(default=None, repr=False)

    def graphics(self) -> dict:
        """칸 클립·획·채움 (처음 부를 때 읽고 기억한다)."""
        if self._graphics is None:
            from knowledge.ingestion.parsers.pdf.pdf_graphics import read_page_graphics
            self._graphics = read_page_graphics(self.path)
        return self._graphics

    def scan_pages(self, doc) -> set[int]:
        """글자층 낱말이 없는 쪽 (스캔). 이미지 파일·근거 없음이면 빈 집합."""
        if self.words is None:
            return set()
        return {p for p in doc.pages if not self.words.get(p)}


def _is_hancom(path: Path) -> bool:
    """만든 프로그램 메타데이터로 한컴 PDF 인지. 못 읽으면 아니라고 본다 (예전 동작: relaxed=True)."""
    from knowledge.ingestion.parsers.pdf.clip_tables import is_hancom_pdf
    try:
        from pypdf import PdfReader
        meta = PdfReader(str(path)).metadata or {}
        return is_hancom_pdf(" | ".join(str(meta.get(k) or "") for k in ("/Producer", "/Creator")))
    except Exception:
        return False


def read_evidence(path: Path, raw: bytes, fmt: str) -> DocEvidence:
    """원본 → DocEvidence. PDF 만 근거를 읽는다 (이미지는 빈 근거)."""
    ev = DocEvidence(fmt=fmt, path=path, raw=raw)
    if fmt != "pdf":
        return ev
    from knowledge.ingestion.parsers.pdf.image_lines import read_lines
    from knowledge.ingestion.parsers.pdf.pdf_lines import read_pdf_words
    from knowledge.ingestion.parsers.pdf.text_fidelity import FidelityLog, fix_words, read_quote_chars

    ev.lines = read_lines(raw)
    words = read_pdf_words(raw)
    ev.quotes = read_quote_chars(raw)
    ev.tflog = FidelityLog()
    ev.words = fix_words(words, ev.quotes, ev.tflog)   # 표 칸 글자가 낱말에서 오므로 낱말부터 바로잡는다
    ev.hancom = _is_hancom(path)
    return ev
