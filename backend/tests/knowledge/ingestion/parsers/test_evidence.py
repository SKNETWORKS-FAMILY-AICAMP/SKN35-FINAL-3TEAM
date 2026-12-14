# -*- coding: utf-8 -*-
"""읽기 층(parsers/pdf/evidence.py) — 이미지는 빈 근거, 스캔 쪽 찾기."""
from pathlib import Path

from docling_core.types.doc import DoclingDocument, Size

from knowledge.ingestion.parsers.pdf.evidence import DocEvidence, read_evidence


def test_image_has_no_evidence():
    ev = read_evidence(Path("x.png"), b"", "image")
    assert ev.lines is None and ev.words is None and ev.quotes is None and ev.hancom is False


def test_scan_pages_are_pages_without_words():
    d = DoclingDocument(name="t")
    for p in (1, 2, 3):
        d.add_page(page_no=p, size=Size(width=600, height=800))
    ev = DocEvidence(fmt="pdf", path=Path("x.pdf"), raw=b"", words={1: [("가", 0, 0, 1, 1)], 2: [], 3: []})
    assert ev.scan_pages(d) == {2, 3}
    assert DocEvidence(fmt="image", path=Path("x.png"), raw=b"").scan_pages(d) == set()


def test_graphics_read_once(monkeypatch):
    calls = []
    import knowledge.ingestion.parsers.pdf.pdf_graphics as G
    monkeypatch.setattr(G, "read_page_graphics", lambda p: calls.append(p) or {1: "g"})
    ev = DocEvidence(fmt="pdf", path=Path("x.pdf"), raw=b"")
    assert ev.graphics() == {1: "g"} and ev.graphics() == {1: "g"} and len(calls) == 1


def test_split_underlines_keeps_borders():
    """글자 밑줄(글자 바로 아래, 글자 폭 안)은 빼고 칸 구분선·테두리(글자보다 넓음, 글자와 떨어짐)는 남긴다."""
    from knowledge.ingestion.parsers.pdf.pdf_lines import PageLines, split_underlines
    words = [("현행", 160, 70, 200, 75.5), ("개정", 400, 70, 450, 75.5),          # 머리 행 — 아래 구분선과 6.9pt
             ("제14조제2항", 214.6, 313, 296.9, 324.5),                           # 밑줄 0.1pt 위
             ("결정하는", 325.3, 768, 442.3, 777.7)]                              # 표 아래 테두리 1.2pt 위
    pl = PageLines(height=842, h=[(82.4, 57.9, 538.3), (324.6, 214.4, 296.7), (778.9, 57.9, 538.3)],
                   v=[(58.0, 58.1, 778.9), (538.0, 58.1, 778.9)])
    kept, under = split_underlines(pl, words)
    assert under == [(324.6, 214.4, 296.7)]
    assert kept.h == [(82.4, 57.9, 538.3), (778.9, 57.9, 538.3)] and kept.v == pl.v
    assert split_underlines(pl, []) == (pl, [])                                   # 낱말 없는 쪽(스캔)은 그대로
