"""회사 양식 파일(DOCX·HWPX·XLSX)과 그 빈칸 목록. 빈칸의 글만 바꾸고 나머지(표·서식·안내 글)는 그대로 둔다.

양식은 설정 폴더 file_forms/ 에 둔다 (업종 프로필에 있으면 그것을 쓴다, core/config.py): <id>.json(빈칸 목록) + 원본 파일.
새 양식 = 파일 두 개 추가. 코드에는 양식 이름이나 칸 이름을 적지 않는다.

<id>.json
  id, title      양식 번호, 직원에게 보일 이름
  file           같은 폴더의 빈 양식 파일 이름
  fields         빈칸 목록
    name, hint   칸 이름, 무엇을 적는 칸인지 (모델이 읽는다)
    at           위치: {"paragraph": 문단} | {"cell": [표, 행, 칸(, 문단)]} | {"sheet": 시트, "cell": "B4"}
    find         그 문단·칸의 일부만 바꿀 때: 바꿀 곳을 괄호로 감싼 정규식
    pad          true 면 넣은 글만큼 뒤 빈자리(빈칸·탭)를 줄인다 (뒤에 오는 '(인)' 같은 글이 밀리지 않게)
    choices      네모(□)에 표시하는 칸의 보기
    max_chars    문장으로 적는 칸의 최대 글자 수
    optional     true 면 비어 있어도 묻지 않는다
  rows           같은 모양으로 되풀이되는 줄: {"반원": {"hint": …, "columns": {"성명": "이름"}, "count": 3}} → 칸 이름 "반원1.성명"
"""

from __future__ import annotations

import copy
import json
import math
import re
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import cached_property
from io import BytesIO
from pathlib import Path
from typing import Any

from lxml import etree
from openpyxl import load_workbook

MIME = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "hwpx": "application/hwp+zip",
}
_NAMESPACE = {
    "docx": "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}",
    "hwpx": "{http://www.hancom.co.kr/hwpml/2011/paragraph}",
}
_BODY_PART = {"docx": "word/document.xml", "hwpx": "Contents/section0.xml"}
_PRESERVE = "{http://www.w3.org/XML/1998/namespace}space"
CHECKED, UNCHECKED = "☑", "☐"


@dataclass(frozen=True)
class Blank:
    name: str
    hint: str
    at: Mapping[str, Any]
    find: str | None = None
    pad: bool = False
    choices: tuple[str, ...] = ()
    max_chars: int | None = None
    optional: bool = False


@dataclass(frozen=True)
class RowGroup:
    hint: str
    columns: Mapping[str, str]
    count: int


@dataclass(frozen=True)
class FileForm:
    form_id: str
    title: str
    path: Path
    blanks: tuple[Blank, ...]
    rows: Mapping[str, RowGroup] = field(default_factory=dict)

    @property
    def kind(self) -> str:
        return self.path.suffix.lower().lstrip(".")

    @cached_property
    def by_name(self) -> dict[str, Blank]:
        return {blank.name: blank for blank in self.blanks}

    def row_of(self, name: str) -> tuple[str, int, str] | None:
        """되풀이되는 줄의 칸이면 (줄 묶음, 몇 번째 줄, 열)."""
        if not self.rows:
            return None
        found = re.match(rf"({'|'.join(map(re.escape, self.rows))})(\d+)\.(.+)", name)
        return (found[1], int(found[2]), found[3]) if found else None


def load_file_forms(directory: Path) -> dict[str, FileForm]:
    """폴더의 양식 전부. 빈칸 자리를 원본 파일에서 못 찾으면 바로 실패한다 (엉뚱한 자리에 쓰지 않게)."""
    forms: dict[str, FileForm] = {}
    for path in sorted(directory.glob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        form = FileForm(
            form_id=raw["id"], title=raw["title"], path=directory / raw["file"],
            blanks=tuple(Blank(**{**entry, "choices": tuple(entry.get("choices", ()))}) for entry in raw["fields"]),
            rows={name: RowGroup(**group) for name, group in (raw.get("rows") or {}).items()},
        )
        if form.kind not in MIME:
            raise ValueError(f"{path.name}: 쓸 수 있는 양식 파일은 {', '.join(MIME)} 입니다")
        if form.form_id in forms or len(form.by_name) != len(form.blanks):
            raise ValueError(f"{path.name}: 양식 id 또는 칸 이름이 겹칩니다")
        _check_places(form, path.name)
        forms[form.form_id] = form
    return forms


def _check_places(form: FileForm, where: str) -> None:
    source = _open(form)
    for blank in form.blanks:
        try:
            text = source.text(blank.at)
        except (IndexError, KeyError) as error:
            raise ValueError(f"{where}: 칸 '{blank.name}' 의 자리를 양식 파일에서 찾지 못했습니다") from error
        missing = [c for c in blank.choices if not _box(c, text)]
        if missing or (blank.find and not re.search(blank.find, text)):
            raise ValueError(f"{where}: 칸 '{blank.name}' 의 find·choices 가 양식 글과 맞지 않습니다")


def _box(choice: str, text: str) -> re.Match | None:
    return re.search(r"([☐□])\s*" + re.escape(choice), text)


def _drop(node) -> None:
    """요소 하나를 뺀다. 바로 뒤의 글은 남긴다."""
    parent, before, tail = node.getparent(), node.getprevious(), node.tail or ""
    if before is not None:
        before.tail = (before.tail or "") + tail
    else:
        parent.text = (parent.text or "") + tail
    node.tail = None
    parent.remove(node)


class XmlForm:
    """DOCX·HWPX 공통: 압축 안 본문 XML 의 글자(t)만 바꾼다."""

    def __init__(self, data: bytes, kind: str) -> None:
        self.kind, self.ns, self.part = kind, _NAMESPACE[kind], _BODY_PART[kind]
        with zipfile.ZipFile(BytesIO(data)) as archive:
            self.files = [(info, archive.read(info.filename)) for info in archive.infolist()]
        self.root = etree.fromstring(self.read(self.part))
        self.body = self.root.find(self.ns + "body") if kind == "docx" else self.root

    def read(self, name: str) -> bytes:
        return next(data for info, data in self.files if info.filename == name)

    def place(self, at: Mapping[str, Any]):
        if "paragraph" in at:
            return self.body.findall(self.ns + "p")[at["paragraph"]]
        table, row, cell, *paragraph = at["cell"]
        found = (list(self.body.iter(self.ns + "tbl"))[table]
                 .findall(self.ns + "tr")[row].findall(self.ns + "tc")[cell])
        return list(found.iter(self.ns + "p"))[paragraph[0]] if paragraph else found

    def slots(self, element) -> list[tuple[Any, str | None, str]]:
        """글이 들 수 있는 자리 (요소, 속성, 글). 탭은 글이 아니라서 바꾸지 않고 자리만 센다."""
        out: list[tuple[Any, str | None, str]] = []
        for node in element.iter(self.ns + "t"):
            out.append((node, "text", node.text or ""))
            for child in node:
                out += [(child, None, "\t" if child.tag == self.ns + "tab" else ""), (child, "tail", child.tail or "")]
        return out

    def text(self, at: Mapping[str, Any]) -> str:
        return "".join(text for _, _, text in self.slots(self.place(at)))

    def replace(self, element, start: int, end: int, new: str) -> None:
        """글자 start~end 만 new 로 바꾼다. 걸치지 않은 글조각과 탭은 건드리지 않는다."""
        position, done = 0, False
        for node, attr, old in self.slots(element):
            a, b = max(start - position, 0), min(end - position, len(old))
            if attr and not done and start <= position + len(old):
                setattr(node, attr, old[:a] + new + old[max(a, b):])
                done = True
            elif attr and done and b > 0:
                setattr(node, attr, old[b:])
            if attr == "text" and self.kind == "docx":
                node.set(_PRESERVE, "preserve")
            position += len(old)
        if not done:  # 글조각이 없는 빈칸
            self._add_run(element, new)
        for seg in list(element.iter(self.ns + "linesegarray")):  # HWPX 줄 배치 저장값: 글이 바뀌면 다시 계산하게
            seg.getparent().remove(seg)

    def line_height(self, element) -> int:
        """글자 크기 (HWPX 줄 배치 저장값의 단위). 저장값이 없으면 0."""
        line = next(element.iter(self.ns + "lineseg"), None)
        return int(line.get("textheight", 0)) if line is not None else 0

    def absorb(self, element, at: int, width: float, space: float) -> float:
        """at 뒤의 탭과 빈칸을 넣은 글의 폭(width)만큼 빼고, 다 빼지 못한 폭을 돌려준다. 탭은 다음 눈금까지 스스로 줄어드니 다 덮인 것만 뺀다."""
        position = 0
        for node, attr, text in self.slots(element):
            start, position = max(at - position, 0), position + len(text)
            if start >= len(text):
                continue
            if attr is None:
                if (tab := int(node.get("width", 0))) > width:
                    return 0
                _drop(node)
                return self.absorb(element, at, width - tab, space)
            blanks = len(text) - start - len(text[start:].lstrip(" "))
            cut = min(blanks, max(math.ceil(width / space), 0))
            setattr(node, attr, text[:start] + text[start + cut:])
            width -= cut * space
            if width <= 0 or start + blanks < len(text):
                break
        return width

    def _add_run(self, element, new: str) -> None:
        paragraph = element if element.tag == self.ns + "p" else element.find(".//" + self.ns + "p")
        run = paragraph.find(self.ns + ("r" if self.kind == "docx" else "run"))
        if run is None:
            run = etree.SubElement(paragraph, self.ns + "r")
            style = paragraph.find(self.ns + "pPr/" + self.ns + "rPr")
            if style is not None:
                run.append(copy.deepcopy(style))
        etree.SubElement(run, self.ns + "t").text = new

    def save(self) -> bytes:
        data = etree.tostring(self.root, xml_declaration=True, encoding="UTF-8", standalone=True)
        out = BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            for info, old in self.files:
                archive.writestr(info, data if info.filename == self.part else old, compress_type=info.compress_type)
        return out.getvalue()


class SheetForm:
    """XLSX: 칸 값만 바꾼다."""

    def __init__(self, data: bytes) -> None:
        self.book = load_workbook(BytesIO(data))

    def text(self, at: Mapping[str, Any]) -> str:
        return str(self.book[at["sheet"]][at["cell"]].value or "")

    def save(self) -> bytes:
        out = BytesIO()
        self.book.save(out)
        return out.getvalue()


def _open(form: FileForm, data: bytes | None = None) -> XmlForm | SheetForm:
    data = form.path.read_bytes() if data is None else data
    return SheetForm(data) if form.kind == "xlsx" else XmlForm(data, form.kind)


def open_form(form: FileForm, data: bytes) -> XmlForm | SheetForm:
    """채운 파일을 다시 연다 (미리보기·시험용)."""
    return _open(form, data)


# (칸 이름, 글) → 미리보기 표시로 감싼 글
Mark = Callable[[str, str], str]


def fill_file(form: FileForm, values: Mapping[str, str], mark: Mark | None = None) -> bytes:
    """values: 칸 이름 → 글. 빈 값은 건너뛴다. mark 를 주면 미리보기용으로 모든 칸의 글을 그 결과로 감싼다."""
    blanks = [blank for blank in form.blanks if mark or values.get(blank.name)]
    source = _open(form)
    if isinstance(source, SheetForm):
        _fill_sheet(source, blanks, values, mark)
        return source.save()
    places: dict[str, list[Blank]] = {}
    for blank in blanks:
        places.setdefault(str(blank.at), []).append(blank)
    for same in places.values():
        element, text = source.place(same[0].at), source.text(same[0].at)
        height = 0 if mark else source.line_height(element)
        edits = [(*edit, blank.pad) for blank in same for edit in _edits(blank, text, values.get(blank.name, ""), mark)]
        for start, end, new, _ in sorted(edits, reverse=True):  # 뒤에서부터 바꿔야 앞 글자의 자리가 밀리지 않는다
            source.replace(element, start, end, new)
        moved, over = 0, 0.0  # over: 앞 칸의 글이 길어 아직 줄이지 못한 폭. 같은 줄의 다음 빈자리에서 마저 줄인다
        for start, end, new, pad in sorted(edits) if height else ():
            moved += len(new) - (end - start)
            if pad and text[end:end + 1] == "\t":
                width = sum(height if ord(char) > 0x2E7F else height / 2 for char in new)
                before = len(source.text(same[0].at))
                over = source.absorb(element, end + moved, over + width, height / 2)
                moved -= before - len(source.text(same[0].at))
    return source.save()


def _fill_sheet(source: SheetForm, blanks: list[Blank], values: Mapping[str, str], mark: Mark | None) -> None:
    for blank in blanks:
        cell, value = source.book[blank.at["sheet"]][blank.at["cell"]], values.get(blank.name, "")
        if blank.find:
            found = re.search(blank.find, cell.value)
            value = value or found[1]
            cell.value = cell.value[:found.start(1)] + (mark(blank.name, value) if mark else value) + cell.value[found.end(1):]
        elif mark:
            cell.value = mark(blank.name, value)
        elif re.fullmatch(r"\d+", value):
            cell.value = int(value)
        else:
            cell.value = value
            cell.data_type = "s"  # '=' 로 시작하는 글이 수식이 되지 않게


def _edits(blank: Blank, text: str, value: str, mark: Mark | None) -> list[tuple[int, int, str]]:
    """문단 글에서 바꿀 곳: (시작, 끝, 새 글)."""
    show = (lambda new: mark(blank.name, new)) if mark else (lambda new: new)
    if blank.choices:
        picked = value.split("|")
        boxes = [(choice in picked, _box(choice, text)) for choice in blank.choices]
        return [(box.start(1), box.end(1), show(CHECKED if on else UNCHECKED)) for on, box in boxes if box and (on or mark)]
    if not blank.find:
        return [(0, len(text), show(value))]
    found = re.search(blank.find, text)
    if not value:
        return [(found.start(1), found.end(1), show(found[1]))]
    rest = text[found.end(1):].strip()
    for cut in range(len(value) - 1, 0, -1):  # 양식에 이미 있는 뒷말(은행·영업점 등)이 겹치지 않게
        tail = value[cut:].strip()
        if len(tail) > 1 and rest.startswith(tail):
            value = value[:cut].strip()
            break
    new = show(value)
    if blank.pad:
        new = f" {new} " + " " * (found.end(1) - found.start(1) - 2 * len(value) - 2)
    return [(found.start(1), found.end(1), new)]
