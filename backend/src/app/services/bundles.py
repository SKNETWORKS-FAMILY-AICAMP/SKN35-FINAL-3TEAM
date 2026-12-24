"""데이터 묶음(contracts/data.py) 검사·보관과, 조회 도구 결과를 묶음으로 보관하는 도구 감싸기.

- is_bundle / check_bundle: 형식 검사. 숫자 칸은 숫자여야 하고 표는 행(dict) 목록이어야 한다.
- RecordBundleStore: 문서 저장소의 작업 기록(put_record/get_record, kind="bundles")에 요청자 소유로 보관한다.
- BundleRecordingTool: 어떤 도구든 감싼다. 성공한 결과가 묶음이면 보관하고 bundle_id·source_tool 을 붙여 돌려준다.
  묶음이 아니면 결과를 그대로 둔다. 그래서 컨테이너가 모든 도구를 감싸도 된다 (업무별 설정 없이).
"""

from __future__ import annotations

import json
import logging
from typing import Any
from uuid import uuid4

from core.tools.data import BUNDLE_KIND, DataBundle
from core.tools.contracts import ToolResult
from permission.contracts import ToolCall

log = logging.getLogger(__name__)

NUMBER_FIELDS = ("previous", "change", "change_pct", "period_first", "period_change", "period_change_pct")
MAX_ITEMS = 200
MAX_ROWS = 2000


def is_bundle(data: Any) -> bool:
    return isinstance(data, dict) and data.get("kind") == BUNDLE_KIND


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def check_bundle(data: Any) -> list[str]:
    """형식 문제 목록 (빈 목록이면 통과)."""
    if not is_bundle(data):
        return ["kind 가 data_bundle 이 아닙니다"]
    problems = []
    for name in ("source", "as_of"):
        if not isinstance(data.get(name), str) or not data[name].strip():
            problems.append(f"{name} 가 비었습니다")
    items = data.get("items", [])
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        problems.append(f"items 는 {MAX_ITEMS}개 이하 목록이어야 합니다")
        items = []
    keys = set()
    for index, item in enumerate(items):
        if not isinstance(item, dict) or not isinstance(item.get("key"), str) or not item["key"]:
            problems.append(f"items[{index}] 에 key 가 없습니다")
            continue
        if item["key"] in keys:
            problems.append(f"items 의 key {item['key']!r} 가 겹칩니다")
        keys.add(item["key"])
        for name in NUMBER_FIELDS:
            if item.get(name) is not None and not _is_number(item[name]):
                problems.append(f"items[{item['key']}].{name} 는 숫자여야 합니다")
    tables = data.get("tables", {})
    if not isinstance(tables, dict):
        problems.append("tables 는 이름 → 행 목록이어야 합니다")
    else:
        for name, rows in tables.items():
            if not isinstance(rows, list) or len(rows) > MAX_ROWS or not all(isinstance(r, dict) for r in rows):
                problems.append(f"tables.{name} 는 {MAX_ROWS}개 이하 행(dict) 목록이어야 합니다")
    if not isinstance(data.get("notes", []), list):
        problems.append("notes 는 목록이어야 합니다")
    return problems


class RecordBundleStore:
    """문서 저장소(DocumentStore·DbDocumentStore)의 작업 기록에 묶음을 보관한다. 요청자 소유만 읽힌다."""

    KIND = "bundles"

    def __init__(self, documents) -> None:
        self.documents = documents

    async def put_bundle(self, owner_id: str, bundle: DataBundle) -> str:
        bundle_id = uuid4().hex
        await self.documents.put_record(self.KIND, bundle_id, owner_id, {**bundle, "bundle_id": bundle_id, "id": bundle_id})
        return bundle_id

    async def get_bundle(self, owner_id: str, bundle_id: str) -> DataBundle | None:
        found = await self.documents.get_record(self.KIND, bundle_id, owner_id)
        if not is_bundle(found):
            return None
        return {k: v for k, v in found.items() if k not in ("id", "owner_user_id")}


class BundleRecordingTool:
    """도구 감싸기: 성공한 결과가 데이터 묶음이면 보관하고 bundle_id 를 붙인다. 그 밖에는 원래 도구와 같다."""

    def __init__(self, tool, store) -> None:
        self.tool = tool
        self.store = store
        self.spec = tool.spec

    def __getattr__(self, name):  # 원래 도구의 다른 속성(parse_bytes 등)을 그대로 쓴다
        return getattr(self.tool, name)

    async def run(self, call: ToolCall) -> ToolResult:
        result = await self.tool.run(call)
        if not result.ok:
            return result
        data = result.data
        if not is_bundle(data):
            try:
                data = json.loads(result.content)
            except (TypeError, ValueError):
                return result
            if not is_bundle(data):
                return result
        problems = check_bundle(data)
        if problems:
            log.warning("%s 의 데이터 묶음 형식이 맞지 않아 보관하지 않습니다: %s", self.spec.name, problems)
            return result
        bundle = {**data, "source_tool": self.spec.name}
        bundle.pop("bundle_id", None)
        try:
            bundle_id = await self.store.put_bundle(call.principal.user_id, bundle)
        except Exception:
            log.warning("%s 의 데이터 묶음을 보관하지 못했습니다", self.spec.name, exc_info=True)
            return result
        payload = {**bundle, "bundle_id": bundle_id}
        return ToolResult(result.call_id, True, json.dumps(payload, ensure_ascii=False), data=payload)
