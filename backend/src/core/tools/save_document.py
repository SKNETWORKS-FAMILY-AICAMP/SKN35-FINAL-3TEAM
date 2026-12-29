"""자유 형식의 글을 문서로 만들어 문서함에 저장하는 도구 (save_document).

정해진 양식이 없는 글(보고서·요약·안내문)에 쓴다. 양식이 있으면 fill_document·fill_form 이 맡는다.
저장 모양은 다른 문서와 같은 공통 형식(blocks)이라 채팅 카드·문서함에서 같은 방법으로 PDF·DOCX 로 받는다.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from decimal import Decimal

from sqlalchemy.exc import SQLAlchemyError

from app.services.documents import new_document_id
from core.tools.contracts import ToolResult, ToolSpec
from core.tools.user_files import SAVE_FILE
from permission.contracts import ToolCall
from permission.store import load_permission_config

TITLE_CHARS = 200  # output_file.title 의 길이

_HEADING = re.compile(r"(#{1,6})\s+(.+)")
_BULLET = re.compile(r"\s*[-*•]\s+(.+)")
_TABLE_RULE = re.compile(r"\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?")  # 표 제목 줄 밑의 |---|---|
_ROW = re.compile(r"\|[^|]*\|.*\|")  # 양쪽이 | 로 닫힌 두 칸 이상의 줄
_TOTAL = re.compile(r"(전체\s*)?(합계|총계|총합|계)")
_SUBTOTAL = re.compile("소계|누계|합계|총계")
_NUMBER = re.compile(r"([+-]?\d[\d,]*(?:\.\d+)?)\s*[가-힣]{0,3}")  # 1,320 · 22대 · 3.5억원. %는 더해서 합계가 되지 않으니 뺀다
_EMPHASIS = re.compile(r"(\*\*|__|`)(.+?)\1")  # 내려받은 문서에 기호가 그대로 보이지 않게 뺀다


def _plain(text: str) -> str:
    return _EMPHASIS.sub(r"\2", text).strip()


def _cells(line: str) -> list[str]:
    return [_plain(cell) for cell in line.strip().strip("|").split("|")]


def text_blocks(body: str, title: str = "") -> list[dict]:
    """글 → 공통 문서 형식. '# 소제목', '- 목록', '| 표 |' 만 알아보고 나머지는 문단으로 둔다."""
    blocks: list[dict] = []
    lines = body.replace("\r\n", "\n").split("\n")
    paragraph: list[str] = []

    def close() -> None:
        if paragraph:
            blocks.append({"type": "paragraph", "text": "\n".join(paragraph)})
            paragraph.clear()

    index = 0
    while index < len(lines):
        line = lines[index].rstrip()
        index += 1
        if not line.strip() or line.startswith("```"):
            close()
        elif heading := _HEADING.fullmatch(line.strip()):
            close()
            text = _plain(heading[2])
            if blocks or text != title:  # 첫 줄에 제목을 또 적으면 두 번 나온다
                blocks.append({"type": "heading", "level": max(2, len(heading[1])), "text": text})
        elif bullet := _BULLET.fullmatch(line):
            close()
            if blocks and blocks[-1]["type"] == "list" and _BULLET.fullmatch(lines[index - 2]):
                blocks[-1]["items"].append(_plain(bullet[1]))
            else:
                blocks.append({"type": "list", "items": [_plain(bullet[1])]})
        elif "|" in line and index < len(lines) and "|" in lines[index] and (
                (ruled := bool(_TABLE_RULE.fullmatch(lines[index].strip())))
                or _ROW.fullmatch(line.strip()) and _ROW.fullmatch(lines[index].strip())):  # 모델이 |---| 줄을 자주 빼먹는다
            close()
            columns, rows = _cells(line), []
            index += ruled
            while index < len(lines) and "|" in lines[index]:
                row = _cells(lines[index])
                rows.append((row + [""] * len(columns))[:len(columns)])
                index += 1
            blocks.append({"type": "table", "columns": columns, "rows": rows})
        else:
            paragraph.append(_plain(line))
    close()
    return blocks


def wrong_totals(blocks: Sequence[dict]) -> list[str]:
    """표의 합계 줄·합계 칸 가운데 위(왼쪽) 숫자를 더한 값과 다른 것. 소계가 섞였거나 숫자가 아닌 칸이 있으면 따지지 않는다."""
    wrong: list[str] = []
    for table in (block for block in blocks if block["type"] == "table"):
        grid = [table["columns"], *table["rows"]]
        for lines in (grid, list(zip(*grid, strict=True))):  # 줄 방향, 칸 방향
            names, *items = lines
            if len(items) < 3 or not _TOTAL.fullmatch(items[-1][0]) or any(_SUBTOTAL.search(item[0]) for item in items[:-1]):
                continue
            for name, *cells in list(zip(names, *items, strict=True))[1:]:
                numbers = [found and Decimal(found[1].replace(",", "")) for found in map(_NUMBER.fullmatch, cells)]
                if None in numbers:
                    continue
                *parts, total = numbers
                if min(parts) >= 0 and 0 < total <= max(parts):
                    continue  # 평균·단가처럼 더하지 않는 칸
                rounding = Decimal(0) if all(part == int(part) for part in numbers) else Decimal(len(parts)) / 20
                if abs(sum(parts) - total) > rounding:
                    wrong.append(f"'{name}'의 {items[-1][0]}는 {sum(parts):,}인데 {total:,}(으)로 적혀 있습니다")
    return wrong


class SaveDocumentTool:
    def __init__(self, documents, max_chars: int, makes_file: Callable[[str], bool] = lambda name: False) -> None:
        """makes_file: 직원 폴더에 파일을 만드는 도구인지 (core/tools/user_files.py)."""
        self.documents, self.max_chars, self.makes_file = documents, max_chars, makes_file
        self.spec = ToolSpec(
            "save_document",
            "직접 쓴 글(보고서·요약·안내문·회의록 등)을 문서로 만들어 직원의 문서함에 저장합니다. 직원은 PDF·DOCX 로 내려받습니다. "
            "정해진 양식이 있는 문서면 이 도구 대신 양식을 채우는 도구를 씁니다. "
            "직원이 문서나 파일로 달라고 했을 때만 부르고, body 에는 줄이거나 가리키지 말고 완성된 글 전체를 넣습니다. "
            "소제목은 '## ', 목록은 '- ', 표는 '| 칸 | 칸 |' 으로 적습니다.",
            {"type": "object", "properties": {
                "title": {"type": "string", "description": "문서 제목 (예: 11월 민원 요약)"},
                "body": {"type": "string", "description": "문서에 들어갈 글 전체. 제목은 다시 적지 않는다"},
            }, "required": ["title", "body"]},
            "문서로 저장", "write", "문서")

    async def run(self, call: ToolCall) -> ToolResult:
        args = call.arguments or {}
        title, body = (value.strip() if isinstance(value, str) else "" for value in (args.get("title"), args.get("body")))
        if not title or not body:
            return ToolResult(call.call_id, False, "title(제목)과 body(글 전체)를 모두 넣어 주세요.")
        if len(body) > self.max_chars:
            return ToolResult(call.call_id, False, f"글이 너무 길어요 ({len(body):,}자). {self.max_chars:,}자까지 저장할 수 있으니 "
                                                   "나누어 저장해 주세요.")
        # 만든 엑셀을 저장해 달라고 했는데 같은 내용을 글로 옮겨 저장하던 것. 한 번만 되묻고, 글 문서도 필요해 다시 부르면 저장한다
        before = (call.context or {}).get("earlier_tools") or ()
        if any(map(self.makes_file, before)) and not {SAVE_FILE, self.spec.name} & set(before):
            return ToolResult(call.call_id, False, f"방금 만든 파일이 아직 문서함에 없습니다. 만든 파일은 {SAVE_FILE} 도구가 문서함에 저장합니다. "
                                                   "이 도구는 파일과 별도인 글 문서를 만들고, 한 번 더 부르면 저장합니다.")
        title = _plain(title)[:TITLE_CHARS]
        blocks = text_blocks(body, title)
        if not blocks:
            return ToolResult(call.call_id, False, "저장할 글이 없습니다. body 에 글 전체를 넣어 주세요.")
        wrong = wrong_totals(blocks)
        if wrong and self.spec.name not in before:
            return ToolResult(call.call_id, False, f"표의 합계가 맞지 않아 아직 저장하지 않았습니다. {'. '.join(wrong)}. 직원이 준 값이면 "
                                                   "그대로 두고, 직접 더한 값이면 고쳐서 한 번 더 부르세요.")
        customer = any(re.search(pattern, f"{title}\n{body}") for pattern in load_permission_config().mask_patterns.values())
        try:
            record = await self.documents.put({
                "document_id": new_document_id(), "owner_id": call.principal.user_id, "kind": "document",
                "has_customer_info": customer, "document": {"schema_version": 1, "title": title, "blocks": blocks},
            }, session_id=call.session_id)
        except (OSError, ValueError, SQLAlchemyError):
            return ToolResult(call.call_id, False, "문서를 저장하지 못했습니다. 잠시 뒤 다시 시도해 주세요.")
        data = {"document_id": record["document_id"], "document_title": title}
        warn = f" 다만 표의 합계가 맞지 않으니 직원에게 알려 주세요: {'. '.join(wrong)}." if wrong else ""
        return ToolResult(call.call_id, True, f"'{title}'을(를) 문서함에 저장했습니다. 직원은 채팅 답 아래 카드나 문서함에서 "
                                              f"PDF·DOCX 로 받습니다.{warn}", data=data)
