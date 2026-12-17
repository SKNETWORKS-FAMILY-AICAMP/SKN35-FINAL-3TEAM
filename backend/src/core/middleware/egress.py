"""회사 밖으로 나가는 길(외부 모델·외부 MCP 서버)의 판정과 기록.

  ① 외부 모델 사용 권한: 외부 모델(models.yaml external: true)을 부르기 직전에 정책 규칙으로 판정한다.
     규칙의 tool 은 'model:<모델 id>' (permission.contracts.MODEL_RULE_PREFIX). 맞는 규칙이 없으면 기본값(거절).
     거절하면 모델을 부르지 않고 이유를 답으로 돌려준다. 사내 모델은 판정하지 않는다.
  ② 외부 MCP 반출 검사: 외부 서버(mcp_server.external)의 툴을 부르기 직전에, 이번 실행이 읽은 문서의
     최고 등급(doc_label, label.py)이 그 서버의 max_doc_grade 를 넘으면 부르지 않는다. null 이면 문서를
     읽은 실행에서는 못 쓴다. 인자에 문서 내용이 실제로 들었는지는 따지지 않는다 (읽었으면 나갈 수 있다고 본다).
     정책 규칙과 상관없이 늘 건다 — 규칙으로는 이보다 더 엄하게만 할 수 있다.
  ③ 기록: 외부 모델을 부를 때마다 감사 로그에 model_egress, 막을 때마다 egress_blocked 를 남긴다.
     프롬프트 본문은 남기지 않는다 (모델·등급·근거 문서·개인정보 가리기 여부만).
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse, ToolCallRequest
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.types import Command

from core.models import ModelSpec
from core.run_context import RunContext
from permission.contracts import (
    AuditLogger,
    AuditRecord,
    Decision,
    PermissionChecker,
    PermissionResult,
    Principal,
    ToolCall,
    model_rule_name,
)

MODEL_EGRESS, EGRESS_BLOCKED = "model_egress", "egress_blocked"


@dataclass(frozen=True)
class Destination:
    """툴이 데이터를 보내는 MCP 서버. 툴 이름 → Destination 은 McpHub 가 서버 설정대로 맞춘다."""

    server: str
    external: bool
    max_doc_grade: int | None  # external 서버에 보낼 수 있는 최고 문서 등급. None 이면 문서를 읽은 실행에서는 못 쓴다


@dataclass(frozen=True)
class EgressTexts:
    """사용자에게 보이는 문장 (config/middleware.yaml always.egress)."""

    model_denied: str  # {model}·{reason}
    tool_blocked: str  # {server}·{grade}


def _model_context(spec: ModelSpec) -> dict[str, Any]:
    return {"id": spec.id, "external": spec.external, "max_doc_grade": spec.max_doc_grade}


class EgressPolicy:
    """판정·기록 부품. 실행 중 미들웨어와 그래프 밖에서 모델을 부르는 곳(AI 초안)이 같이 쓴다."""

    def __init__(self, checker: PermissionChecker, audit: AuditLogger, destinations: Mapping[str, Destination],
                 texts: EgressTexts) -> None:
        self.checker = checker
        self.audit = audit
        self.destinations = destinations  # McpHub 가 그 자리에서 고친다
        self.texts = texts

    def _call(self, name: str, principal: Principal, ctx: RunContext | None, context: dict[str, Any],
              arguments: Mapping[str, Any] | None = None) -> ToolCall:
        return ToolCall(call_id=uuid.uuid4().hex, tool_name=name, arguments=dict(arguments or {}), principal=principal,
                        session_id=ctx.session_id if ctx else "", agent_id=ctx.agent_id if ctx else None,
                        run_id=ctx.run_id if ctx else None, context=context)

    async def model_decision(self, principal: Principal, spec: ModelSpec) -> PermissionResult:
        """기록 없이 판정만 (빌더 카탈로그 표시용). 사내 모델은 늘 허용."""
        if not spec.external:
            return PermissionResult(Decision.ALLOW)
        return await self.checker.check(self._call(model_rule_name(spec.id), principal, None,
                                                   {"model": _model_context(spec)}))

    async def admit_model(self, principal: Principal, spec: ModelSpec, ctx: RunContext | None = None, *,
                          label: int | None = None, sources: list[str] | None = None,
                          pii_masked: bool = False, extra: Mapping[str, Any] | None = None) -> PermissionResult:
        """외부 모델을 부르기 직전에 판정하고 기록한다. ASK 는 실행 중 승인할 수 없으므로 거절로 본다."""
        if not spec.external:
            return PermissionResult(Decision.ALLOW)
        call = self._call(model_rule_name(spec.id), principal, ctx, {
            "model": _model_context(spec),
            "envelope": {"label": label, "sources": sources or []},
            "pii": {"masked": pii_masked},
            **(extra or {}),
        })
        result = await self.checker.check(call)
        if result.decision is Decision.ASK:
            result = PermissionResult(Decision.DENY, result.reason or "외부 모델은 승인을 받아 쓸 수 없습니다", result.rule_id)
        allowed = result.decision is Decision.ALLOW
        await self.audit.log(AuditRecord(call=call, result=result, executed=allowed,
                                         event_type=MODEL_EGRESS if allowed else EGRESS_BLOCKED))
        return result

    def model_denied_text(self, spec: ModelSpec, result: PermissionResult) -> str:
        return self.texts.model_denied.format(model=spec.label, reason=result.reason or "")

    def tool_blocked(self, tool: str, label: int | None, sources: list[str]) -> Destination | None:
        """외부 서버로 보내면 안 되는 툴 호출이면 그 서버. 문서를 읽지 않았으면 막지 않는다."""
        dest = self.destinations.get(tool)
        if dest is None or not dest.external or (label is None and not sources):
            return None
        if label is None or dest.max_doc_grade is None or label > dest.max_doc_grade:
            return dest
        return None

    async def record_block(self, principal: Principal, ctx: RunContext | None, target: str, reason: str,
                           context: dict[str, Any], arguments: Mapping[str, Any] | None = None) -> None:
        call = self._call(target, principal, ctx, context, arguments)
        await self.audit.log(AuditRecord(call=call, result=PermissionResult(Decision.DENY, reason),
                                         event_type=EGRESS_BLOCKED))


def _run_context(runtime: Any) -> RunContext | None:
    ctx = getattr(runtime, "context", None)
    return ctx if isinstance(ctx, RunContext) else None


class EgressMiddleware(AgentMiddleware):
    """에이전트 하나에 거는 반출 검사. model=None 은 모델 없이 툴만 부를 때 (워크플로 툴 칸)."""

    name = "egress"

    def __init__(self, policy: EgressPolicy, model: ModelSpec | None, *, pii_masked: bool,
                 actor: Mapping[str, Any] | None = None) -> None:
        super().__init__()
        self.policy = policy
        self.model = model
        self.pii_masked = pii_masked
        self.actor = {"actor": dict(actor)} if actor else {}  # 기록에 붙일 실행 주체

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[ModelResponse]],
    ) -> ModelResponse | AIMessage:
        spec = self.model
        if spec is None or not spec.external:
            return await handler(request)
        ctx = _run_context(request.runtime)
        if ctx is None:
            raise RuntimeError("RunContext 없이 외부 모델을 부를 수 없습니다 (사용 권한을 판정할 주체를 알 수 없음)")
        result = await self.policy.admit_model(ctx.principal, spec, ctx, label=request.state.get("doc_label"),
                                               sources=request.state.get("doc_sources") or [],
                                               pii_masked=self.pii_masked, extra=self.actor)
        if result.decision is not Decision.ALLOW:
            return AIMessage(content=self.policy.model_denied_text(spec, result))
        return await handler(request)

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command]],
    ) -> ToolMessage | Command:
        name = request.tool_call["name"]
        label, sources = request.state.get("doc_label"), list(request.state.get("doc_sources") or [])
        dest = self.policy.tool_blocked(name, label, sources)
        if dest is None:
            return await handler(request)
        ctx = _run_context(request.runtime)
        grade = "알 수 없음" if label is None else str(label)
        text = self.policy.texts.tool_blocked.format(server=dest.server, grade=grade)
        if ctx is not None:
            await self.policy.record_block(ctx.principal, ctx, name, text, {
                "destination": asdict(dest), "envelope": {"label": label, "sources": sources}, **self.actor},
                request.tool_call.get("args"))
        return ToolMessage(content=text, tool_call_id=request.tool_call["id"], name=name, status="error")

    async def withheld(self, request: ToolCallRequest, grade: int, reason: str) -> None:
        """label.py 가 외부 모델에 넘기지 않은 툴 결과를 기록한다."""
        ctx = _run_context(request.runtime)
        if ctx is None or self.model is None:
            return
        await self.policy.record_block(ctx.principal, ctx, model_rule_name(self.model.id), reason, {
            "model": _model_context(self.model), "envelope": {"label": grade},
            "tool": {"name": request.tool_call["name"]}, **self.actor})
