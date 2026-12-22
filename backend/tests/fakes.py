"""테스트용 가짜 모델·권한·감사."""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import BaseTool, tool

from core.models import ModelCatalog, ModelSpec
from core.tools.contracts import ToolResult, ToolSpec
from permission.contracts import AuditRecord, Decision, PermissionResult, ToolCall


def test_catalog() -> ModelCatalog:
    """테스트용 모델 목록: main(사내, 기본) · sub(사내) · ext · ext3(외부)."""
    common = {"label": "", "model_env": "", "api_key_env": ""}
    return ModelCatalog(
        default="main",
        models={
            "main": ModelSpec(id="main", **common),
            "sub": ModelSpec(id="sub", **common),
            "ext": ModelSpec(id="ext", external=True, **common),  # 문서를 하나도 못 받는 외부 모델
            "ext3": ModelSpec(id="ext3", external=True, max_doc_grade=3, **common),
        },
    )


test_catalog.__test__ = False  # pytest 가 테스트로 모으지 않게


def make_tools(executed: list[str]) -> dict[str, BaseTool]:
    """실행 기록을 남기는 가짜 툴: search_doc(read) · send_mail(send)."""

    @tool
    def search_doc(query: str) -> str:
        """사내 문서를 검색한다."""
        executed.append("search_doc")
        return f"결과: {query}"

    @tool
    def send_mail(to: str) -> str:
        """메일을 보낸다."""
        executed.append("send_mail")
        return f"{to} 에게 보냄"

    search_doc.metadata = {"effect": "read", "display_name": "문서 검색"}
    send_mail.metadata = {"effect": "send", "display_name": "메일 보내기"}
    return {t.name: t for t in (search_doc, send_mail)}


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


class CaseLookupTool:
    """심사 분야(domain=심사) 읽기 툴. 부서 권한 규칙(tool.domain·tool.effect) 시험용으로 건 번호를 그대로 돌려준다."""

    spec = ToolSpec(
        name="lookup_case", display_name="심사 건 조회", effect="read", domain="심사",
        description="심사 건 번호로 진행 상태를 조회합니다.",
        parameters={"type": "object", "properties": {"case_id": {"type": "string"}}, "required": ["case_id"]},
    )

    async def run(self, call: ToolCall) -> ToolResult:
        payload = {"case_id": call.arguments["case_id"], "status": "review"}
        return ToolResult(call.call_id, True, json.dumps(payload, ensure_ascii=False), data=payload)
