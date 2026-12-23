"""채우는 중인 양식을 화면에 보일 간단한 HTML 로 그린다 (DOCX·HWPX·XLSX). 쪽 나눔·글꼴은 원본과 다를 수 있다.

빈칸은 <span class="c 상태"> 로 감싼다: ok 채움, chk 확인받을 값, ask 물어보는 칸, unk 모름, non 비어 있음.
직원이 쓴 글이 들어가므로 글은 모두 escape 하고, 화면은 스크립트가 돌지 않는 틀(iframe sandbox) 안에 보인다.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from html import escape
from typing import Any

from lxml import etree

from app.services.file_forms import FileForm, SheetForm, XmlForm, fill_file, open_form

_CLASS = {"filled": "ok", "check": "chk", "unknown": "unk", "blank": "non"}
_ALIGN = {"center": "center", "right": "right", "end": "right"}
_HWP_BOX = "\U000f03da"  # 한글 글꼴에만 있는 네모 글머리


def preview(form: FileForm, cells: Mapping[str, Mapping[str, Any]], asking: Collection[str], unknown_text: str) -> str:
    names = [blank.name for blank in form.blanks]
    index = {name: number for number, name in enumerate(names)}
    values = {name: unknown_text if cell["status"] == "unknown" else cell["value"] for name, cell in cells.items()}
    source = open_form(form, fill_file(form, values, lambda name, text: f"⟦{index[name]}¦{text}⟧"))
    html = _sheet_html(source) if isinstance(source, SheetForm) else _XmlHtml(source).blocks(source.body)

    def span(found: re.Match) -> str:
        name, text = names[int(found[1])], found[2]
        cell = cells.get(name) or {}
        style = _CLASS.get(cell.get("status"), "ask" if name in asking else "non")
        tip = f"{name} · 들은 말: “{cell['heard']}”" if cell.get("value") and cell.get("heard") else name
        return (f'<span class="c {style}" title="{escape(tip)}">'
                f'{text if text.strip() else "&nbsp;" * max(len(text), 6)}</span>')  # 빈칸은 너비만 남긴다

    return re.sub(r"⟦(\d+)¦(.*?)⟧", span, html, flags=re.S)


def _text(value: str) -> str:
    return escape(value.replace(_HWP_BOX, "■"))


def _css(size: float | None, bold: bool) -> str:
    return (f"font-size:{size:.1f}pt;" if size else "") + ("font-weight:700;" if bold else "")


class _XmlHtml:
    def __init__(self, form: XmlForm) -> None:
        self.form, self.ns, self.docx = form, form.ns, form.kind == "docx"
        self.styles: dict[str, tuple[float, bool]] = {}
        self.aligns: dict[str, str] = {}
        if not self.docx:
            self._read_hwpx_styles()

    def _read_hwpx_styles(self) -> None:
        def child(element, name):
            return next((e for e in element.iter() if etree.QName(e).localname == name), None)

        for element in etree.fromstring(self.form.read("Contents/header.xml")).iter():
            name = etree.QName(element).localname
            if name == "charPr":
                self.styles[element.get("id")] = (int(element.get("height") or 1000) / 100, child(element, "bold") is not None)
            elif name == "paraPr" and (align := child(element, "align")) is not None:
                self.aligns[element.get("id")] = align.get("horizontal", "").lower()

    def blocks(self, element) -> str:
        return "".join(self._paragraph(e) if e.tag == self.ns + "p" else self._table(e)
                       for e in element if e.tag in (self.ns + "p", self.ns + "tbl"))

    def _paragraph(self, p) -> str:
        ns = self.ns
        if self.docx:
            align = p.find(f"{ns}pPr/{ns}jc")
            align = align.get(ns + "val") if align is not None else ""
            runs, tables = [self._docx_run(r) for r in p.iter(ns + "r")], ""
        else:
            align = self.aligns.get(p.get("paraPrIDRef") or "", "")
            runs = [self._hwpx_run(r) for r in p.findall(ns + "run")]
            tables = "".join(self._table(t) for r in p.findall(ns + "run") for t in r.findall(ns + "tbl"))
        inner = "".join(f'<span style="{css}">{_text(text)}</span>' if css else _text(text) for css, text in runs if text)
        style = f' style="text-align:{_ALIGN[align]}"' if align in _ALIGN else ""
        return f"<p{style}>{inner or '&nbsp;'}</p>{tables}"

    def _docx_run(self, run) -> tuple[str, str]:
        ns = self.ns
        size, bold = run.find(f"{ns}rPr/{ns}sz"), run.find(f"{ns}rPr/{ns}b")
        css = _css(int(size.get(ns + "val")) / 2 if size is not None else None,
                   bold is not None and bold.get(ns + "val") not in ("0", "false"))
        return css, "".join((e.text or "") if e.tag == ns + "t" else {ns + "tab": "\t", ns + "br": "\n"}.get(e.tag, "") for e in run)

    def _hwpx_run(self, run) -> tuple[str, str]:
        breaks = {self.ns + "tab": "\t", self.ns + "lineBreak": "\n"}
        text = "".join((t.text or "") + "".join(breaks.get(e.tag, "") + (e.tail or "") for e in t)
                       for t in run.findall(self.ns + "t"))
        return _css(*self.styles.get(run.get("charPrIDRef") or "", (None, False))), text

    def _table(self, table) -> str:
        grid = []
        for row in table.findall(self.ns + "tr"):
            column, line = 0, []
            for cell in row.findall(self.ns + "tc"):
                span, down, merged, color = self._docx_cell(cell) if self.docx else self._hwpx_cell(cell)
                line.append((cell, column, span, down, merged, color))
                column += span
            grid.append(line)
        out = ""
        for number, line in enumerate(grid):
            out += "<tr>"
            for cell, column, span, down, merged, color in line:
                if merged == "continue":
                    continue
                if merged == "restart":
                    for later in grid[number + 1:]:
                        if not any(c[1] == column and c[4] == "continue" for c in later):
                            break
                        down += 1
                style = f' style="background:#{color}"' if color else ""
                body = cell if self.docx else cell.find(self.ns + "subList")
                out += f"<td colspan={span} rowspan={down}{style}>{self.blocks(body)}</td>"
            out += "</tr>"
        return f"<table>{out}</table>"

    def _docx_cell(self, cell) -> tuple[int, int, str | None, str | None]:
        ns = self.ns
        span, merge, shade = (cell.find(f"{ns}tcPr/{ns}{name}") for name in ("gridSpan", "vMerge", "shd"))
        color = shade.get(ns + "fill") if shade is not None else None
        return (int(span.get(ns + "val")) if span is not None else 1, 1,
                (merge.get(ns + "val") or "continue") if merge is not None else None, _color(color))

    def _hwpx_cell(self, cell) -> tuple[int, int, str | None, str | None]:
        span = cell.find(self.ns + "cellSpan")
        return int(span.get("colSpan")), int(span.get("rowSpan")), None, None


def _color(value: str | None) -> str | None:
    return value if value and re.fullmatch("[0-9A-Fa-f]{6}", value) and value.upper() != "FFFFFF" else None


def _sheet_html(source: SheetForm) -> str:
    out = ""
    for sheet in source.book:
        merged = {(area.min_row, area.min_col): area for area in sheet.merged_cells.ranges}
        covered = {(row, column) for area in merged.values()
                   for row in range(area.min_row, area.max_row + 1) for column in range(area.min_col, area.max_col + 1)}
        out += f"<h4>{_text(sheet.title)}</h4><table>"
        for row in sheet.iter_rows():
            out += "<tr>"
            for cell in row:
                area = merged.get((cell.row, cell.column))
                if (cell.row, cell.column) in covered and area is None:
                    continue
                color = cell.fill.fgColor.rgb if cell.fill.fill_type == "solid" else None
                color = _color(color[-6:]) if isinstance(color, str) else None
                style = (f"background:#{color};" if color else "") + _css(None, bool(cell.font.b))
                columns = area.max_col - area.min_col + 1 if area else 1
                rows = area.max_row - area.min_row + 1 if area else 1
                out += f'<td colspan={columns} rowspan={rows} style="{style}">{_text(_shown(cell))}</td>'
            out += "</tr>"
        out += "</table>"
    return out


def _shown(cell) -> str:
    if cell.data_type == "f":  # 수식은 파일을 열어야 계산된다
        return "자동 합계" if str(cell.value).startswith("=SUM") else "자동 계산"
    return "" if cell.value is None else str(cell.value)
