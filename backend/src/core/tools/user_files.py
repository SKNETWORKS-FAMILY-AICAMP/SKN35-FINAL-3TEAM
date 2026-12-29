"""직원별 폴더를 쓰는 외부 MCP (엑셀 등). 설정은 config/tools.yaml 의 user_folders.

- 그 서버 도구의 파일 경로 인자를 로그인한 직원 폴더(<공유 폴더>/<사번>/) 안으로 고정한다.
  절대 경로·상위 폴더(..)는 막고, 목록 도구는 내 폴더만 보게 한다. 결과에서도 사번 폴더 이름은 뺀다.
- 있던 값을 바꾸는 도구는 승인을 요청하기 전에 그 자리의 지금 값을 읽어 승인 카드에 보인다 (preview).
- 만든 파일은 save_file_to_documents 로 문서함에 저장해 내려받는다.
  백엔드와 MCP 서버가 같은 폴더를 본다 (dir_env 환경변수, 상대 경로면 저장소 루트 기준).
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any

from openpyxl.utils.cell import get_column_letter, range_boundaries

from app.services.documents import new_document_id
from core.tools.contracts import ApprovalPreview, Tool, ToolResult, ToolSpec
from permission.contracts import ToolCall

log = logging.getLogger(__name__)
_USER_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
SAVE_FILE = "save_file_to_documents"
_NUMBER = re.compile(r"-?(?:0|[1-9]\d*|[1-9]\d{0,2}(?:,\d{3})+)(?:\.\d+)?")  # 0 으로 시작하는 번호(007)는 숫자가 아니다
SQUEEZED = ("아직 쓰지 않았어요. 한 칸에 '{}'가 함께 들어 있어요. 직원의 요청을 다시 보고 하나를 고르세요. "
            "(1) 직원이 한 칸에 함께 적으라고 했으면 같은 표를 그대로 다시 보내면 저장돼요. "
            "(2) 제목마다 값이 하나씩인 표면 칸마다 값을 하나씩 나눠 첫 줄부터 다시 적으세요.")
BAD_PATH = "파일 경로는 내 작업 폴더 안의 상대 경로(예: 보고서.xlsx)로만 쓸 수 있어요."


@dataclass(frozen=True)
class UserFolder:
    server: str  # 외부 MCP 서버 이름 (도구 이름 앞부분 "<server>__")
    root: Path  # MCP 서버의 작업 폴더. 직원 폴더는 그 아래 <사번>/
    path_args: tuple[str, ...]  # 파일 경로 인자: 있으면 직원 폴더 안으로 옮긴다
    folder_args: tuple[str, ...]  # 폴더 인자: 비어 있어도 직원 폴더로 채운다 (목록이 남의 폴더를 보지 않게)
    file_types: dict[str, str]  # 문서함에 저장할 수 있는 확장자 → MIME
    preview: dict[str, Any] | None = None  # 승인 전에 지금 값을 읽는 방법 (tools.yaml 의 preview)
    makers: tuple[str, ...] = ()  # 파일을 만들거나 고치는 도구 (서버 이름을 뺀 이름)
    cells: dict[str, Any] | None = None  # 칸 값을 적는 도구와 인자 (tools.yaml 의 cells)
    alone: tuple[str, ...] = ()  # 이 폴더의 다른 도구보다 먼저 끝나야 하는 도구 (서버 이름을 뺀 이름)

    def owns(self, tool_name: str) -> bool:
        return tool_name.startswith(f"{self.server}__")

    def makes_file(self, tool_name: str) -> bool:
        return self.owns(tool_name) and tool_name.removeprefix(f"{self.server}__") in self.makers

    def inside(self, user_id: str, value: Any) -> str:
        """모델이 준 경로 → '<사번>/<경로>'. 이미 사번으로 시작하면 한 번만 붙인다."""
        if not _USER_ID.fullmatch(user_id or ""):
            raise ValueError("사용자 ID 형식이 아닙니다.")
        raw = str(value or "").replace("\\", "/").strip()
        path = PurePosixPath(raw)
        if path.is_absolute() or re.match(r"^[A-Za-z]:", raw) or ".." in path.parts:
            raise ValueError(BAD_PATH)
        parts = [p for p in path.parts if p not in ("", ".")]
        if parts and parts[0] == user_id:
            parts = parts[1:]
        return "/".join([user_id, *parts])

    def arguments(self, user_id: str, arguments: dict, accepts: set[str]) -> dict:
        """accepts: 그 도구가 받는 인자 이름 (스키마). 폴더 인자는 받는 도구에만 채운다."""
        out = dict(arguments)
        for name in self.path_args:
            if out.get(name) not in (None, ""):
                out[name] = self.inside(user_id, out[name])
        for name in self.folder_args:
            if name in accepts:
                out[name] = self.inside(user_id, out.get(name))
        return out

    def hide(self, user_id: str, text: str) -> str:
        """결과 글에서 공유 폴더 위치와 사번 폴더 이름을 뺀다 (모델·직원은 내 폴더 기준 경로만 본다)."""
        return text.replace(f"{self.root.resolve()}/", "").replace(f"{user_id}/", "")

    def user_dir(self, user_id: str) -> Path:
        return self.root / self.inside(user_id, "")


def user_folders(config: dict, base: Path) -> dict[str, UserFolder]:
    """tools.yaml 의 user_folders → {서버 이름: UserFolder}. 폴더 환경변수가 비어 있으면 그 서버는 뺀다."""
    folders = {}
    for server, entry in (config or {}).items():
        raw = os.environ.get(entry["dir_env"], "").strip()
        if not raw:
            log.warning("직원별 폴더 '%s': %s 가 비어 있어 건너뜀", server, entry["dir_env"])
            continue
        root = Path(raw) if Path(raw).is_absolute() else base / raw
        folders[server] = UserFolder(server, root, tuple(entry.get("path_args") or ()),
                                     tuple(entry.get("folder_args") or ()), dict(entry.get("file_types") or {}),
                                     entry.get("preview"), tuple(entry.get("makers") or ()),
                                     entry.get("cells"), tuple(entry.get("alone") or ()))
    return folders


def _numbers(value: Any) -> list[str]:
    """한 칸에 이어 적은 숫자들 ('30, 28' → 30 과 28, '1,250, 30' → 1,250 과 30). 숫자 하나이거나 다른 글자면 빈 목록."""
    if not isinstance(value, str) or _NUMBER.fullmatch(value):
        return []
    for mark in (r",\s+", r",\s*"):
        found = re.split(mark, value)
        if len(found) > 1 and all(map(_NUMBER.fullmatch, found)):
            return found
    return []


def squeezed_cell(rows: list[list]) -> str | None:
    """여러 숫자가 한 칸에 몰린 값 ('30, 28'). 오른쪽 칸이 비었거나 같은 숫자가 또 적혔을 때, 한 줄에 그런 칸이 둘 이상일 때만
    잘못으로 본다 (비고에 적은 '1, 3' 은 둔다)."""
    width = max(map(len, rows), default=0)
    for row in rows:
        squeezed = [i for i, value in enumerate(row) if _numbers(value)]
        for i in squeezed:
            right = row[i + 1] if i + 1 < len(row) else None
            if len(squeezed) > 1 or (i < width - 1 and (right in (None, "") or str(right) in _numbers(row[i]))):
                return row[i]
    return None


def split_cells(rows: list[list]) -> list[list] | None:
    """뒤 숫자를 옆 칸에 또 적은 줄들 ('30, 28' | 28) 을 칸마다 하나씩으로 (30 | 28). 두 줄 이상이 모두 그럴 때만 고치고 아니면 None:
    옆 칸이 비었거나 다른 값이면 '1, 3' 이 원래 한 칸일 수도, 다른 줄 값이 섞였을 수도 있다."""
    done, fixed = [], 0
    for n, row in enumerate(rows):
        squeezed = [i for i, value in enumerate(row) if _numbers(value)]
        if not squeezed:  # 제목 줄과 합계 수식 줄 말고 제대로 적은 줄이 섞여 있으면 우연히 같은 값일 수 있다
            if n and any(value not in (None, "") and not str(value).startswith("=") for value in row[1:]):
                return None
            done.append(row)
            continue
        at, numbers = squeezed[0], _numbers(row[squeezed[0]])
        if len(squeezed) > 1 or [str(value) for value in row[at + 1:at + len(numbers)]] != numbers[1:]:
            return None
        done.append([*row[:at], numbers[0], *row[at + 1:]])
        fixed += 1
    return done if fixed > 1 else None


def typed(rows: list[list], text_digits: int) -> tuple[list[list], int]:
    """글자로 적은 숫자를 엑셀에 직접 칠 때처럼 숫자로 → (바꾼 줄들, 바꾼 칸 수)."""
    changed = 0

    def cell(value: Any) -> Any:
        nonlocal changed
        if not isinstance(value, str) or not _NUMBER.fullmatch(value) or (value.isdigit() and len(value) >= text_digits):
            return value
        changed += 1
        plain = value.replace(",", "")
        return float(plain) if "." in plain else int(plain)

    return [[cell(value) for value in row] for row in rows], changed


def target_range(args: dict) -> str | None:
    """도구 인자 → 값이 바뀌는 칸 범위. None 이면 시트 전체."""
    at, area = args.get("at"), args.get("range")
    if at:  # 시작 칸부터 넣는다: 넣을 행들(rows) 또는 복사할 범위(range)의 크기만큼
        left, top, *_ = range_boundaries(at)
        if rows := args.get("rows"):
            height, width = len(rows), max(map(len, rows))
        else:
            x1, y1, x2, y2 = range_boundaries(area)
            height, width = y2 - y1 + 1, x2 - x1 + 1
            if args.get("transpose"):
                height, width = width, height
        return f"{get_column_letter(left)}{top}:{get_column_letter(left + width - 1)}{top + height - 1}"
    if axis := args.get("axis"):  # 행·열 지우기
        first, last = int(args["start"]), int(args["start"]) + int(args.get("count") or 1) - 1
        return f"{first}:{last}" if axis == "rows" else f"{get_column_letter(first)}:{get_column_letter(last)}"
    return area


class UserFolderTool:
    """외부 MCP 도구를 감싸 파일 경로를 직원 폴더 안으로 고정한다."""

    def __init__(self, tool: Tool, folder: UserFolder) -> None:
        self.spec, self.tool, self.folder = tool.spec, tool, folder
        self.accepts = set((tool.spec.parameters or {}).get("properties") or {})
        name = tool.spec.name.removeprefix(f"{folder.server}__")
        self.alone = name in folder.alone
        self.cells = ((folder.cells or {}).get("args") or {}).get(name)  # 칸 값이 든 인자
        self.asked: dict[str, list[list]] = {}  # 대화 → 한 칸에 몰린 값이 맞는지 되물은 표

    async def approval_preview(self, call: ToolCall) -> ApprovalPreview | None:
        how, args = self.folder.preview, call.arguments or {}
        sheet = args.get("to_sheet") or args.get("sheet")
        if not how or not sheet or self.spec.name.removeprefix(f"{self.folder.server}__") not in how["tools"]:
            return None
        area = target_range(args)
        reply = await self.tool.server.call(how["reader"], {
            "path": self.folder.inside(call.principal.user_id, args.get("path")), "sheet": sheet,
            "max_cells": how["max_cells"], **({"range": area} if area else {})})
        if not reply.ok or not isinstance(reply.data, dict):
            raise ValueError("지금 값을 읽지 못했습니다.")
        values, more, formulas = (reply.data.get(key) for key in ("values", "next_range", "uncalculated"))
        notes = [how[text] for text, on in (("more_text", more), ("formula_text", formulas)) if on]
        if not notes and not any(cell not in (None, "") for row in values or [] for cell in row):
            return {"title": how["title"], "items": {}, "note": how["empty_text"]}
        return {"title": how["title"], "items": {f"{sheet} {reply.data.get('range') or ''}".strip(): values},
                "note": " ".join(notes) or None}

    async def run(self, call: ToolCall) -> ToolResult:
        user = call.principal.user_id
        try:
            arguments = self.folder.arguments(user, call.arguments or {}, self.accepts)
            self.folder.user_dir(user).mkdir(parents=True, exist_ok=True)
        except ValueError as error:
            return ToolResult(call.call_id, False, str(error))
        except OSError:
            log.warning("직원 폴더를 만들지 못함 (%s)", self.folder.server, exc_info=True)
        notes, rows = [], arguments.get(self.cells) if self.cells else None
        if isinstance(rows, list) and all(isinstance(row, list) for row in rows):
            table = [["" if value is None else value for value in row] for row in rows]
            resent = self.asked.pop(call.session_id, None) == table  # 되물은 표가 그대로 다시 왔다: 원래 한 칸에 함께 적을 값이다
            squeezed = None if resent else squeezed_cell(rows)
            if squeezed and (rows := split_cells(rows)) is None:
                self.asked[call.session_id] = table
                return ToolResult(call.call_id, False, SQUEEZED.format(squeezed))
            if squeezed:
                notes.append(f"한 칸에 이어 적고 옆 칸에 또 적은 숫자('{squeezed}')는 칸마다 하나씩 넣었어요.")
            arguments[self.cells], changed = typed(rows, self.folder.cells["text_digits"])
            if changed:
                notes.append(f"글자로 적힌 숫자 {changed}개는 숫자로 넣었어요.")
        result = await self.tool.run(replace(call, arguments=arguments))
        if notes and result.ok:
            result = replace(result, content=f"{result.content}\n({' '.join(notes)})")
        data = result.data
        if data is not None:
            data = json.loads(self.folder.hide(user, json.dumps(data, ensure_ascii=False)))
        return replace(result, content=self.folder.hide(user, result.content), data=data)


def wrap_user_folder(tool: Tool, folders: dict[str, UserFolder]) -> Tool:
    folder = next((f for f in folders.values() if f.owns(tool.spec.name)), None)
    return tool if folder is None else UserFolderTool(tool, folder)


class SaveFileTool:
    """직원 폴더에서 만든 파일을 문서함에 저장한다. 문서함에서 받은 그대로 내려받는다."""

    alone = True  # 쓰기·서식이 다 끝난 다음에 저장한다

    def __init__(self, folders: dict[str, UserFolder], documents, max_bytes: int) -> None:
        self.folders, self.documents, self.max_bytes = folders, documents, max_bytes
        types = sorted({t for f in folders.values() for t in f.file_types})
        self.spec = ToolSpec(
            SAVE_FILE,
            f"작업 폴더에서 만든 파일({', '.join(types)})을 직원의 문서함에 저장한다. 직원은 문서함에서 내려받는다. "
            "쓰기·서식·차트가 모두 끝난 다음 차례에 이 도구만 한 번 부른다 (다른 도구와 같은 차례에 부르지 않는다).",
            {"type": "object", "properties": {
                "source": {"type": "string", "enum": sorted(folders), "description": "파일을 만든 도구 묶음"},
                "path": {"type": "string", "description": "작업 폴더 안의 파일 경로 (예: 보고서.xlsx)"},
                "title": {"type": "string", "description": "문서함에 보일 이름 (비우면 파일 이름)"},
            }, "required": ["source", "path"]},
            "만든 파일 문서함에 저장", "write", "문서")  # "외부 MCP" 영역은 서버 시작 때 DB 기준으로 다시 만들어져 빠진다

    async def run(self, call: ToolCall) -> ToolResult:
        args, user = call.arguments or {}, call.principal.user_id
        folder = self.folders.get(str(args.get("source") or ""))
        if folder is None:
            return ToolResult(call.call_id, False, f"source 는 {', '.join(sorted(self.folders))} 중 하나여야 해요.")
        try:
            file = folder.root / folder.inside(user, args.get("path"))
        except ValueError as error:
            return ToolResult(call.call_id, False, str(error))
        # 같은 차례의 도구는 동시에 돌아, 함께 부른 쓰기·서식이 저장 뒤에 끝날 수 있다 → 다 끝난 다음 차례에 다시 부르게 한다
        busy = [name for name in (call.context or {}).get("turn_tools") or () if folder.owns(name)]
        if busy:
            return ToolResult(call.call_id, False, f"같은 차례에 부른 {', '.join(busy)} 가 아직 끝나지 않아 저장하지 않았어요. "
                                                   "그 도구가 끝난 다음 차례에 이 도구만 부르면 마지막 내용이 저장돼요.")
        mime = folder.file_types.get(file.suffix.lower())
        if mime is None:
            return ToolResult(call.call_id, False, f"저장할 수 있는 파일은 {', '.join(folder.file_types)} 이에요.")
        try:
            # 링크로 직원 폴더 밖을 가리키는 파일은 읽지 않는다
            if not file.resolve().is_relative_to(folder.user_dir(user).resolve()) or not file.is_file():
                return ToolResult(call.call_id, False, "작업 폴더에서 그 파일을 찾지 못했어요. 경로를 확인해 주세요.")
            if file.stat().st_size > self.max_bytes:
                return ToolResult(call.call_id, False, f"파일이 너무 커요 ({self.max_bytes // 1024 // 1024}MB 까지).")
            content = file.read_bytes()
        except OSError:
            log.warning("직원 파일을 읽지 못함", exc_info=True)
            return ToolResult(call.call_id, False, "파일을 읽지 못했어요.")
        title = str(args.get("title") or "").strip()[:200] or file.name
        record = await self.documents.put({
            "document_id": new_document_id(), "owner_id": user, "kind": "file", "title": title,
            "file": {"name": file.name, "mime": mime, "base64": base64.b64encode(content).decode("ascii")},
            "document": {"title": title, "blocks": [{"type": "text", "text": f"{file.name} ({len(content):,} 바이트)"}]},
        }, session_id=call.session_id)
        data = {"document_id": record["document_id"], "document_title": title, "file_name": file.name}
        return ToolResult(call.call_id, True, f"'{title}'을(를) 문서함에 저장했어요. 직원은 채팅 답 아래 카드나 문서함에서 "
                                              "내려받아요.", data=data)
