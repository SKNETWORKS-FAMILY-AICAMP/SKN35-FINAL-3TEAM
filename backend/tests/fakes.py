"""테스트용 가짜 모델·권한·감사."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from permission.contracts import AuditRecord, Decision, PermissionResult, ToolCall


class ScriptedChatModel(GenericFakeChatModel):
    """정해 둔 AIMessage 를 차례로 내는 모델. bind_tools 는 무시한다."""

    def bind_tools(self, tools: Any, **kwargs: Any) -> ScriptedChatModel:
        return self


def scripted(*messages: AIMessage) -> ScriptedChatModel:
    return ScriptedChatModel(messages=iter(messages))


def call_tool(name: str, args: dict, call_id: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id, "type": "tool_call"}])


class TableChecker:
    """툴 이름 → 결정. 표에 없으면 default."""

    def __init__(self, table: dict[str, Decision], default: Decision = Decision.DENY) -> None:
        self.table = table
        self.default = default
        self.calls: list[ToolCall] = []

    async def check(self, call: ToolCall) -> PermissionResult:
        self.calls.append(call)
        decision = self.table.get(call.tool_name, self.default)
        reason = "" if decision is Decision.ALLOW else f"test: {call.tool_name}"
        return PermissionResult(decision, reason=reason)


class ListAudit:
    def __init__(self) -> None:
        self.records: list[AuditRecord] = []

    async def log(self, record: AuditRecord) -> None:
        self.records.append(record)


def tool_names(records: Iterable[AuditRecord]) -> list[str]:
    return [r.call.tool_name for r in records]
