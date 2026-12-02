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
