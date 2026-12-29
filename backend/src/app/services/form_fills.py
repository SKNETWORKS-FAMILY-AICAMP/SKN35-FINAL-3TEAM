"""대화로 채우는 중인 회사 양식. 도구(core/tools/fill_form.py)와 채팅 화면의 카드(routers/documents.py)가 같이 쓴다.

- 채우는 중인 상태(칸·주고받은 말)는 문서 저장소의 작업 기록(form_fill)에 둔다. 번호는 내 문서의 문서 번호와 같다.
- 문서는 하나만 만들고 바뀔 때마다 고쳐 쓴다. 확인받지 않은 값과 모르는 칸은 문서에 '확인 필요'로 적는다.
- 직원의 말은 모델이 옮겨 준 글이 아니라 이번 차례에 직원이 보낸 글을 그대로 읽는다.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal
from weakref import WeakValueDictionary

from langchain_core.language_models import BaseChatModel

from app.services.documents import DocumentStore, new_document_id
from app.services.file_forms import MIME, FileForm, fill_file
from app.services.form_dialogue import ASSISTANT, EMPLOYEE, ask, merge, plain_question, read_turn, to_ask
from app.services.form_preview import preview
from core.config import load_yaml
from core.models import build_chat_model, load_catalog

UNKNOWN_TEXT = "확인 필요"
Answer = Literal["right", "wrong", "blank", "unknown"]
# 확인받는 까닭 → 직원에게 보일 말. 여기 없는 까닭은 들은 말을 보여 준다
NOTES = {"prose": "AI가 문장으로 쓴 칸이에요. 뜻이 맞는지 읽어 주세요.",
         "row_changed": "같은 줄의 다른 값이 바뀌어서 다시 여쭤봐요."}


@dataclass(frozen=True)
class FillReport:
    """도구 한 번의 결과."""

    fill: dict[str, Any]
    title: str
    file_name: str
    view: dict[str, Any]
    notes: list[str]  # 이번에 바뀐 것 (직원에게 할 말)


def form_model() -> BaseChatModel:
    spec = load_catalog().get(load_yaml("fill_form.yaml").get("model_id"))
    if spec.external:
        raise ValueError("양식 채우기에는 외부 모델을 쓸 수 없습니다 (fill_form.yaml model_id).")
    return build_chat_model(spec)


class FormFills:
    def __init__(self, documents: DocumentStore, forms: Mapping[str, FileForm], settings: Mapping[str, Any] | None = None,
                 model: Callable[[], BaseChatModel] = form_model, today: Callable[[], date] = date.today) -> None:
        self.documents, self.forms = documents, dict(forms)
        self.settings = dict(settings or load_yaml("fill_form.yaml"))
        self._make_model, self._model, self.today = model, None, today
        self._locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()

    @property
    def model(self) -> BaseChatModel:
        if self._model is None:
            self._model = self._make_model()
        return self._model

    def _lock(self, key: str) -> asyncio.Lock:
        lock = self._locks.get(key)
        if lock is None:
            lock = self._locks[key] = asyncio.Lock()
        return lock

    # ── 저장 ──

    @staticmethod
    def _session_key(session_id: str, form_id: str) -> str:
        return hashlib.sha256(f"{session_id}:{form_id}".encode()).hexdigest()[:32]

    async def _load(self, owner: str, document_id: str) -> dict[str, Any] | None:
        fill = await self.documents.get_record("form_fill", document_id, owner)
        return fill if fill and fill.get("form_id") in self.forms else None

    async def _save(self, owner: str, fill: dict[str, Any]) -> None:
        """상태를 적고, 내 문서의 초안 파일을 같은 번호로 고쳐 쓴다."""
        form = self.forms[fill["form_id"]]
        content = await asyncio.to_thread(self._file, form, fill)
        name = f"{form.title}.{form.kind}"
        await self.documents.replace({
            "document_id": fill["document_id"], "owner_id": owner, "kind": "file", "title": form.title,
            "file": {"name": name, "mime": MIME[form.kind], "base64": base64.b64encode(content).decode("ascii")},
            "document": {"title": form.title, "blocks": [{"type": "text", "text": f"{name} ({len(content):,} 바이트)"}]},
        }, session_id=fill["session_id"])
        await self.documents.put_record("form_fill", fill["document_id"], owner, fill)

    @staticmethod
    def _file(form: FileForm, fill: Mapping[str, Any]) -> bytes:
        values = {}
        for name, cell in fill["cells"].items():
            if cell["status"] == "filled":
                values[name] = cell["value"]
            elif cell["status"] != "blank" and not form.by_name[name].choices:
                values[name] = UNKNOWN_TEXT
        return fill_file(form, values)

    # ── 직원의 말 ──

    async def started(self, owner: str, session_id: str, form_id: str) -> bool:
        """이 대화에서 이미 채우고 있는 양식인지."""
        return bool(await self.documents.get_record("form_session", self._session_key(session_id, form_id), owner))

    async def say(self, owner: str, session_id: str, form_id: str, text: str, *,
                  earlier: Sequence[str] = ()) -> FillReport:
        """이번 말을 읽어 양식을 채운다. earlier: 이 대화에서 직원이 앞서 한 말 (오래된 것부터)."""
        form, key = self.forms[form_id], self._session_key(session_id, form_id)
        turn = [len(earlier), text]  # 대화에서 몇 번째로 한 어떤 말인지
        async with self._lock(key):
            link = await self.documents.get_record("form_session", key, owner) or {}
            fill = await self._load(owner, link["document_id"]) if link else None
            if fill and await self.documents.get(owner, fill["document_id"]) is None:
                fill = None  # 직원이 내 문서에서 지웠다 → 새로 시작한다
            first = fill is None
            fill = fill or {"document_id": new_document_id(), "form_id": form_id, "session_id": session_id,
                            "talk": [], "cells": {}, "overflow": [], "questions": {}, "turn": None, "notes": []}
            if first:
                await self.documents.put_record("form_session", key, owner, {"document_id": fill["document_id"]})
            if fill["turn"] != turn:  # 모델이 한 차례에 두 번 불러도 같은 말을 두 번 읽지 않는다
                async with self._lock(fill["document_id"]):
                    if not first:  # 기다리는 동안 화면에서 누른 답을 덮지 않게 다시 읽는다
                        fill = await self._load(owner, fill["document_id"]) or fill
                    await self._read(form, fill, text, earlier, first)
                    fill["turn"] = turn
                    await self._save(owner, fill)
        return FillReport(fill, form.title, f"{form.title}.{form.kind}", self._view(form, fill), fill["notes"])

    async def _read(self, form: FileForm, fill: dict[str, Any], text: str, earlier: Sequence[str], first: bool) -> None:
        cells, settings, today = fill["cells"], self.settings, self.today()
        limit = settings["message_chars"]
        missed = _not_read(earlier, [said for who, said in fill["talk"] if who == EMPLOYEE])
        fill["talk"] += [[EMPLOYEE, said[:limit]] for said in missed[-settings["earlier_messages"]:]]
        fill["talk"].append([EMPLOYEE, text[:limit]])
        before = {name: cell["value"] for name, cell in cells.items() if cell["value"]}
        turn = await read_turn(self.model, form, settings["record_prompt"], today, fill["talk"], cells,
                               extra_rows=settings["extra_rows"], first=first)
        merge(form, cells, turn, fill["talk"], today)
        fill["overflow"] += [item for item in turn.overflow if item not in fill["overflow"]]

        asks = to_ask(form, cells)[: settings["questions_at_once"]]
        questions = await ask(self.model, form, settings["question_prompt"], asks, cells)
        fill["questions"] |= {item["name"]: question for item, question in zip(asks, questions, strict=True)}

        changed = [f"{name} {old} → {cells[name]['value']}" for name, old in before.items()
                   if cells[name]["value"] and cells[name]["value"] != old]
        marked = {status: [name for name in names if cells[name]["status"] == status]
                  for status, names in (("blank", turn.blank), ("unknown", turn.unknown))}
        filled = sum(bool(cell["value"]) for cell in cells.values())
        fill["notes"] = [note for note in (
            "이번 말씀에서는 양식에 적을 내용을 찾지 못했어요." if turn.empty else f"말씀하신 내용을 적었어요. 지금까지 {filled}칸을 채웠어요.",
            changed and "바꾼 칸: " + ", ".join(changed),
            marked["blank"] and "비워 두기로 한 칸: " + _some(marked["blank"]),
            marked["unknown"] and f"'{UNKNOWN_TEXT}'로 표시한 칸: " + _some(marked["unknown"]),
            turn.overflow and "양식에 자리가 모자라 넣지 못한 것: " + ", ".join(turn.overflow),
            turn.unplaced and "어느 칸에 적을지 몰라 넣지 못한 말씀: " + " / ".join(f"“{said}”" for said in turn.unplaced),
        ) if note]
        fill["talk"].append([ASSISTANT, "\n".join([*fill["notes"], *questions])])

    # ── 화면 ──

    async def view(self, owner: str, document_id: str) -> dict[str, Any] | None:
        fill = await self._load(owner, document_id)
        return await asyncio.to_thread(self._view, self.forms[fill["form_id"]], fill) if fill else None

    async def answer(self, owner: str, document_id: str, names: Sequence[str], answer: Answer) -> dict[str, Any] | None:
        """카드의 단추. right·wrong: 적어 둔 값이 맞는지, blank: 비워 두기, unknown: 모르겠어요."""
        async with self._lock(document_id):
            fill = await self._load(owner, document_id)
            if fill is None or await self.documents.get(owner, document_id) is None:
                return None
            form, cells = self.forms[fill["form_id"]], fill["cells"]
            for name in (name for name in names if name in form.by_name):
                if answer == "right" and name in cells:
                    cells[name] = {**cells[name], "status": "filled", "why": []}
                elif answer == "wrong":
                    cells.pop(name, None)
                elif answer in ("blank", "unknown"):
                    cells[name] = {"value": "", "heard": "", "status": answer, "why": []}
            await self._save(owner, fill)
        return await asyncio.to_thread(self._view, form, fill)

    def _view(self, form: FileForm, fill: Mapping[str, Any]) -> dict[str, Any]:
        cells, asks = fill["cells"], to_ask(form, fill["cells"])
        now = asks[: self.settings["questions_at_once"]]
        checks = [{"name": name, "value": cell["value"], "note": _note(cell)}
                  for name in form.by_name if (cell := cells.get(name)) and cell["status"] == "check"]
        return {
            "document_id": fill["document_id"], "title": form.title, "file_kind": form.kind,
            "filled": sum(bool(cell["value"]) for cell in cells.values()), "checks": checks,
            "questions": [{"cells": item["cells"], "text": _question(item, fill["questions"])}
                          for item in now],
            "more_questions": len(asks) - len(now), "overflow": fill["overflow"],
            "html": preview(form, cells, {name for item in now for name in item["cells"]}, UNKNOWN_TEXT),
        }


def _question(item: Mapping[str, Any], written: Mapping[str, str]) -> str:
    """모델이 써 둔 질문. 단추로 칸이 도로 비어 묶음이 달라졌으면 앞서 쓴 질문에 남은 칸만 덧붙인다."""
    if text := written.get(item["name"]):
        return text
    parts, left = [], list(item["cells"])
    for name, text in written.items():
        cells = name.split(", ")
        if set(cells) <= set(left):
            parts.append(text)
            left = [cell for cell in left if cell not in cells]
    return " ".join([*parts, *([plain_question({"name": ", ".join(left)})] if left else [])])


def _some(names: Sequence[str], limit: int = 6) -> str:
    return ", ".join(names[:limit]) + (f" 등 {len(names)}칸" if len(names) > limit else "")


def _note(cell: Mapping[str, Any]) -> str:
    found = next((note for why, note in NOTES.items() if why in cell["why"]), None)
    return found or (f"“{cell['heard']}” 하신 말을 보고 적었어요." if cell["heard"] else "")


def _not_read(earlier: Sequence[str], read: Sequence[str]) -> list[str]:
    """앞서 한 말 가운데 아직 양식에 옮기지 않은 것 (마지막으로 읽은 말 뒤부터)."""
    if not read:
        return list(earlier)
    last = next((number for number in range(len(earlier) - 1, -1, -1) if earlier[number].startswith(read[-1])), None)
    return [] if last is None else list(earlier[last + 1:])
