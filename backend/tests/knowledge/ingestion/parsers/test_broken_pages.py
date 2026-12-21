"""글자층이 깨진 쪽 (router 판정 + pdf/broken_pages.py + pipeline, 12-21).

진짜 깨진 쪽만 그림 쪽으로 바꿔 스캔처럼 읽고, 수식 기호만 특수 코드인 쪽은 건드리지 않는다."""
import pypdfium2 as pdfium
import pytest

from knowledge.ingestion import router as R
from knowledge.ingestion.parsers import pipeline as P
from knowledge.ingestion.parsers.pdf import light_read as lr
from knowledge.ingestion.parsers.pdf.broken_pages import pages_to_pictures
from knowledge.ingestion.parsers.pdf.pdf_lines import read_pdf_words


def _pdf(texts: list[str], rotate: dict | None = None) -> bytes:
    """쪽마다 영문 한 줄이 있는 PDF (600×800). rotate: {쪽: 각도}"""
    n = len(texts)
    objs = ["<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Count {n} /Kids [{' '.join(f'{4 + 2 * i} 0 R' for i in range(n))}] >>",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, t in enumerate(texts):
        body = f"BT /F1 24 Tf 60 700 Td ({t}) Tj ET"
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Rotate {(rotate or {}).get(i + 1, 0)} "
                    f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>")
        objs.append(f"<< /Length {len(body)} >>\nstream\n{body}\nendstream")
    out, at = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        at.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{a:010d} 00000 n \n".encode() for a in at)
    return out + f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()


# ------------------------------------------------------------------ 라우터 판정
BODY = "목표 코호트의 완결 출산율을 시계열 모형으로 예측한다. 고위와 저위는 신뢰 구간으로 설정한다."
FORMULA = "".join(chr(0xE000 + i) for i in (0xEA, 0x44, 0xFC, 0x45, 0x47, 0x6D, 0xE6, 0x87, 0x34, 0x54))


def test_formula_symbols_are_not_broken():
    """본문은 멀쩡하고 한글 수식 기호만 특수 코드 → 깨진 쪽이 아니다."""
    assert R.classify_pdf_page([BODY, FORMULA], 0, 0.0) == "ok"


def test_mostly_private_codes_is_still_broken():
    """본문까지 같은 코드로 밀렸으면(절반 이상) 깨진 쪽이다. U+FFFD 는 적어도 그대로 잡는다."""
    assert R.classify_pdf_page([FORMULA * 6, "제목 한 줄"], 0, 0.0) == "broken"
    assert R.classify_pdf_page([BODY, FORMULA, "\ufffd" * 10], 0, 0.0) == "broken"


# ------------------------------------------------------------------ 그림 쪽으로 바꾸기
def test_only_given_pages_become_pictures():
    raw = _pdf(["first page", "second page", "third page"])
    assert pages_to_pictures(raw, []) is raw
    out = pages_to_pictures(raw, [2])
    words = read_pdf_words(out)
    assert not words.get(2)                                      # 낱말 없음 = 스캔 쪽
    assert [w[0] for w in words[1]] == ["first", "page"] and [w[0] for w in words[3]] == ["third", "page"]
    before, after = (pdfium.PdfDocument(x)[1].render(scale=1, grayscale=True).to_numpy() for x in (raw, out))
    assert before.shape == after.shape and (before < 128).any()
    assert abs(before.astype(int) - after.astype(int)).mean() < 1.0    # 보이는 모습은 같다


@pytest.mark.parametrize("angle", [90, 180, 270])
def test_rotated_page_keeps_its_look(angle):
    raw = _pdf(["rotated"], rotate={1: angle})
    a, b = (pdfium.PdfDocument(x)[0].render(scale=1, grayscale=True).to_numpy() for x in (raw, pages_to_pictures(raw, [1])))
    assert a.shape == b.shape and abs(a.astype(int) - b.astype(int)).mean() < 1.0


# ------------------------------------------------------------------ 시간이 모자랄 때
def test_unread_broken_page_is_reported_missing(monkeypatch, tmp_path):
    """모델을 하나도 못 돌리면: 멀쩡한 쪽은 글자층으로 채우고, 깨진 쪽은 깨진 글자 대신 빠진 쪽으로 알린다."""
    monkeypatch.setattr(lr, "WHOLE_PAGES", 0)
    monkeypatch.setattr(lr, "COST", {"scan": 999.0, "rich": 999.0, "text": 999.0})
    f = tmp_path / "a.pdf"
    f.write_bytes(_pdf(["first page", "gx%q zzv", "third page"]))
    parser = P.DocParser(models_dir=tmp_path, timeout=60)
    monkeypatch.setattr(parser, "_docling", lambda: None)
    monkeypatch.setattr(parser, "_postprocess", lambda *a, **k: {})
    res = parser._parse_pdf_planned(f, "a.pdf", {}, f.read_bytes(), "a.pdf", [2])
    assert res.status == "partial" and res.missing_pages == [2]
    assert res.log["page_plan"]["kinds"]["scan"] == 1 and res.log["page_plan"]["broken_pages"] == [2]
    assert "first page" in res.markdown and "third page" in res.markdown and "zzv" not in res.markdown
