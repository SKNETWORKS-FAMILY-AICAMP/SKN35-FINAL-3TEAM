# -*- coding: utf-8 -*-
"""파서 결과 elements → 섹션 나무.

나무의 위아래 (marks.py 의 세 집안)
  doc(문서) > plain(일반 제목, 파서 제목 경로 깊이로 단계) / root(부칙·별표…) > law(편 > 장 > 절 > 관 > 조) > item(①·1.·가. …)
  - 제목 단계는 번호 기호를 1순위로 믿는다. 기호가 없을 때만 파서 제목 경로 깊이(HWPX 스타일·Docling 제목 단계)를 쓴다.
  - '제3조(보고) 부서장은 …'처럼 본문에 붙어 나온 조 제목은 떼어 조 마디의 제목으로 세우고, 나머지는 그 조의 본문으로 둔다.
  - 항목(item) 기호는 단계가 정해져 있지 않아, 같은 제목 아래에서 '처음 본 종류'를 쌓는다:
    같은 종류가 다시 나오면 형제, 처음 보는 종류면 바로 위 항목의 자식.
  - 표·각주·그림은 마디가 되지 않는다. 표는 지금 마디에 매달고(나중에 따로 청크), 각주는 따로 모은다(나중에 언급한 청크에 붙임).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from knowledge.ingestion.chunkers.marks import LAW_ORDER, find_mark, split_inline_circled

SKIP_TYPES = {"page_header", "page_footer", "picture", "document_index", "form", "key_value_region"}
HEADING_TYPES = {"section_header", "title"}


@dataclass
class Piece:
    """청크에 들어갈 글 한 조각 (원래 항목 하나, 또는 그 일부)."""
    text: str
    el: int                       # 원래 elements 번호 (평가·추적용)
    pages: list
    kind: str = "text"            # text / list / table / caption
    table: dict | None = None     # 표면 파서 table 그대로
    intro: list = field(default_factory=list)   # 표 앞뒤 캡션·설명 문장 (표 청크로 옮겨 붙임)
    context: str = ""             # 표 바로 앞 문장 복사본 (검색용 글에만 붙임, 12-11)


@dataclass
class Node:
    family: str                   # doc / plain / root / law / item
    kind: str = ""
    label: str = ""               # 제목 줄 (item 은 기호)
    depth: int = 0                # plain·root: 제목 깊이
    order: int = 0                # law: 편0 장1 절2 관3 조4
    pieces: list = field(default_factory=list)
    children: list = field(default_factory=list)
    el: int | None = None         # 제목 줄이 나온 elements 번호
    pages: list = field(default_factory=list)

    @property
    def is_heading(self) -> bool:
        return self.family in ("plain", "root", "law")


@dataclass
class Tree:
    root: Node
    title: str
    footnotes: list               # [(element 번호, 글, 쪽)]


def _pages(el: dict) -> list:
    return list(el.get("pages") or ([el["page"]] if el.get("page") is not None else []))


def build_tree(elements: list[dict], fallback_title: str = "") -> Tree:
    root = Node("doc")
    stack = [root]                # 지금 열려 있는 마디들 (맨 끝이 글을 받을 마디)
    title = None
    footnotes = []

    def open_node(node: Node):
        """새 제목·항목 마디를 집안 규칙에 맞는 자리에 단다."""
        if node.family in ("plain", "root"):
            # 일반 제목·부칙: 자기보다 얕은 일반 제목 밑으로 (법령·항목 마디는 모두 닫는다)
            while len(stack) > 1 and not (stack[-1].family in ("plain", "root") and stack[-1].depth < node.depth):
                stack.pop()
        elif node.family == "law":
            # 편>장>절>관>조: 같은 단계 이하 법령 마디와 모든 항목을 닫는다 (일반 제목은 그대로 위에 둔다)
            while len(stack) > 1 and (stack[-1].family == "item" or (stack[-1].family == "law" and stack[-1].order >= node.order)):
                stack.pop()
        else:
            # 항목: 지금 제목 아래 열린 항목 중 같은 종류가 있으면 그 형제, 없으면 맨 끝 마디의 자식
            j = len(stack) - 1
            while j > 0 and stack[j].family == "item":
                if stack[j].kind == node.kind:
                    del stack[j:]
                    break
                j -= 1
        stack[-1].children.append(node)
        stack.append(node)

    for i, el in enumerate(elements):
        typ = el.get("type", "text")
        if typ in SKIP_TYPES:
            continue
        pages = _pages(el)
        if "table" in el:
            host = stack[-1]
            # (12-11) 상자 표(한 행·한 열이거나 글 든 칸 2개 이하: 제목 상자·안내 상자)는 값을 행·열로 나눠 담은 표가 아니다
            #   → 글 조각으로 다룬다. 표 청크로 따로 떨어지면 '1; 개 요'·'◈ (참가신청) …' 같은 짧은 청크가 혼자 남아
            #   맥락(행사 이름 등)을 잃었다 (v6 개발셋 k250080.hwpx). 글이면 같은 절의 앞뒤 글과 함께 담기고 짧으면 합쳐진다.
            box = _box_text(el["table"])
            if box is not None:
                if box:
                    host.pieces.append(Piece(box, i, pages, "text"))
                continue
            piece = Piece(el.get("text", ""), i, pages, "table", el["table"])
            # 바로 앞 조각이 짧은 캡션·안내 문장이면 표 청크로 옮긴다 ('<표 1> …', '… 다음과 같다:', '(단위: 원)')
            if host.pieces and host.pieces[-1].kind in ("text", "caption") and _is_table_intro(host.pieces[-1]):
                piece.intro.append(host.pieces.pop())
            # (12-11) 그 밖의 바로 앞 짧은 문장은 옮기지 않고 '문맥'으로 복사해 표 청크의 검색용 글 앞에 붙인다
            #   예: "◈ (개요) … 설명회를 총 2회 개최합니다." 다음의 회차·일시 표 — 표만으로는 무슨 일정인지 모른다
            elif host.pieces and host.pieces[-1].kind in ("text", "list") and len(host.pieces[-1].text) <= CONTEXT_MAX_CHARS:
                piece.context = host.pieces[-1].text
            host.pieces.append(piece)
            continue
        text = (el.get("text") or "").strip()
        if el.get("marker"):
            text = f"{el['marker']} {text}".strip()
        if not text:
            continue
        if typ == "footnote":
            footnotes.append((i, text, pages))
            continue
        if typ == "title" and title is None:
            title = text                              # 문서 제목: 마디가 아니라 모든 청크 경로 맨 앞에 붙는다
            continue
        if typ == "caption":
            host = stack[-1]
            # 표 바로 뒤 캡션은 그 표에 붙인다
            if host.pieces and host.pieces[-1].kind == "table":
                host.pieces[-1].intro.append(Piece(text, i, pages, "caption"))
            else:
                host.pieces.append(Piece(text, i, pages, "caption"))
            continue
        is_heading = typ in HEADING_TYPES
        kind = "list" if typ == "list_item" else "text"
        queue = split_inline_circled(text)
        while queue:
            part = queue.pop(0)
            mk = find_mark(part, is_heading)
            if mk and mk.family in ("root", "law"):
                if mk.family == "root":
                    open_node(Node("root", mk.kind, mk.label, depth=1, el=i, pages=pages))
                else:
                    open_node(Node("law", mk.kind, mk.label, order=LAW_ORDER[mk.kind], el=i, pages=pages))
                if mk.rest:
                    # 제목 뒤 본문('제3조(책임) ① … ② …')도 다시 기호를 본다 — 항이 붙어 나온 경우
                    queue[0:0] = split_inline_circled(mk.rest)
                    is_heading = False
            elif mk and mk.family == "item":
                open_node(Node("item", mk.kind, mk.label, el=i, pages=pages))
                stack[-1].pieces.append(Piece(part, i, pages, kind))      # 항목은 기호 포함 원문 그대로
            elif is_heading:
                depth = max(1, len(el.get("heading_path") or [part]))
                open_node(Node("plain", "heading", part, depth=depth, el=i, pages=pages))
            else:
                stack[-1].pieces.append(Piece(part, i, pages, kind))
    return Tree(root, title or fallback_title, footnotes)


CONTEXT_MAX_CHARS = 200     # 표 앞 문맥으로 복사할 문장 길이 상한


def _box_text(t: dict):
    """상자 표면 칸 글을 줄로 이은 글(빈 상자는 ''), 아니면 None. 정답 규칙의 레이아웃 표 정의와 같은 모양 기준."""
    cells = sorted((c for c in (t or {}).get("cells", []) if (c.get("text") or "").strip()), key=lambda c: (c["r"], c["c"]))
    R, C = (t or {}).get("rows") or 0, (t or {}).get("cols") or 0
    if not (R == 1 or C == 1 or len(cells) <= 2):
        return None
    return "\n".join(c["text"].strip() for c in cells)


def _is_table_intro(p: Piece) -> bool:
    t = p.text.strip()
    if p.kind == "caption":
        return True
    if len(t) > 80:
        return False
    return t.startswith(("<표", "[표", "〈표", "표 ", "(단위", "[단위", "<단위")) or t.endswith((":", "：", "같다.", "같음", "같습니다."))
