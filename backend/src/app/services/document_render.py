"""Render the shared form and market-report blocks as download files."""

import os
from io import BytesIO
from pathlib import Path

from docx import Document
from fpdf import FPDF


def render_docx(document: dict) -> bytes:
    output = Document()
    output.add_heading(document.get("title") or "문서", 0)
    for block in document.get("blocks", []):
        kind = block["type"]
        if kind == "heading":
            output.add_heading(block["text"], min(9, max(1, block.get("level", 2))))
        elif kind in ("paragraph", "notice"):
            output.add_paragraph(block["text"])
        elif kind == "field":
            output.add_paragraph(f'{block["label"]}  {block["value"]}'.strip())
        elif kind == "list":
            for item in block["items"]:
                output.add_paragraph(str(item), style="List Bullet")
        elif kind == "table" and block["columns"]:
            table = output.add_table(rows=0, cols=len(block["columns"]), style="Table Grid")
            for row in [block["columns"], *block["rows"]]:
                for cell, value in zip(table.add_row().cells, row):
                    cell.text = str(value)
    stream = BytesIO()
    output.save(stream)
    return stream.getvalue()


def _pdf_font() -> Path:
    configured = os.getenv("ARGUS_DOCUMENT_PDF_FONT")
    if configured:
        path = Path(configured)
        if path.is_file():
            return path
        raise FileNotFoundError("Configured PDF font is unavailable")
    candidates = (
        Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts" / "malgun.ttf",
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/truetype/nanum/NanumGothic.ttf"),
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("No Korean PDF font is available")


def render_pdf(document: dict) -> bytes:
    output = FPDF()
    output.add_font("document", fname=_pdf_font())
    output.add_page()

    def text(value: str, size: int = 10) -> None:
        output.set_font("document", size=size)
        output.multi_cell(0, 6, value.replace("\t", "    "), new_x="LMARGIN", new_y="NEXT", wrapmode="CHAR")

    text(document.get("title") or "문서", 17)
    output.ln(3)
    for block in document.get("blocks", []):
        kind = block["type"]
        if kind in ("heading", "paragraph", "notice"):
            text(block["text"], 13 if kind == "heading" else 10)
        elif kind == "field":
            text(f'{block["label"]}  {block["value"]}'.strip())
        elif kind == "list":
            for item in block["items"]:
                text(f"- {item}")
        elif kind == "table":
            for row in [block["columns"], *block["rows"]]:
                text("  |  ".join(map(str, row)))
        output.ln(2)
    return bytes(output.output())
