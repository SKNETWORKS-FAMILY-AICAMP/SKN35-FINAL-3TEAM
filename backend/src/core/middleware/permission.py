"""권한 검사 → (ASK 면) interrupt() 승인 → 실행 → 감사 로그.

우리 툴(guarded_tools 에 이름이 있는 툴)만 검사한다. deepagents 가 붙이는 내부 툴
(task, write_todos, 가상 파일시스템)은 그래프 state 안에서만 움직이므로 검사하지 않는다.
서브에이전트에는 메인 미들웨어가 물려지지 않으므로, 조립 함수가 서브에이전트마다 이 미들웨어를 꽂는다.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, replace
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse, ToolCallRequest
from langchain_core.messages import AIMessage, AnyMessage, ToolMessage
from langgraph.errors import GraphInterrupt
from langgraph.types import Command, interrupt

from core.run_context import RunContext
from core.safeguard import ContentCheck
from permission.contracts import (
    ApprovalOutcome,
    AuditLogger,
    AuditRecord,
    Decision,
    PermissionChecker,
    PermissionResult,
    ToolCall,
)

logger = logging.getLogger(__name__)

APPROVAL_OUTCOMES: frozenset[str] = frozenset(ApprovalOutcome.__args__)  # type: ignore[attr-defined]

DENIED_TEXT = "권한 정책에 따라 실행하지 않았습니다. 이유: {reason}"
UNUSABLE_TEXT = "입력에 문제가 있어 실행하지 않았습니다. 고쳐서 다시 호출하세요. 이유: {reason}"
EDITED_TEXT = "[알림] 승인자가 {names} 값을 직접 고친 뒤 승인했고, 이 호출의 인자는 승인자가 고친 값입니다. 답에 '승인자가 고쳐서 승인했다'고 적어 주세요."
RECHECK_TEXT = "고친 내용에 다시 확인할 것이 있어 실행하지 않았습니다. 아래 값으로 바꿔 다시 호출하면 승인을 새로 받습니다.\n{values}"
EDITS_KEY = "approval_edits"  # 고친 인자를 도구 결과(additional_kwargs)와 감사 기록(context)에 남기는 이름
NOT_APPROVED_TEXT = {
    "rejected": "사용자가 실행을 거절했습니다.",
    "timeout": "승인 대기 시간이 지나 실행하지 않았습니다.",
}
ROLE_EFFECTS = {
    "lookup": ("read",),
    "maker": ("read", "write"),
    "checker": ("read",),
    "executor": ("read", "write", "send"),
}


def _outcome(resume: Any) -> ApprovalOutcome:
    """interrupt 재개 값 → approved | rejected | timeout. 알 수 없는 값은 거절로 본다."""
    value = resume.get("outcome") if isinstance(resume, dict) else resume
    return value if value in APPROVAL_OUTCOMES else "rejected"


def _edits(resume: Any, editable: Iterable[str]) -> dict[str, str]:
    """승인하면서 고친 글 인자. 도구가 고쳐도 된다고 한 인자(ToolSpec.editable)만 받는다."""
    edits = resume.get("edits") if isinstance(resume, dict) else None
    return {name: value for name, value in (edits or {}).items() if name in editable and isinstance(value, str)}


def _risk(call: ToolCall) -> set[str]:
    return set((call.context.get("content") or {}).get("risk") or ())


def _with_edits(response: ToolMessage, edits: Mapping[str, str]) -> ToolMessage:
    content, note = response.content, EDITED_TEXT.format(names="·".join(edits))
    return response.model_copy(update={
        "content": f"{note}\n\n{content}" if isinstance(content, str) else [{"type": "text", "text": note}, *content],
        "additional_kwargs": {**response.additional_kwargs, EDITS_KEY: dict(edits)}})


def _as_executed(messages: Sequence[AnyMessage]) -> list[AnyMessage]:
    """승인하면서 고친 도구 호출을 실제로 실행한 인자로 바꾼 메시지 목록. 대화 기록은 그대로 두고 모델에만 이렇게 보인다.
    결과에 고쳤다고 적기만 하면 모델이 자기가 처음 쓴 제목으로 보냈다고 답한다 (12-28 실측: 3번 중 2번)."""
    edits = {m.tool_call_id: found for m in messages
             if isinstance(m, ToolMessage) and (found := m.additional_kwargs.get(EDITS_KEY))}
    if not edits:
        return list(messages)
    return [m.model_copy(update={"tool_calls": [
        {**call, "args": {**call["args"], **edits[call["id"]]}} if call["id"] in edits else call for call in m.tool_calls]})
        if isinstance(m, AIMessage) and any(call["id"] in edits for call in m.tool_calls) else m for m in messages]


class PermissionMiddleware(AgentMiddleware):
    name = "permission"

    def __init__(self, checker: PermissionChecker, audit: AuditLogger, guarded_tools: Iterable[str],
                 destinations: Mapping[str, Any] | None = None, actor: Mapping[str, Any] | None = None,
                 content_check: ContentCheck | None = None, preview: Mapping[str, Any] | None = None) -> None:
        super().__init__()
        self.preview = preview  # middleware.yaml 의 always.approval_preview. 없으면 미리보기를 붙이지 않는다
        self.checker = checker
        self.audit = audit
        self.guarded_tools = frozenset(guarded_tools)
        self.destinations = destinations if destinations is not None else {}  # 툴 → MCP 서버 (egress.Destination)
        self.actor = dict(actor) if actor else None  # 실행 주체 (메인·서브에이전트·참조 에이전트)
        self.content_check = content_check  # 발송 전 검사 (Kanana Siren). 결과는 context["content"]

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelResponse:
        return await handler(request.override(messages=_as_executed(request.messages)))

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command]],
    ) -> ToolMessage | Command:
        name = request.tool_call["name"]
        if name not in self.guarded_tools:
            return await handler(request)

        ctx = request.runtime.context
        if not isinstance(ctx, RunContext):
            raise RuntimeError("RunContext 없이 우리 툴을 실행할 수 없습니다 (권한 검사 주체를 알 수 없음)")

        tool_meta = (request.tool.metadata or {}) if request.tool else {}
        call, result, matches = await self._judge(request, ctx, tool_meta, dict(request.tool_call["args"]))
        if result.decision is Decision.DENY:
            await self.audit.log(AuditRecord(call=call, result=result))
            return self._refusal(call, DENIED_TEXT.format(reason=result.reason))

        approval: ApprovalOutcome | None = None
        edits: dict[str, str] = {}
        if result.decision is Decision.ASK:
            # 승인 뒤 이어 갈 때도 이 노드가 처음부터 다시 돌아 한 번 더 읽는다 (읽기만 하고, 카드에는 처음 것이 남는다)
            preview = None if any(mode == "mask" for mode, _ in matches) else await self._preview(request.tool, call)
            try:
                answer = interrupt({**self._approval_request(call, result, tool_meta), "preview": preview})
            except GraphInterrupt:
                # 처음 묻는 자리다 (승인 뒤 이어 갈 때는 결정이 바로 돌아온다). 이대로는 실행할 수 없는 호출이면
                # 사람에게 묻지 않고 이유를 모델에 돌려준다 (contracts.Tool.check)
                check = getattr(request.tool, "check", None)
                if check is None or (problem := await check(call)) is None:
                    raise
                await self.audit.log(AuditRecord(call=call, result=result))
                return self._refusal(call, UNUSABLE_TEXT.format(reason=problem))
            approval = _outcome(answer)
            if approval != "approved":
                await self.audit.log(AuditRecord(call=call, result=result, approval=approval))
                on_not_approved = getattr(request.tool, "on_not_approved", None)
                if on_not_approved is not None:
                    await on_not_approved(call, approval)
                return self._refusal(call, NOT_APPROVED_TEXT[approval])
            if edits := _edits(answer, tool_meta.get("editable") or ()):
                # 고친 글은 처음 판정과 위험 검사를 받지 않았으므로 실행하기 전에 다시 본다
                asked, risk = result, _risk(call)
                values = json.dumps(edits, ensure_ascii=False)
                call, result, matches = await self._judge(request, ctx, tool_meta, {**call.arguments, **edits},
                                                          **{EDITS_KEY: sorted(edits)})
                refused = (DENIED_TEXT.format(reason=result.reason) if result.decision is Decision.DENY
                           else RECHECK_TEXT.format(values=values)  # 승인자가 바뀌었거나, 카드에서 보지 못한 위험이 새로 나왔다
                           if result.decision is Decision.ASK and result.approver != asked.approver or _risk(call) - risk
                           else None)
                if refused:
                    await self.audit.log(AuditRecord(call=call, result=result, approval=approval))
                    return self._refusal(call, refused)
                request = request.override(tool_call={**request.tool_call, "args": call.arguments})

        response = await handler(request)
        ok = not (isinstance(response, ToolMessage) and response.status == "error")
        masked = next((rule for mode, rule in matches if mode == "mask"), None)
        if not ok and masked is None:  # 실패한 이유. 개인정보 가리기와 길이 제한은 기록할 때 한다 (permission/store.Clipper)
            call = replace(call, context={**call.context, "failure": response.text})
        await self.audit.log(AuditRecord(call=call, result=result, approval=approval, executed=True, tool_ok=ok))
        if edits and isinstance(response, ToolMessage):
            response = _with_edits(response, edits)
        if isinstance(response, ToolMessage) and masked is not None:
            await self.audit.log(AuditRecord(call=call, result=PermissionResult(
                Decision.ALLOW, masked.reason, rule_id=masked.id), event_type="policy_masked"))
            return response.model_copy(update={"content": "정책에 따라 도구 응답을 가렸습니다.", "artifact": None,
                                               "additional_kwargs": {}, "response_metadata": {}})
        return response

    async def _judge(self, request: ToolCallRequest, ctx: RunContext, tool_meta: Mapping[str, Any],
                     args: dict[str, Any], **extra: Any) -> tuple[ToolCall, PermissionResult, Any]:
        """이 인자로 부르면 되는지 판정한다. extra 는 판정·감사 기록에 같이 남길 context."""
        name = request.tool_call["name"]
        content = await self.content_check.context(tool_meta.get("effect"), args) if self.content_check else None
        call = ToolCall(
            call_id=request.tool_call["id"],
            tool_name=name,
            arguments=args,
            principal=ctx.principal,
            session_id=ctx.session_id,
            agent_id=ctx.agent_id,
            run_id=ctx.run_id,
            # envelope: 이번 실행이 읽은 문서의 최고 등급·근거 (label.py). 발송 툴 판정에 쓴다 (contracts.ToolCall.context)
            context={
                "tool": {"effect": tool_meta.get("effect"), "domain": tool_meta.get("domain")},
                "envelope": {"label": request.state.get("doc_label"),
                             "sources": request.state.get("doc_sources") or [],
                             "held": ctx.verification_held},
                "agent": {"role": ctx.workflow_role, "effects": ROLE_EFFECTS.get(ctx.workflow_role)},
                **({"destination": asdict(dest)} if (dest := self.destinations.get(name)) is not None else {}),
                **({"actor": self.actor} if self.actor else {}),
                **({"content": content} if content is not None else {}),  # 보낼 글의 위험 분류 (content.risk)
                **extra,
            },
        )
        result = await self.checker.check(call)
        supplemental = getattr(self.checker, "supplemental_rules", None)
        matches = await supplemental(call) if supplemental is not None else ()
        for mode, rule in matches:
            if mode == "observe":
                observation = PermissionResult(rule.decision, rule.reason, rule_id=rule.id)
                await self.audit.log(AuditRecord(call=call, result=observation, event_type="policy_observed"))
        return call, result, matches

    async def _preview(self, tool: Any, call: ToolCall) -> dict | None:
        """도구가 알려 주는 지금 상태 (contracts.ApprovalPreview). 읽지 못해도 승인 요청은 그대로 가고, 못 읽었다고 카드에 적는다."""
        read = getattr(tool, "approval_preview", None)
        if read is None or self.preview is None:
            return None
        try:
            async with asyncio.timeout(self.preview["timeout_seconds"]):
                return await read(call)
        except Exception as error:
            logger.warning("승인 미리보기를 읽지 못했습니다 (%s): %s", call.tool_name, type(error).__name__)
            return {"title": self.preview["title"], "items": {}, "note": self.preview["failed_text"]}

    @staticmethod
    def _approval_request(call: ToolCall, result: PermissionResult, tool_meta: dict) -> dict:
        return {
            "type": "approval",
            "call_id": call.call_id,
            "tool": call.tool_name,
            "display_name": tool_meta.get("display_name", call.tool_name),
            "arguments": call.arguments,
            "effect": tool_meta.get("effect"),  # 이 둘로 승인 카드에 영향 범위를 적는다
            "destructive": bool(tool_meta.get("destructive")),
            "reason": result.reason,
            "approver": result.approver,
            "actor": call.context.get("actor"),  # 서브에이전트가 요청했으면 승인 카드에 누가 요청했는지 보인다
            "editable": tool_meta.get("editable") or {},  # 승인하면서 고칠 수 있는 인자와 길이 제한 (승인 카드의 입력칸)
            "content": call.context.get("content"),  # 보낼 글의 위험 분류 (Kanana Siren). 승인 카드에 경고로 보인다
        }

    @staticmethod
    def _refusal(call: ToolCall, text: str) -> ToolMessage:
        return ToolMessage(content=text, tool_call_id=call.call_id, name=call.tool_name, status="error")
