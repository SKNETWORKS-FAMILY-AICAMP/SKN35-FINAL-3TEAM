# -*- coding: utf-8 -*-
"""HWPX(ZIP + OWPML XML) → 블록 목록 (문서 순서 유지).

주의(실험 준비 중 발견): <hp:t> 안에 <hp:tab/>·<hp:lineBreak/> 같은 표시가 끼면 그 뒤 글자는 표시의 tail에 있다.
보안: 외부 엔티티를 풀지 않는 파서로 읽는다(XXE 방지), 압축 해제 크기 상한을 둔다(압축 폭탄 방지).
"""
import io
import re
import zipfile

from lxml import etree

MAX_UNZIPPED = 200 * 1024 * 1024  # 200MB
_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)
INLINE = {"tab": "\t", "lineBreak": "\n", "fwSpace": " ", "nbSpace": " ", "hyphen": "-"}


def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _t_text(t_el):
    out = [t_el.text or ""]
    for ch in t_el:
        out.append(INLINE.get(_local(ch.tag), ""))
        out.append(ch.tail or "")
    return "".join(out)


def _all_text(el):
    return "".join(_t_text(e) for e in el.iter() if _local(e.tag) == "t")


def tidy_cell(s: str) -> str:
    """표 칸 글자 정리: 칸 안의 줄(문단·줄바꿈)은 '\\n' 으로 남기고, 한 줄 안의 공백만 하나로 줄인다. 빈 줄은 뺀다.
    (12-10) 전에는 줄바꿈까지 공백으로 합쳐서 '4시간이상 / 4시간미만' 과 '20,000 / 10,000' 이 한 줄로 붙어
    어느 금액이 어느 조건인지 알 수 없었다. HWP·HWPX·HWPML 세 읽기가 모두 이 함수를 쓴다."""
    lines = (re.sub(r"\s+", " ", ln).strip() for ln in (s or "").replace("\r", "\n").split("\n"))
    return "\n".join(ln for ln in lines if ln)


def _cell_text(el):
    """칸 글자: 칸 안 문단(<hp:p>)마다 줄을 나눈다 (문단 사이에 아무것도 없이 붙던 것을 '\\n' 으로)."""
    out = []
    for e in el.iter():
        tag = _local(e.tag)
        if tag == "p" and out:
            out.append("\n")
        elif tag == "t":
            out.append(_t_text(e))
    return tidy_cell("".join(out))


def _para_text(p):
    out = []
    for run in p:
        if _local(run.tag) != "run":
            continue
        for e in run:
            if _local(e.tag) == "t":
                out.append(_t_text(e))
            elif _local(e.tag) == "tab":
                out.append("\t")
    return "".join(out).strip()


def _caption_paras(tbl, outline) -> tuple[list, list]:
    """표 바로 아래 hp:caption 의 문단 → (표 앞에 둘 문단 블록, 표 뒤에 둘 문단 블록). side 가 TOP·LEFT 면 앞."""
    before, after = [], []
    for cap in tbl:
        if _local(cap.tag) != "caption":
            continue
        dest = before if (cap.get("side") or "BOTTOM").upper() in ("TOP", "LEFT") else after
        for p in cap.iter():
            if _local(p.tag) == "p":
                txt = _para_text(p)
                if txt:
                    dest.append({"type": "para", "text": txt, "style_level": outline.get(p.get("styleIDRef"))})
    return before, after


def _direct_cells(tbl):
    return [tc for tr in tbl if _local(tr.tag) == "tr" for tc in tr if _local(tc.tag) == "tc"]


def _cells_in_order(tbl):
    """칸을 행→열 순서로 (cellAddr 기준)."""
    def key(tc):
        a = next((e for e in tc if _local(e.tag) == "cellAddr"), None)
        return (int(a.get("rowAddr", 0)), int(a.get("colAddr", 0))) if a is not None else (0, 0)
    return sorted(_direct_cells(tbl), key=key)


def _is_box_with_tables(tbl) -> bool:
    """표 모양의 '상자'(한 행·한 열이거나 글이 든 칸이 2개 이하)이고 칸 안에 표가 들어 있으면 True. (12-11)
    왜: 보도자료는 "주요 내용"·"참고" 같은 상자(1칸·1열 표) 안에 일정표·숫자표를 넣는다. 예전에는 상자를 표 하나로만
        내서 안쪽 표가 칸 글자에 묻혀 표로 안 나왔다 (v6 개발셋 k250080.hwpx: 상자 안 일정표 2개 누락, 표 Con 0.50).
        같은 문서를 PDF 로 읽으면 이 표들이 나온다. 상자를 풀면 안쪽 표는 표로, 상자 글은 문단으로 나간다.
    안쪽 표가 없는 상자는 지금처럼 표 하나로 둔다 (바뀌는 범위를 좁게). 데이터 표 칸 속 작은 표도 그대로."""
    cells = _direct_cells(tbl)
    if not any(_local(e.tag) == "tbl" for tc in cells for e in tc.iter()):
        return False
    nonempty = sum(1 for tc in cells if _cell_text(tc))
    return tbl.get("rowCnt") == "1" or tbl.get("colCnt") == "1" or nonempty <= 2


def _xml(z, name):
    return etree.fromstring(z.read(name), _PARSER)


def is_encrypted(z: zipfile.ZipFile) -> bool:
    try:
        man = z.read("META-INF/manifest.xml")
    except KeyError:
        return False
    return b"encryption-data" in man or b"EncryptionData" in man


def read_hwpx(data: bytes) -> dict:
    z = zipfile.ZipFile(io.BytesIO(data))
    if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED:
        raise ValueError("압축 해제 크기 상한 초과(압축 폭탄 의심)")
    if is_encrypted(z):
        return {"status": "encrypted", "blocks": []}
    header = _xml(z, "Contents/header.xml")
    outline = {}
    for s in header.iter():
        if _local(s.tag) == "style":
            m = re.fullmatch(r"(?:개요|제목|heading)\s*(\d+)", (s.get("name") or "").strip(), re.I)
            if m:
                outline[s.get("id")] = int(m.group(1))
    blocks = []

    def table_block(tbl):
        cells = []
        for tr in tbl:
            if _local(tr.tag) != "tr":
                continue
            for tc in tr:
                if _local(tc.tag) != "tc":
                    continue
                addr = next(e for e in tc if _local(e.tag) == "cellAddr")
                span = next(e for e in tc if _local(e.tag) == "cellSpan")
                sub = next((e for e in tc if _local(e.tag) == "subList"), tc)
                cells.append((int(addr.get("rowAddr")), int(addr.get("colAddr")), int(span.get("rowSpan")),
                               int(span.get("colSpan")), _cell_text(sub)))
        return {"type": "table", "rows": int(tbl.get("rowCnt")), "cols": int(tbl.get("colCnt")), "cells": sorted(cells)}

    def walk(el, where="body"):
        for ch in el:
            t = _local(ch.tag)
            if t in ("header", "footer", "footNote", "endNote"):
                kind = {"header": "header", "footer": "footer"}.get(t, "footnote")
                txt = _all_text(ch).strip()
                if txt:
                    blocks.append({"type": "furniture", "kind": kind, "text": txt})
                continue  # 머리말·각주 안의 표·문단은 본문으로 내지 않는다
            if t == "tbl":
                if where == "body":
                    # 표 캡션(hp:caption)은 칸 밖이라 칸 글자에 없다 → 문단으로 낸다. 위·왼쪽 캡션은 표 앞, 아래·오른쪽은 표 뒤.
                    #   예: 표 위 단위 표시 "* 억원" (v5 금융위 f88082, 2026-12-02 — 예전에는 통째로 빠졌다)
                    #   HWP 바이너리 경로(syhwp)도 캡션을 문단으로 낸다
                    before, after = _caption_paras(ch, outline)
                    blocks.extend(before)
                    if _is_box_with_tables(ch):
                        # (12-11) 상자를 풀어 칸 안 문단·표를 차례대로 낸다 — 아래 _is_box_with_tables 설명
                        for tc in _cells_in_order(ch):
                            walk(next((e for e in tc if _local(e.tag) == "subList"), tc), where)
                    else:
                        blocks.append(table_block(ch))
                    blocks.extend(after)
                continue  # 칸 안의 중첩 표 글자는 칸 글자에 이미 들어 있다 (별도 표로 내지 않음 — DOCX office/docx.py 와 같은 기준)
            if t == "p" and where == "body":
                txt = _para_text(ch)
                if txt:
                    blocks.append({"type": "para", "text": txt, "style_level": outline.get(ch.get("styleIDRef"))})
            walk(ch, where)

    for name in sorted((n for n in z.namelist() if re.fullmatch(r"Contents/section\d+\.xml", n)),
                       key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[-1]).group(1))):
        walk(_xml(z, name))
    return {"status": "ok", "blocks": blocks}
