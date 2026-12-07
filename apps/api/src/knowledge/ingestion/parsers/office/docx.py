# -*- coding: utf-8 -*-
"""DOCX 보완: Docling 에 넘기기 전(콘텐츠 컨트롤 풀기)과 읽은 뒤(표 안의 표)를 우리 코드로 메운다.

왜 필요한가 (v6 보충 측정 DOCX 5개 진단, 2026-12-07 — FCA 서식 prm-sds-form 13×3 표 Con 0.641)
  1) Word 콘텐츠 컨트롤(w:sdt: 체크박스·입력칸·날짜 선택 등) 안의 글자를 Docling 이 표 칸에서 건너뛴다
     → 체크박스 칸 '☐' 가 빈칸이 된다
  2) 표 칸 안의 표(중첩 표)를 Docling 이 칸 밖 별도 표로 내고, 바깥 칸 글자는 비워 둔다
하는 일
  unwrap_content_controls(raw) — Docling 에 넘기기 전. 원본 파일은 바꾸지 않고 메모리에서만.
    - 안내 문구를 보여 주는 컨트롤(w:showingPlcHdr, '여기를 클릭하여…')은 통째로 뺀다 → 안내 문구가 본문 글자로 새지 않게
    - 나머지 컨트롤은 껍데기(w:sdt·w:sdtPr)를 벗기고 내용(w:sdtContent 의 자식)만 그 자리에 둔다
    - 실패하면 원본 바이트를 그대로 돌려준다 (지금보다 나빠지지 않게)
  fix_nested_tables(doc) — Docling 이 읽은 뒤.
    - 바깥 칸이 비어 있고 그 칸 아래에 표가 있으면, 안쪽 표 글자를 바깥 칸 글자로 넣는다 (HWPX 정답·우리 HWPX 리더와 같은 기준)
      비어 있을 때만 채운다 → 나중에 Docling 이 직접 고쳐도 두 번 들어가지 않는다
    - 안쪽 표는 별도 표로 남기지 않는다 → 같은 글자가 두 번 나오지 않게 (우리 HWPX 리더와 같은 기준).
      12-07: 데이터형 안쪽 표를 별도 표로도 남기는 방식을 HWPX 7개로 시험 → 표 점수는 같고 글자 정밀도만 1.000→0.937 → 쓰지 않기로
"""
from __future__ import annotations

import io
import zipfile

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_W = "{%s}" % W_NS
# 콘텐츠 컨트롤이 들어갈 수 있는 부분 (본문·머리말·꼬리말·각주·미주)
_PARTS = ("word/document.xml", "word/header", "word/footer", "word/footnotes.xml", "word/endnotes.xml")


def _unwrap_xml(xml: bytes) -> tuple[bytes, int, int]:
    """XML 하나에서 w:sdt 를 푼다 → (새 XML, 푼 개수, 뺀 안내 문구 개수)."""
    from lxml import etree

    root = etree.fromstring(xml)
    unwrapped = dropped = 0
    # 안쪽부터 풀어야 바깥 sdt 를 풀 때 안쪽이 이미 정리돼 있다 → 문서 순서 역순으로
    for sdt in reversed(list(root.iter(_W + "sdt"))):
        parent = sdt.getparent()
        if parent is None:
            continue
        pr = sdt.find(_W + "sdtPr")
        content = sdt.find(_W + "sdtContent")
        idx = parent.index(sdt)
        parent.remove(sdt)
        if (pr is not None and pr.find(_W + "showingPlcHdr") is not None) or content is None:
            dropped += 1                                   # 안내 문구만 있는 빈 입력칸 → 내용 없음
            continue
        for k, child in enumerate(list(content)):        # 내용(w:p·w:r·w:tc·w:tr·w:tbl …)을 그 자리에 그대로
            parent.insert(idx + k, child)
        unwrapped += 1
    if not (unwrapped or dropped):
        return xml, 0, 0
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True), unwrapped, dropped


def unwrap_content_controls(raw: bytes) -> tuple[bytes, dict]:
    """DOCX 바이트 → 콘텐츠 컨트롤을 푼 DOCX 바이트, 기록. 실패하면 원본 그대로."""
    log = {"unwrapped": 0, "placeholder_dropped": 0}
    try:
        zin = zipfile.ZipFile(io.BytesIO(raw))
        names = zin.namelist()
        targets = [n for n in names if n.endswith(".xml") and n.startswith(_PARTS)]
        new = {}
        for n in targets:
            xml = zin.read(n)
            if b"sdt" not in xml:
                continue
            out, u, d = _unwrap_xml(xml)
            if u or d:
                new[n] = out
                log["unwrapped"] += u
                log["placeholder_dropped"] += d
        if not new:
            return raw, log
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():                     # 순서·이름은 그대로, 바꾼 부분만 새 XML
                zout.writestr(info, new.get(info.filename, zin.read(info.filename)))
        return buf.getvalue(), log
    except Exception as e:                                  # 깨진 zip·XML 등 → 원본으로 (Docling 이 판단)
        log["error"] = f"{type(e).__name__}: {e}"[:200]
        return raw, log


def _table_text(tbl) -> str:
    """표 글자를 행 순서로 (칸은 공백, 행은 줄바꿈) — 바깥 칸 글자로 쓴다. 병합 칸은 한 번만."""
    rows: dict[int, list] = {}
    seen = set()
    for c in tbl.data.table_cells:
        key = (c.start_row_offset_idx, c.start_col_offset_idx)
        if key in seen or not c.text.strip():
            continue
        seen.add(key)
        rows.setdefault(c.start_row_offset_idx, []).append((c.start_col_offset_idx, c.text.strip()))
    return "\n".join(" ".join(t for _, t in sorted(v)) for _, v in sorted(rows.items()))


def _cell_items(doc, ref):
    """칸에 매달린 그룹(rich cell) 아래 항목을 문서 순서로. 표를 만나면 그 표까지만(표 안으로는 안 들어감)."""
    from docling_core.types.doc import TableItem, TextItem

    out = []

    def walk(node):
        for ch in getattr(node, "children", []) or []:
            item = ch.resolve(doc)
            if isinstance(item, TableItem):
                out.append(item)
            elif isinstance(item, TextItem):
                out.append(item)
            else:
                walk(item)

    walk(ref.resolve(doc))
    return out


def fix_nested_tables(doc) -> dict:
    """표 칸 안의 표: 빈 바깥 칸에 안쪽 표 글자를 넣고, 데이터 표가 아닌 안쪽 표는 지운다."""
    from docling_core.types.doc import TableItem, TextItem

    from docling_core.types.doc import DocItemLabel

    log = {"cells_filled": 0, "nested_removed": 0}
    to_delete = []
    for tbl, _ in list(doc.iterate_items()):
        if not isinstance(tbl, TableItem):
            continue
        for cell in tbl.data.table_cells:
            ref = getattr(cell, "ref", None)
            if ref is None:
                continue
            items = _cell_items(doc, ref)
            nested = [x for x in items if isinstance(x, TableItem)]
            if not nested:
                continue
            if not cell.text.strip():                        # 비어 있을 때만 (Docling 이 고치면 겹치지 않게)
                parts = [(_table_text(x) if isinstance(x, TableItem) else x.text.strip()) for x in items
                         if isinstance(x, (TableItem, TextItem))]
                cell.text = "\n".join(p for p in parts if p)
                log["cells_filled"] += 1
            for x in nested:
                # 안쪽 표는 크기와 관계없이 지우고 그 글자를 같은 칸 그룹에 글 항목으로 둔다 (별도 표로 남기면 글자가 두 번 나온다).
                #   마크다운 내보내기는 rich cell 을 칸 글자 대신 매달린 그룹으로 그리므로, 그룹에 글자가 있어야 보인다
                #   (칸 → 그룹 연결을 끊으면 docling-core 가 깨진다 — 12-07 시험에서 확인)
                text = _table_text(x)
                if text:
                    doc.add_text(label=DocItemLabel.TEXT, text=text, parent=x.parent.resolve(doc))
                to_delete.append(x)
    if to_delete:
        doc.delete_items(node_items=to_delete)
    log["nested_removed"] = len(to_delete)
    return log
