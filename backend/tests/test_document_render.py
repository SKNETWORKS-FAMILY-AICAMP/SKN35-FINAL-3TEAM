"""내려받는 PDF·DOCX: 표가 표로 나오고, 한글 글꼴·제목·쪽 번호가 맞는지."""

from io import BytesIO

import pytest
from docx import Document
from docx.oxml.ns import qn
from pypdf import PdfReader

from app.services.document_render import DOCX_FONT, render_docx, render_pdf

REPORT = {"title": "점검 결과", "blocks": [
    {"type": "heading", "level": 1, "text": "점검 결과"},
    {"type": "field", "label": "작성", "value": "최전산"},
    {"type": "heading", "level": 2, "text": "장비"},
    {"type": "table", "columns": ["구분", "대수", "비고"], "rows": [["업무용 PC", "1,420", "윈도우 업데이트 미적용"], ["합계", "1,420", ""]]},
    {"type": "list", "items": ["교체한다", "협의한다"]},
]}


def test_docx_has_a_korean_font_and_a_full_width_table():
    document = Document(BytesIO(render_docx(REPORT)))
    assert [p.text for p in document.paragraphs].count("점검 결과") == 1  # 양식 문서는 첫 줄에 제목을 또 적는다
    for style in ("Normal", "Title", "Heading 2", "List Bullet"):
        fonts = document.styles[style].element.rPr.rFonts
        assert fonts.get(qn("w:eastAsia")) == DOCX_FONT and fonts.get(qn("w:eastAsiaTheme")) is None
    table, section = document.tables[0], document.sections[0]
    room = section.page_width - section.left_margin - section.right_margin
    assert abs(sum(column.width for column in table.columns) - room) < 10
    assert table.columns[2].width > table.columns[1].width  # 글이 긴 칸이 넓다


@pytest.mark.parametrize("page", ["portrait", "landscape"])
def test_pdf_repeats_the_table_head_on_every_page(page):
    rows = [[f"장비{number}", str(number), "이상 없음"] for number in range(90)]
    blocks = [block | {"rows": rows} if block["type"] == "table" else block for block in REPORT["blocks"]]
    pages = PdfReader(BytesIO(render_pdf(REPORT | {"page": page, "blocks": blocks}))).pages
    texts = [item.extract_text().replace("\0", "") for item in pages]
    assert len(pages) > 1 and (pages[0].mediabox.width > pages[0].mediabox.height) == (page == "landscape")
    assert "|" not in "".join(texts) and "".join(texts).count("점검 결과") == 1
    assert all("구분" in text for text in texts if "이상 없음" in text)
    assert f"{len(pages)} / {len(pages)}" in texts[-1]


def test_empty_document_still_opens():
    assert len(PdfReader(BytesIO(render_pdf({"title": "", "blocks": []}))).pages) == 1
