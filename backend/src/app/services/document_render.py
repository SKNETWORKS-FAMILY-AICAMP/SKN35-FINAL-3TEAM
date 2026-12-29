"""Render the shared form and market-report blocks as download files (A4 PDF·DOCX)."""

import os
import re
from collections.abc import Sequence
from io import BytesIO
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor
from fpdf import FPDF, FontFace

DOCX_FONT = "맑은 고딕"
PAGE_MM, MARGIN_MM = (210, 297), 20
INK, HEAD_FILL, RULE = (33, 37, 41), (238, 241, 246), (173, 181, 189)
TITLE_PT, HEADING_PT, BODY_PT, TABLE_PT = 18, 13, 10.5, 9.5

_NUMBER = re.compile(r"[+\-−]?[\d,]+(?:\.\d+)?\s*(?:%|원|건|개|대|명|회)?")


def _table(block: dict) -> tuple[list[list[str]], list[float], list[bool]]:
    """표의 줄(제목 줄 먼저) · 칸 폭의 비 · 숫자 칸인지. 폭은 정해 둔 것(widths)이 없으면 글자 길이에 맞춘다."""
    rows = [[str(value) for value in row] for row in [block["columns"], *block["rows"]]]
    columns = list(zip(*rows, strict=True))
    widths = block.get("widths") or [min(24, max(5, *(_text_width(line) for text in column for line in text.split("\n"))))
                                     for column in columns]
    numeric = [any(column[1:]) and all(_NUMBER.fullmatch(text.strip()) for text in column[1:] if text.strip()) for column in columns]
    return rows, widths, numeric


def _text_width(text: str) -> float:
    return sum(1 if ord(char) > 0x2E7F else 0.55 for char in text) + 1.5  # 한글 한 자를 1로 본 폭


# ── DOCX ──

def render_docx(document: dict) -> bytes:
    output = Document()
    _docx_page(output, document.get("page") == "landscape")
    for name, size in (("Normal", BODY_PT), ("Title", TITLE_PT), ("List Bullet", BODY_PT),
                       *((f"Heading {level}", max(BODY_PT + 0.5, HEADING_PT + 2 - level)) for level in range(1, 10))):
        _docx_font(output.styles[name], size)
    title = document.get("title") or "문서"
    output.add_heading(title, 0)
    for block in _body(document, title):
        kind = block["type"]
        if kind == "heading":
            output.add_heading(block["text"], min(9, max(1, block.get("level", 2))))
        elif kind in ("paragraph", "notice", "text"):
            output.add_paragraph(block["text"])
        elif kind == "field":
            output.add_paragraph(f'{block["label"]}  {block["value"]}'.strip())
        elif kind == "list":
            for item in block["items"]:
                output.add_paragraph(str(item), style="List Bullet")
        elif kind == "table" and block["columns"]:
            _docx_table(output, block)
    stream = BytesIO()
    output.save(stream)
    return stream.getvalue()


def _docx_page(output, landscape: bool) -> None:
    section = output.sections[0]
    section.page_width, section.page_height = (Mm(side) for side in (PAGE_MM[::-1] if landscape else PAGE_MM))
    section.left_margin = section.right_margin = section.top_margin = section.bottom_margin = Mm(MARGIN_MM)


def _docx_font(style, size: float) -> None:
    style.font.name, style.font.size, style.font.color.rgb = DOCX_FONT, Pt(size), RGBColor(*INK)
    fonts = style.element.get_or_add_rPr().get_or_add_rFonts()
    for script in ("ascii", "hAnsi", "eastAsia", "cs"):  # 글꼴을 테마에 맡기면 한글이 일본어 글꼴로 나온다
        fonts.attrib.pop(qn(f"w:{script}Theme"), None)
        fonts.set(qn(f"w:{script}"), DOCX_FONT)


def _docx_table(output, block: dict) -> None:
    rows, widths, numeric = _table(block)
    table = output.add_table(rows=len(rows), cols=len(widths), style="Table Grid")
    table.alignment, table.autofit = WD_TABLE_ALIGNMENT.CENTER, False
    section = output.sections[0]
    room = section.page_width - section.left_margin - section.right_margin
    for column, width in zip(table.columns, widths, strict=True):
        column.width = int(room * width / sum(widths))
    for index, (row, values) in enumerate(zip(table.rows, rows, strict=True)):
        for cell, value, column, right in zip(row.cells, values, table.columns, numeric, strict=True):
            cell.width = column.width
            paragraph = cell.paragraphs[0]
            paragraph.paragraph_format.space_before = paragraph.paragraph_format.space_after = Pt(2)
            paragraph.alignment = (WD_ALIGN_PARAGRAPH.CENTER if index == 0 else
                                   WD_ALIGN_PARAGRAPH.RIGHT if right else WD_ALIGN_PARAGRAPH.LEFT)
            run = paragraph.add_run(value)
            run.font.size, run.font.bold = Pt(TABLE_PT), index == 0
            if index == 0:
                shade = OxmlElement("w:shd")
                shade.set(qn("w:val"), "clear")
                shade.set(qn("w:fill"), "%02X%02X%02X" % HEAD_FILL)
                cell._tc.get_or_add_tcPr().append(shade)
    head = OxmlElement("w:tblHeader")  # 표가 다음 쪽으로 넘어가면 제목 줄을 다시 보여 준다
    table.rows[0]._tr.get_or_add_trPr().append(head)
    output.add_paragraph().paragraph_format.space_after = Pt(0)


# ── PDF ──

def _pdf_fonts() -> tuple[tuple[Path, int], tuple[Path, int]]:
    """보통 글꼴과 굵은 글꼴 (파일, 그 파일 안의 몇 번째인지). 굵은 것이 없으면 보통 글꼴을 같이 쓴다."""
    configured = os.getenv("ARGUS_DOCUMENT_PDF_FONT")
    if configured:
        path = Path(configured)
        if path.is_file():
            return (path, 0), (path, 0)
        raise FileNotFoundError("Configured PDF font is unavailable")
    windows, noto, nanum = (Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts", Path("/usr/share/fonts/opentype/noto"),
                            Path("/usr/share/fonts/truetype/nanum"))
    mac = Path("/System/Library/Fonts/AppleSDGothicNeo.ttc")  # 한 파일에 굵기별로 들어 있다
    candidates = (
        ((windows / "malgun.ttf", 0), (windows / "malgunbd.ttf", 0)),
        ((nanum / "NanumGothic.ttf", 0), (nanum / "NanumGothicBold.ttf", 0)),
        ((noto / "NotoSansCJK-Regular.ttc", 0), (noto / "NotoSansCJK-Bold.ttc", 0)),
        ((mac, 0), (mac, 6)),
    )
    for regular, bold in candidates:
        if regular[0].is_file():
            return regular, bold if bold[0].is_file() else regular
    raise FileNotFoundError("No Korean PDF font is available")


class _Pdf(FPDF):
    def footer(self) -> None:
        self.set_y(-14)
        self.set_font("document", size=8.5)
        self.cell(0, 6, f"{self.page_no()} / {{nb}}", align="C")


def render_pdf(document: dict) -> bytes:
    output = _Pdf(orientation="landscape" if document.get("page") == "landscape" else "portrait", format=PAGE_MM)
    regular, bold = _pdf_fonts()
    for style, (path, index) in (("", regular), ("B", bold)):
        output.add_font("document", style, fname=path, collection_font_number=index)
    output.set_margin(MARGIN_MM)
    output.set_auto_page_break(True, margin=MARGIN_MM)
    output.set_text_color(*INK)
    output.set_draw_color(*RULE)
    output.add_page()

    def text(value: str, size: float = BODY_PT, *, strong: bool = False, bullet: bool = False) -> None:
        output.set_font("document", "B" if strong else "", size)
        if bullet:
            output.cell(5, size * 0.58, "•", align="C")
        output.multi_cell(0, size * 0.58, value.replace("\t", "    "), new_x="LMARGIN", new_y="NEXT", wrapmode="CHAR", align="L")

    title = document.get("title") or "문서"
    text(title, TITLE_PT, strong=True)
    output.line(output.l_margin, output.y + 2, output.w - output.r_margin, output.y + 2)
    output.ln(6)
    for block in _body(document, title):
        kind = block["type"]
        if kind == "heading":
            output.ln(2)
            if output.will_page_break(HEADING_PT * 2):  # 제목만 쪽 끝에 남지 않게
                output.add_page()
            text(block["text"], HEADING_PT, strong=True)
            output.ln(1.5)
            continue
        if kind in ("paragraph", "notice", "text"):
            text(block["text"])
        elif kind == "field":
            text(f'{block["label"]}  {block["value"]}'.strip())
        elif kind == "list":
            for item in block["items"]:
                text(str(item), bullet=True)
                output.ln(0.8)
        elif kind == "table" and block["columns"]:
            _pdf_table(output, block)
        output.ln(2.5)
    return bytes(output.output())


def _pdf_table(output: FPDF, block: dict) -> None:
    rows, widths, numeric = _table(block)
    output.set_font("document", size=TABLE_PT)
    with output.table(col_widths=tuple(widths), text_align=tuple("RIGHT" if right else "LEFT" for right in numeric),
                      line_height=TABLE_PT * 0.55, padding=1.4, wrapmode="CHAR",
                      headings_style=FontFace(emphasis="BOLD", fill_color=HEAD_FILL)) as table:
        for index, values in enumerate(rows):
            row = table.row()
            for value in values:
                row.cell(value, align="CENTER" if index == 0 else None)


def _body(document: dict, title: str) -> Sequence[dict]:
    """첫 줄에 제목을 또 적은 문서(양식 문서)는 그 줄을 뺀다. 제목은 맨 위에 한 번만 나온다."""
    blocks = document.get("blocks", [])
    return blocks[1:] if blocks and blocks[0]["type"] == "heading" and blocks[0]["text"] == title else blocks
