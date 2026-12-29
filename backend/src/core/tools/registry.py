"""Expose business tools as the BaseTool mapping consumed by build_agent."""

from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain.messages import HumanMessage, ToolMessage
from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool, StructuredTool, ToolException
from pydantic import Field

from app.services.uploads import split_attachment_context
from core.middleware.permission import PermissionMiddleware
from core.run_context import RunContext
from core.tools.contracts import ApprovalPreview, Tool
from permission.contracts import ApprovalOutcome, AuditLogger, PermissionChecker, ToolCall


# 모델은 결과 글만 받고 성공·실패 표시(ToolMessage.status)는 받지 못한다. 실패한 이유만 주면 된 줄 알고 '했습니다'라고 답하므로 글에 적는다
FAILED_TEXT = "도구 실행에 실패했습니다. 이유: {reason}"


class BusinessTool(StructuredTool):
    on_not_approved: Callable[[ToolCall, ApprovalOutcome], Awaitable[None]] | None = Field(
        default=None, exclude=True, repr=False
    )
    approval_preview: Callable[[ToolCall], Awaitable[ApprovalPreview | None]] | None = Field(
        default=None, exclude=True, repr=False
    )
    check: Callable[[ToolCall], Awaitable[str | None]] | None = Field(default=None, exclude=True, repr=False)


def same_turn_tools(state: Any, call_id: str) -> list[str]:
    """이 호출과 같은 모델 답에서 함께 부른 다른 도구 이름. 같은 차례의 도구는 동시에 돌아 순서가 정해지지 않는다."""
    messages = (state.get("messages") if isinstance(state, dict) else getattr(state, "messages", None)) or []
    for message in reversed(messages):
        calls = getattr(message, "tool_calls", None) or []
        if any(c.get("id") == call_id for c in calls):
            return [c["name"] for c in calls if c.get("id") != call_id]
    return []


def earlier_tools(state: Any) -> list[str]:
    """직원의 마지막 말 뒤에 이미 결과가 나온 도구 이름 (부른 순서대로)."""
    messages = (state.get("messages") if isinstance(state, dict) else getattr(state, "messages", None)) or []
    last = max((i for i, m in enumerate(messages) if isinstance(m, HumanMessage)), default=-1)
    return [m.name for m in messages[last + 1:] if isinstance(m, ToolMessage) and m.name]


def earlier_words(state: Any, question: str) -> list[str]:
    """이 대화에서 직원이 이번 말 앞에 한 말 (오래된 것부터, 첨부 목록은 뺀 글).
    서브에이전트의 대화는 메인 모델이 쓴 지시로 시작하므로 직원의 말로 보지 않는다 (마지막 사람 말이 이번 질문과 다르다)."""
    messages = (state.get("messages") if isinstance(state, dict) else getattr(state, "messages", None)) or []
    said = [split_attachment_context(m.text)[0].strip() for m in messages if isinstance(m, HumanMessage)]
    return [text for text in said[:-1] if text] if said and said[-1] == question else []


def made_document(data: Any) -> dict | None:
    """도구가 만들어 내 문서에 저장한 문서 → 내려받기 카드.
    약속: 성공한 도구 결과의 data 에 document_id·document_title 이 있으면 만든 문서다
    (fill_document·fill_form·시장 리포트·save_file_to_documents). 원본 파일이면 file_name 도 준다 (확장자로 받기 버튼).
    대화로 채우는 중인 양식이면 fillable_form: 화면이 질문·확인 단추가 있는 카드로 보인다 (routers/documents.py /form)."""
    if not isinstance(data, Mapping) or not data.get("document_id"):
        return None
    doc = {"document_id": str(data["document_id"]), "title": str(data.get("document_title") or "문서")}
    if data.get("file_name"):
        doc["file_name"] = str(data["file_name"])
    if data.get("fillable_form"):
        doc["fillable_form"] = True
    return doc


def as_langchain_tool(tool: Tool) -> BaseTool:
    spec = tool.spec
    properties = spec.parameters.get("properties", {})
    if "runtime" in properties:
        raise ValueError(f"{spec.name}: runtime is reserved for server context")

    async def invoke(runtime: ToolRuntime, **arguments: Any) -> ToolMessage:
        context = runtime.context
        if not isinstance(context, RunContext) or runtime.tool_call_id is None:
            raise ToolException("Tools require a server RunContext and tool call ID.")
        call = ToolCall(
            call_id=runtime.tool_call_id,
            tool_name=spec.name,
            arguments=arguments,
            principal=context.principal,
            session_id=context.session_id,
            agent_id=context.agent_id,
            run_id=context.run_id,
            context={"tool": {"effect": spec.effect},
                     "turn_tools": same_turn_tools(runtime.state, runtime.tool_call_id),
                     "earlier_tools": earlier_tools(runtime.state),
                     **({"knowledge": list(context.knowledge)} if context.knowledge is not None else {}),
                     **({"question": context.question, "earlier": earlier_words(runtime.state, context.question)}
                        if context.question else {})},
        )
        result = await tool.run(call)
        if result.ok and (doc := made_document(result.data)):
            context.made.append(doc)
        return ToolMessage(
            name=spec.name,
            tool_call_id=call.call_id,
            content=result.content if result.ok else FAILED_TEXT.format(reason=result.content),
            artifact=result.data,
            status="success" if result.ok else "error",
        )

    metadata = {"display_name": spec.label, "effect": spec.effect, "domain": spec.domain,
                "requires_approval": spec.requires_approval, "destructive": spec.destructive,
                "editable": {name: {"max_length": properties[name].get("maxLength")} for name in spec.editable}}
    if hasattr(tool, "timeout"):  # 툴만의 실행 제한시간(초). None 이면 제한 없음 (core/middleware/tool_timeout.py)
        metadata["timeout"] = tool.timeout
    if hasattr(tool, "alone"):  # 직원 작업 폴더의 툴. True 면 그 폴더의 다른 툴과 한 차례에 돌리지 않는다 (core/middleware/tool_order.py)
        metadata["alone"] = tool.alone
    if hasattr(tool, "pinned_docs"):  # 에이전트 지식(고정 문서) 안에서 찾는 툴 (core/tools/db_docs._PinnedScope). 빌더가 지식 안내에 쓴다
        metadata["uses_knowledge"] = True
    return BusinessTool(
        name=spec.name,
        description=spec.description,
        args_schema=spec.parameters,
        coroutine=invoke,
        metadata=metadata,
        on_not_approved=getattr(tool, "on_not_approved", None),
        approval_preview=getattr(tool, "approval_preview", None),
        check=getattr(tool, "check", None),
    )


def tool_registry(tools: Iterable[Tool]) -> dict[str, BaseTool]:
    registry: dict[str, BaseTool] = {}
    for tool in tools:
        name = tool.spec.name
        if name in registry:
            raise ValueError(f"Duplicate tool name: {name}")
        registry[name] = as_langchain_tool(tool)
    return registry


def tool_guards(
    tools: dict[str, BaseTool],
    checker: PermissionChecker,
    audit: AuditLogger,
    *middleware: AgentMiddleware,
) -> Callable[[], Sequence[AgentMiddleware]]:
    """Apply the existing permission middleware to every registered tool."""
    return lambda: [PermissionMiddleware(checker, audit, tools), *middleware]
