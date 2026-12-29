"""워크플로 칸 정의와 실행.

편집기(frontend src/api/types.ts 의 WorkflowNode)가 저장한 칸을 그대로 읽어 LangGraph 노드 함수로 만든다.
칸 사이 값은 state["values"][칸 id] 에 쌓이고, 글 안에서 {{input.key}} · {{칸id.key}} · {{item}} 으로 꺼내 쓴다.
긴 산출물은 딥에이전트 가상 파일(state["files"])로 다음 에이전트 칸에 넘어간다 (출력 type: file = 파일 경로).
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from functools import cache, partial
from textwrap import shorten
from typing import Annotated, Any, Literal, NotRequired, TypedDict

from langchain.agents.middleware import AgentMiddleware, ToolCallRequest
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.channels import Topic
from langgraph.errors import GraphBubbleUp, GraphInterrupt
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolRuntime
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt
from pydantic import BaseModel, ConfigDict, Field, create_model, model_validator

from app.settings import settings
from core.config import load_yaml
from core.middleware.call_limit import hit_call_limit
from core.run_context import RunContext
from core.usage import failure_of
from permission.checker import OPS

# ── 편집기 칸 (data) ─────────────────────────────────────

Scalar = str | int | float | bool
FieldType = Literal["string", "number", "boolean", "date", "list", "file"]  # date 는 YYYY-MM-DD 글자, list 는 반복 칸에 넣을 글 목록, 실행 입력의 file 은 첨부 file_id
Op = Literal["eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in", "contains"]


class _Data(BaseModel):
    model_config = ConfigDict(extra="ignore")
    label: str = ""
    wait: Literal["all", "any"] = "all"  # 선이 둘 이상 들어올 때: 올 갈래가 모두 끝나면 / 먼저 끝난 갈래로 바로


class FieldDef(BaseModel):
    model_config = ConfigDict(extra="ignore")
    key: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
    type: FieldType
    description: str = ""


class KeyValue(BaseModel):
    model_config = ConfigDict(extra="ignore")
    key: str = Field(min_length=1)
    value: str = ""


class RunPolicy(_Data):
    retry: int = Field(default=0, ge=0, le=5)
    on_error: Literal["stop", "continue"] = "stop"


class StartData(_Data):
    trigger: dict = Field(default_factory=lambda: {"type": "manual"})


class EndData(_Data):
    outputs: list[KeyValue] = Field(default_factory=list)


class AgentData(RunPolicy):
    agent_id: int = Field(gt=0)
    version_no: int = Field(gt=0)
    task: str = Field(min_length=1)
    outputs: list[FieldDef] = Field(default_factory=list)


class ApprovalData(_Data):
    approver_user_id: int | None = None
    message: str = ""
    timeout_hours: float | None = Field(default=None, gt=0)


class Rule(BaseModel):
    model_config = ConfigDict(extra="ignore")
    attr: str = Field(min_length=1)
    op: Op
    value: Scalar


class ConditionData(_Data):
    match: Literal["all", "any"] = "all"
    rules: list[Rule] = Field(min_length=1)


class Case(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(min_length=1)
    attr: str = ""  # 이 갈래가 비교할 값. 비면 칸의 attr (갈래마다 다른 값을 비교할 수 있다)
    op: Op
    value: Scalar


class SwitchData(_Data):
    """분기: 위에서부터 처음 맞는 갈래로, 아무것도 안 맞으면 default. 갈래 하나면 맞으면/아니면."""
    attr: str = ""  # 갈래의 기본 비교 값 (예전 다중 분기는 모든 갈래가 이 값 하나를 비교했다)
    cases: list[Case] = Field(min_length=1)

    @model_validator(mode="after")
    def _every_case_compares_something(self) -> SwitchData:
        if any(not (c.attr or self.attr) for c in self.cases):
            raise ValueError("갈래마다 비교할 값을 골라 주세요.")
        return self


class ParallelData(_Data):
    """예전 워크플로의 병렬 칸. 여러 칸으로 이으면 저절로 동시에 돌아 하는 일이 없다."""


class MergeData(_Data):
    """예전 워크플로의 합치기 칸. 이제 어느 칸이든 선이 모이면 기다린다 (wait)."""


class LoopData(RunPolicy):
    items: str = Field(min_length=1)
    agent_id: int = Field(gt=0)
    version_no: int = Field(gt=0)
    task: str = Field(min_length=1)
    concurrency: int = Field(default=1, ge=1, le=10)
    outputs: list[FieldDef] = Field(default_factory=list)


class WaitData(_Data):
    mode: Literal["duration", "until"]
    minutes: float | None = Field(default=None, ge=0)
    until: str | None = None


class ToolData(RunPolicy):
    tool_id: str = Field(min_length=1)
    args: list[KeyValue] = Field(default_factory=list)


class Assignment(KeyValue):
    type: FieldType = "string"


class TransformData(_Data):
    assignments: list[Assignment] = Field(min_length=1)


class SubworkflowData(RunPolicy):
    workflow_id: str = Field(min_length=1)
    release_no: int = Field(gt=0)
    inputs: list[KeyValue] = Field(default_factory=list)


class NotifyData(_Data):
    channel: Literal["inbox", "mail"]
    to_user_ids: list[int] = Field(default_factory=list)  # 비면 실행한 사람
    title: str = Field(min_length=1)
    message: str = ""


class NoteData(_Data):
    text: str = ""


NODE_DATA: dict[str, type[_Data]] = {
    "start": StartData, "end": EndData, "agent": AgentData, "approval": ApprovalData,
    "condition": ConditionData, "switch": SwitchData, "parallel": ParallelData, "merge": MergeData,
    "loop": LoopData, "wait": WaitData, "tool": ToolData, "transform": TransformData,
    "subworkflow": SubworkflowData, "notify": NotifyData, "note": NoteData,
}
# 나가는 갈래로 길을 고르는 칸 → 고정 갈래 이름 (switch 는 case id + default)
BRANCHES: dict[str, tuple[str, ...]] = {"approval": ("approved", "rejected"), "condition": ("true", "false")}


def output_schema(name: str, fields: Sequence[FieldDef]) -> type[BaseModel] | None:
    """칸의 출력 필드 → 에이전트 response_format 모델. 필드가 없으면 None (답 글만 {{칸id.reply}} 로 넘긴다)."""
    if not fields:
        return None
    py = {"string": str, "number": float, "boolean": bool, "date": str, "list": list[str], "file": str}
    hints = {"date": " (YYYY-MM-DD)", "file": " (공유 파일 경로)"}
    return create_model(re.sub(r"[^A-Za-z0-9_]", "_", f"output_{name}"), **{
        f.key: (py[f.type], Field(description=f.description + hints.get(f.type, "")))
        for f in fields})


# ── 실행 중 상태 ─────────────────────────────────────────

def _merge(a: dict | None, b: dict | None) -> dict:
    return {**(a or {}), **(b or {})}


def _merge_items(a: dict | None, b: dict | None) -> dict:
    """반복 칸 항목 결과. {칸id: None} 은 그 칸의 이전 결과를 지운다 (되돌아와 다시 돌 때)."""
    out = {key: dict(value) for key, value in (a or {}).items()}
    for key, value in (b or {}).items():
        if value is None:
            out.pop(key, None)
        else:
            out.setdefault(key, {}).update(value)
    return out


def _max(a: int | None, b: int | None) -> int | None:
    return b if a is None else a if b is None else max(a, b)


def _union(a: list | None, b: list | None) -> list:
    return sorted(set(a or []) | set(b or []))


def _add(a: list | None, b: list | None) -> list:
    return [*(a or []), *(b or [])]


def _first(a: dict | None, b: dict | None) -> dict:
    return a or b or {}


class WorkflowState(TypedDict):
    inputs: dict[str, Any]  # 실행할 때 받은 값 (graph.inputs)
    values: NotRequired[Annotated[dict[str, Any], _merge]]  # 칸 id → 그 칸이 낸 값
    files: NotRequired[Annotated[dict[str, Any], _merge]]  # 에이전트 칸끼리 나누는 가상 파일
    items: NotRequired[Annotated[dict[str, dict], _merge_items]]  # 반복 칸: 칸 id → {순번: 결과}
    messages: NotRequired[Annotated[list[AIMessage], _add]]  # 에이전트 칸의 답 (실행 결과의 마지막 답)
    doc_label: NotRequired[Annotated[int | None, _max]]
    doc_sources: NotRequired[Annotated[list[str], _union]]
    result: NotRequired[Annotated[dict[str, Any], _merge]]  # 종료 칸이 내보낸 값
    stopped: NotRequired[Annotated[dict[str, Any], _first]]  # 반려 갈래가 없어 멈춘 자리 (승인 여럿이 함께 반려되면 먼저 것)
    undelivered: NotRequired[Annotated[dict[str, str | None], _merge]]  # 알림·메일을 보내지 못한 칸 id → 이유 (보냈으면 None)
    loop: NotRequired[dict[str, Any]]  # 반복 칸 항목 하나를 돌 때만 (Send 로 받는다)
    moved: NotRequired[Annotated[list[str], Topic(str)]]  # 바로 앞 차례에 끝난 그래프 노드 이름 (차례마다 비워진다)
    passed: NotRequired[Annotated[dict[str, bool], _merge]]  # 먼저 온 갈래로 이미 지나간 칸 (wait=any)


# 앞 칸들이 남겨 뒤 칸이 보는 상태. 값을 넘길 때는 읽은 문서의 등급도 꼭 같이 넘긴다 (등급이 빠지면 발송·외부 모델 검사가 풀린다)
CARRIED = ("values", "files", "doc_label", "doc_sources")


# ── 값 꺼내기 ────────────────────────────────────────────

TEMPLATE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
_MISSING = object()


def lookup(path: str, state: Mapping[str, Any]) -> Any:
    """'input.key' · '칸id.key.sub' · 'item' · 'item.key' → 값. 없으면 _MISSING."""
    head, *rest = path.strip().split(".")
    if head == "input":
        cur: Any = state.get("inputs") or {}
    elif head == "item":
        if "loop" not in state:
            return _MISSING
        cur = state["loop"]["item"]
    else:
        cur = (state.get("values") or {}).get(head, _MISSING)
    for key in rest:
        if isinstance(cur, Mapping) and key in cur:
            cur = cur[key]
        elif isinstance(cur, list) and key.isdigit() and int(key) < len(cur):
            cur = cur[int(key)]
        else:
            return _MISSING
    return cur


def failure_behind(path: str, state: Mapping[str, Any]) -> str | None:
    """path 가 '실패해도 계속'으로 넘어간 단계의 없는 값이면 그 단계가 실패한 이유."""
    head, _, rest = path.partition(".")
    source = lookup(head, state) if head != "input" else None
    if not isinstance(source, Mapping) or "error" not in source or rest.split(".")[0] in source:
        return None
    return _text(source["error"])


def only_failure(template: str, state: Mapping[str, Any]) -> str | None:
    """글 전체가 참조 하나이고 그 값을 낼 단계가 실패했으면 그 이유 (글이 아니라 값으로 쓰는 자리에 안내 글을 넣지 않게)."""
    whole = TEMPLATE.fullmatch(template.strip())
    return failure_behind(whole.group(1), state) if whole else None


def failure_note(reason: str) -> str:
    return f"(앞 단계 실패: {reason})"


def render(template: str, state: Mapping[str, Any]) -> Any:
    """{{…}} 를 채운다. 글 전체가 참조 하나면 값을 그대로(숫자·목록 그대로), 아니면 글로 바꿔 넣는다.
    실패했지만 계속하기로 한 단계의 값은 앞 단계가 실패했다는 안내 글로 채운다 (빈칸이면 모델이 내용을 지어낸다)."""
    def value(path: str) -> Any:
        found = lookup(path, state)
        if found is not _MISSING:
            return found
        if (reason := failure_behind(path, state)) is not None:
            return failure_note(reason)
        raise StepError(f"{{{{{path}}}}} 값을 찾을 수 없습니다.")

    whole = TEMPLATE.fullmatch(template.strip())
    if whole:
        return value(whole.group(1))
    return TEMPLATE.sub(lambda m: _text(value(m.group(1))), template)


def _text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)


def _typed_like(left: Any, expected: Any) -> Any:
    """글자로 저장된 비교값('true', '3.50')을 실제 값의 종류로. 바꿀 수 없으면 그대로 둔다."""
    if not isinstance(expected, str):
        return expected
    if isinstance(left, bool):
        return {"true": True, "false": False}.get(expected.strip().lower(), expected)
    if isinstance(left, (int, float)):
        try:
            return float(expected)
        except ValueError:
            return expected
    return expected


def _listed(text: str) -> list[str]:
    """화면에 글로 적은 목록(\"A, B\")을 쉼표·줄바꿈으로 나눈다."""
    return [part.strip() for part in re.split(r"[,\n]", text) if part.strip()]


def holds(attr: str, op: str, expected: Any, state: Mapping[str, Any]) -> bool:
    """규칙 하나. 값이 없으면 거짓 (정책 규칙과 같은 연산자)."""
    left = lookup(attr, state)
    if left is _MISSING:
        return False
    if op in ("in", "not_in"):  # 비교값은 글 하나로 저장된다
        return bool(OPS[op](left, [_typed_like(left, item) for item in _listed(str(expected))]))
    expected = _typed_like(left, expected)
    if isinstance(expected, (int, float)) and not isinstance(expected, bool) and isinstance(left, str):
        try:
            left = float(left)
        except ValueError:
            return False
    try:
        return bool(OPS[op](left, expected))
    except TypeError:
        return False


def _read_docs(state: Mapping[str, Any]) -> dict[str, Any]:
    """이번 실행이 읽은 문서의 등급·출처. 다른 사람에게 내용을 보이기 전 등급 검사에 쓴다."""
    return {"label": state.get("doc_label"), "sources": state.get("doc_sources") or []}


def cast(value: Any, kind: str) -> Any:
    if kind == "number":
        try:
            number = float(value)
        except (TypeError, ValueError) as error:
            raise StepError(f"'{shorten(_text(value), 60, placeholder='…')}'은(는) 숫자가 아니라서 숫자 값에 넣을 수 없습니다.") from error
        return int(number) if number.is_integer() else number
    if kind == "boolean":
        return value if isinstance(value, bool) else str(value).strip().lower() in ("true", "1", "yes", "y", "예")
    if kind == "list":
        return value if isinstance(value, list) else _typed(_text(value), "array")
    return value if isinstance(value, str) else _text(value)


# ── 칸 실행 ──────────────────────────────────────────────

class StepError(ValueError):
    """칸이 스스로 적은 실패 이유. 직원에게 그대로 보인다."""


@cache
def _error_texts() -> dict[str, str]:
    return load_yaml("workflow.yaml")["error_texts"]


def error_text(error: object) -> str:
    """칸 실패 → 직원에게 보일 이유. StepError 가 아니면 원래 오류 글 대신 종류별 문장(workflow.yaml 의 error_texts)."""
    if isinstance(error, StepError):
        return str(error)
    kind = failure_of(error).kind if isinstance(error, BaseException) else "other"
    return _error_texts().get(kind) or _error_texts()["other"]


Node = Callable[[WorkflowState, Runtime[RunContext]], Awaitable[dict]]


@dataclass(frozen=True)
class PublishedAgent:
    agent_id: int
    graph: CompiledStateGraph  # 체크포인터 없이 만든 그래프 (부모 워크플로의 체크포인터를 물려받는다)
    max_input_grade: int | None = None  # 외부 모델이면 넘겨받을 수 있는 최고 문서 등급
    knowledge: tuple[int, ...] | None = None  # 이 버전에 고정한 지식 문서 (문서 검색 범위)
    task: str | None = None  # 파일 입력을 읽는 법까지 붙인 시킬 일. 없으면 칸에 적은 그대로


def policy(node_id: str, data: RunPolicy, run: Node,
           failed: Callable[[WorkflowState, str], dict] | None = None) -> Node:
    """retry 만큼 다시 하고, 그래도 안 되면 on_error 에 따라 멈추거나 오류를 값으로 남기고 다음으로 간다.
    failed: continue 일 때 남길 갱신 (기본: values[칸 id] = {"error": …}).
    승인 대기(interrupt)는 오류가 아니므로 그대로 올려 보낸다."""
    async def guarded(state: WorkflowState, runtime: Runtime[RunContext]) -> dict:
        for attempt in range(data.retry + 1):
            try:
                return await run(state, runtime)
            except GraphBubbleUp:
                raise
            except Exception as error:
                if attempt < data.retry:
                    continue
                if data.on_error == "continue":
                    message = error_text(error)
                    return failed(state, message) if failed else {"values": {node_id: {"error": message}}}
                raise
        raise AssertionError  # pragma: no cover

    return guarded


def marked(name: str, run: Node, reopened: Callable[[Mapping[str, Any]], Iterable[str]]) -> Node:
    """끝난 자리(moved)를 남겨, 선이 모이는 칸이 아직 올 갈래가 있는지 알 수 있게 한다.
    reopened: 되돌아가는 연결로 나갈 때 다시 처음부터 기다릴 칸들."""
    async def done(state: WorkflowState, runtime: Runtime[RunContext]) -> dict:
        update = await run(state, runtime)
        return {**update, "moved": [name], "passed": dict.fromkeys(reopened(update), False)}

    return done


def join_node(name: str, node_id: str, wait: Literal["all", "any"], coming: Callable[[Mapping[str, Any]], bool]) -> Node:
    """선이 둘 이상 들어오는 칸의 앞자리. 갈래가 올 때마다 불린다.
    all: 더 올 갈래(coming)가 있으면 다음 차례에 다시 본다. any: 처음 온 갈래로 지나가고 늦게 온 갈래는 여기서 끝난다."""
    async def run(state: WorkflowState, runtime: Runtime[RunContext]) -> Command:
        if state.get("stopped") or (wait == "any" and (state.get("passed") or {}).get(node_id)):
            return Command(update={"moved": []})
        if wait == "all" and coming(state):
            return Command(update={"moved": [name]}, goto=name)
        return Command(update={"moved": [name], "passed": {node_id: True} if wait == "any" else {}}, goto=node_id)

    return run


def passthrough(node_id: str) -> Node:
    """시작·병렬·합치기 칸: 하는 일 없이 지나간다 (진행 화면에 완료로 보이게 값만 남긴다)."""
    async def run(state: WorkflowState, runtime: Runtime[RunContext]) -> dict:
        return {"values": {node_id: {}}}

    return run


def end_node(node_id: str, data: EndData) -> Node:
    async def run(state: WorkflowState, runtime: Runtime[RunContext]) -> dict:
        outputs = {kv.key: render(kv.value, state) for kv in data.outputs}
        return {"values": {node_id: outputs}, "result": outputs}

    return run


async def _invoke_agent(agent: PublishedAgent, task: str, state: Mapping[str, Any], runtime: Runtime[RunContext],
                        timeout: float, where: str = "") -> dict:
    """where: 실패 이유 앞에 붙일 말 (반복 칸의 몇 번째 항목인지)."""
    grade = state.get("doc_label")
    if grade is not None and agent.max_input_grade is not None and grade > agent.max_input_grade:
        raise StepError(f"{where}앞 단계의 문서 등급을 이 에이전트의 외부 모델에 넘길 수 없습니다.")
    clock = asyncio.timeout(timeout)
    try:
        async with clock:
            result = await agent.graph.ainvoke(
                {"messages": [("user", task)], "files": state.get("files") or {},
                 "doc_label": grade, "doc_sources": state.get("doc_sources") or []},
                context=replace(runtime.context, agent_id=str(agent.agent_id), memory="off", knowledge=agent.knowledge),
            )
    except TimeoutError as error:
        if not clock.expired():  # 모델·도구가 스스로 낸 시간 초과
            raise
        raise StepError(where + _error_texts()["agent_timeout"].format(seconds=f"{timeout:g}")) from error
    reply = next((m for m in reversed(result.get("messages") or [])
                  if isinstance(m, AIMessage) and not m.tool_calls and m.text), None)
    if hit_call_limit(reply):  # 한도에 걸려 멈춘 안내 문장은 답이 아니다 → 이 단계 실패 (on_error 가 정한다)
        raise StepError(where + reply.text)
    structured = result.get("structured_response")
    value = {"reply": reply.text if reply else ""}
    if structured is not None:
        value.update(structured.model_dump() if isinstance(structured, BaseModel) else dict(structured))
    elif not reply:
        raise StepError(f"{where}에이전트가 답을 내지 않았습니다.")
    return {"value": value, "reply": reply, "files": result.get("files") or {},
            "doc_label": result.get("doc_label"), "doc_sources": result.get("doc_sources") or []}


def agent_node(node_id: str, data: AgentData, agent: PublishedAgent, timeout: float) -> Node:
    async def run(state: WorkflowState, runtime: Runtime[RunContext]) -> dict:
        out = await _invoke_agent(agent, _text(render(agent.task or data.task, state)), state, runtime, timeout)
        return {"values": {node_id: out["value"]}, "messages": [out["reply"]] if out["reply"] else [],
                "files": out["files"], "doc_label": out["doc_label"], "doc_sources": out["doc_sources"]}

    return policy(node_id, data, run)


# (승인자 users.id, run_id, 읽은 문서 label·sources). 승인자가 볼 수 없는 문서면 StepError
ApproverCheck = Callable[[int, str | None, Mapping[str, Any]], Awaitable[None]]


def approval_node(node_id: str, data: ApprovalData, approver: str | None, has_rejected: bool,
                  check: ApproverCheck | None = None) -> Node:
    """사람 승인. 승인 대기함(kind workflow_step)에 쌓이고, 결정이 오면 approved / rejected 갈래로 간다.
    기한(timeout_hours)이 지나면 반려와 같다. 반려 갈래를 잇지 않았으면 반려 때 실행을 멈춘다.
    설명에 앞 칸의 값이 들어가면 읽은 문서 내용이 보일 수 있어, 승인자가 볼 수 있는 문서인지 먼저 본다."""
    shows_values = bool(data.message and TEMPLATE.search(data.message))

    async def run(state: WorkflowState, runtime: Runtime[RunContext]) -> dict:
        try:
            decision = interrupt({
                "type": "workflow_approval", "node_id": node_id, "title": data.label or "워크플로 승인",
                "approver": approver, "reason": _text(render(data.message, state)) if data.message else None,
                "timeout_hours": data.timeout_hours,
            })
        except GraphInterrupt:  # 처음 묻는 자리다 (결정 뒤 이어 갈 때는 결정이 바로 돌아온다)
            if check is not None and shows_values and data.approver_user_id is not None:
                await check(data.approver_user_id, runtime.context.run_id, _read_docs(state))
            raise
        outcome = decision.get("outcome") if isinstance(decision, Mapping) else decision
        branch = "approved" if outcome == "approved" else "rejected"
        update: dict = {"values": {node_id: {"outcome": outcome or "rejected", "branch": branch}}}
        if branch == "rejected" and not has_rejected:
            update["stopped"] = {"node_id": node_id, "reason": "승인이 반려되어 실행을 멈췄습니다."
                                 if outcome != "timeout" else "승인 기한이 지나 실행을 멈췄습니다."}
        return update

    return run


def condition_node(node_id: str, data: ConditionData) -> Node:
    async def run(state: WorkflowState, runtime: Runtime[RunContext]) -> dict:
        results = [holds(r.attr, r.op, r.value, state) for r in data.rules]
        ok = all(results) if data.match == "all" else any(results)
        return {"values": {node_id: {"result": ok, "branch": "true" if ok else "false"}}}

    return run


def switch_node(node_id: str, data: SwitchData) -> Node:
    async def run(state: WorkflowState, runtime: Runtime[RunContext]) -> dict:
        case = next((c.id for c in data.cases if holds(c.attr or data.attr, c.op, c.value, state)), "default")
        return {"values": {node_id: {"branch": case}}}

    return run


def loop_start(node_id: str, data: LoopData, max_items: int) -> Node:
    async def run(state: WorkflowState, runtime: Runtime[RunContext]) -> dict:
        items = lookup(data.items, state)
        if items is _MISSING and (reason := failure_behind(data.items, state)) is not None:  # 목록을 낼 단계가 실패했다 → 돌릴 항목이 없다
            return {"items": {node_id: None}, "values": {node_id: {"count": 0, "error": reason}}}
        if not isinstance(items, list):
            raise StepError(f"반복할 목록({data.items})을 찾을 수 없습니다.")
        if len(items) > max_items:
            raise StepError(f"항목이 {len(items)}개라 한 번에 처리할 수 있는 {max_items}개를 넘습니다.")
        return {"items": {node_id: None}, "values": {node_id: {"count": len(items)}}}

    return run


def loop_item(node_id: str, data: LoopData, agent: PublishedAgent, limit: asyncio.Semaphore,
              timeout: float) -> Node:
    """항목 하나 (Send 로 항목마다 따로 돈다). 동시에 도는 수는 concurrency 로 묶는다."""
    async def run(state: WorkflowState, runtime: Runtime[RunContext]) -> dict:
        index = state["loop"]["index"]
        async with limit:
            out = await _invoke_agent(agent, _text(render(agent.task or data.task, state)), state, runtime, timeout,
                                      where=f"{int(index) + 1}번째 항목: ")
        return {"items": {node_id: {index: out["value"]}}, "files": out["files"],
                "doc_label": out["doc_label"], "doc_sources": out["doc_sources"]}

    # continue 로 넘어간 항목은 결과 목록의 그 자리에 오류를 남긴다
    return policy(node_id, data, run,
                  failed=lambda state, message: {"items": {node_id: {state["loop"]["index"]: {"error": message}}}})


def loop_done(node_id: str) -> Node:
    async def run(state: WorkflowState, runtime: Runtime[RunContext]) -> dict:
        done = (state.get("items") or {}).get(node_id) or {}
        results = [done[i] for i in sorted(done, key=int)]
        started = (state.get("values") or {}).get(node_id) or {}
        return {"values": {node_id: {"count": len(results), **started, "results": results}}}

    return run


def read_time(text: str) -> datetime:
    try:
        return datetime.fromisoformat(text.strip())
    except ValueError as error:
        raise StepError(f"기다릴 시각을 읽을 수 없습니다: '{shorten(text, 60, placeholder='…')}'") from error


def wait_node(node_id: str, data: WaitData) -> Node:
    """정해 둔 시간만큼 멈춘다. 서버가 시각을 확인해 이어 간다 (승인함에는 보이지 않는다)."""
    async def run(state: WorkflowState, runtime: Runtime[RunContext]) -> dict:
        if data.mode == "duration":
            due = datetime.now(timezone.utc) + timedelta(minutes=data.minutes or 0)
        else:
            due = read_time(_text(render(data.until or "", state)))
            due = due if due.tzinfo else due.replace(tzinfo=settings().timezone)  # 시간대를 적지 않았으면 서울 시간
        interrupt({"type": "workflow_wait", "node_id": node_id, "title": data.label or "대기",
                   "due_at": due.isoformat()})
        return {"values": {node_id: {"waited_until": due.isoformat()}}}

    return run


# 툴을 모델 없이 부르기: 에이전트와 같은 툴 가드(라벨·권한 승인·감사·재시도·시간 제한)를 그대로 거친다
ToolGuards = Callable[[], Sequence[AgentMiddleware]]


async def call_tool(tool: BaseTool, args: Mapping[str, Any], call_id: str, guards: ToolGuards,
                    state: Mapping[str, Any], runtime: Runtime[RunContext]) -> tuple[Any, dict]:
    """→ (결과 값, state 갱신). 거부·반려·오류면 ValueError."""
    request = ToolCallRequest(
        tool_call={"name": tool.name, "args": dict(args), "id": call_id, "type": "tool_call"},
        tool=tool, runtime=runtime,
        state={"messages": [], "doc_label": state.get("doc_label"), "doc_sources": state.get("doc_sources") or []},
    )

    async def execute(req: ToolCallRequest) -> ToolMessage | Command:
        call = req.tool_call
        if "runtime" in req.tool._injected_args_keys:  # 플랫폼 툴은 누가·어느 실행인지를 ToolRuntime 으로 받는다
            call = {**call, "args": {**call["args"], "runtime": ToolRuntime(
                state=req.state, context=runtime.context, config={}, stream_writer=runtime.stream_writer,
                tool_call_id=call["id"], store=runtime.store)}}
        return await req.tool.ainvoke(call)

    handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command]] = execute
    for middleware in reversed(guards()):
        if type(middleware).awrap_tool_call is not AgentMiddleware.awrap_tool_call:
            handler = partial(middleware.awrap_tool_call, handler=handler)
    response = await handler(request)
    update: dict = {}
    if isinstance(response, Command):
        update = {k: v for k, v in (response.update or {}).items() if k in ("doc_label", "doc_sources")}
        response = next(m for m in response.update["messages"] if isinstance(m, ToolMessage))
    if response.status == "error":
        raise StepError(f"{(tool.metadata or {}).get('display_name') or tool.name}: {response.text}")
    try:
        value = json.loads(response.text)
    except (TypeError, ValueError):
        value = response.text
    return value, update


_JSON_TYPES = {"number": (int, float), "integer": int, "boolean": bool, "array": list, "object": dict}


def _schema_type(prop: Mapping[str, Any]) -> str:
    """JSON 스키마 칸의 타입. Optional(anyOf [..., null]) 이면 null 이 아닌 쪽."""
    if prop.get("type"):
        return prop["type"]
    kinds = [p.get("type") for p in prop.get("anyOf", []) if p.get("type") not in (None, "null")]
    return kinds[0] if kinds else "string"


def tool_params(tool: BaseTool) -> list[dict]:
    """도구가 받는 인자 (모델에 보이는 스키마 그대로). 워크플로 도구 노드가 인자 칸을 만들 때 쓴다.
    기본값이 있는 칸은 필수라도 비워 둘 수 있다."""
    schema = tool.tool_call_schema
    found = schema if isinstance(schema, dict) else schema.model_json_schema() if schema is not None else {}
    required = set(found.get("required", []))
    return [{"name": name, "type": _schema_type(prop), "description": prop.get("description") or None,
             "required": name in required and "default" not in prop, "enum": prop.get("enum")}
            for name, prop in found.get("properties", {}).items()]


def _typed(value: Any, kind: str | None) -> Any:
    """화면에 글로 적은 값(\"3\", \"true\", \"[...]\")을 도구가 받는 타입으로 바꾼다. 안 바뀌면 그대로.
    목록은 JSON 이 아니면 쉼표·줄바꿈으로 나눈다 (예: \"a@bank, b@bank\")."""
    if not isinstance(value, str) or kind not in _JSON_TYPES:
        return value
    try:
        parsed = json.loads(value)
    except ValueError:
        parsed = None
    ok = isinstance(parsed, _JSON_TYPES[kind]) and not (kind in ("number", "integer") and isinstance(parsed, bool))
    if ok:
        return parsed
    if kind == "array":
        return _listed(value)
    return value


def tool_node(node_id: str, data: ToolData, tool: BaseTool, guards: ToolGuards) -> Node:
    params = {p["name"]: p for p in tool_params(tool)}

    async def run(state: WorkflowState, runtime: Runtime[RunContext]) -> dict:
        args = {}
        for kv in data.args:
            param = params.get(kv.key, {})
            if (reason := only_failure(kv.value, state)) is None and kv.value.strip():
                args[kv.key] = _typed(render(kv.value, state), param.get("type"))
            elif reason and param.get("required"):
                raise StepError(f"'{kv.key}'에 넣을 값이 없습니다. {failure_note(reason)}")
        value, update = await call_tool(tool, args, f"wf-{node_id}", guards, state, runtime)
        return {"values": {node_id: {"result": value}}, **update}

    return policy(node_id, data, run)


def transform_node(node_id: str, data: TransformData) -> Node:
    async def run(state: WorkflowState, runtime: Runtime[RunContext]) -> dict:
        made = {}
        for a in data.assignments:
            if (reason := only_failure(a.value, state)) is not None:
                made["error"] = reason  # 이 값을 쓰는 뒤 칸도 앞 단계가 실패했음을 알게
            else:
                made[a.key] = cast(render(a.value, state), a.type)
        return {"values": {node_id: made}}

    return run


def subworkflow_node(node_id: str, data: SubworkflowData, child: CompiledStateGraph) -> Node:
    """게시한 다른 워크플로를 버전 고정으로 부른다. 그 워크플로의 승인·대기도 이 실행의 대기로 올라온다."""
    async def run(state: WorkflowState, runtime: Runtime[RunContext]) -> dict:
        inputs = {kv.key: render(kv.value, state) for kv in data.inputs}
        result = await child.ainvoke({"inputs": inputs, "doc_label": state.get("doc_label"),
                                      "doc_sources": state.get("doc_sources") or []}, context=runtime.context)
        if result.get("stopped"):
            raise StepError(f"하위 워크플로가 멈췄습니다 — {result['stopped'].get('reason')}")
        missed = [reason for reason in (result.get("undelivered") or {}).values() if reason]
        error = f"하위 워크플로에서 보내지 못했습니다 — {' / '.join(missed)}" if missed else None
        return {"values": {node_id: {"result": result.get("result") or {}, **({"error": error} if error else {})}},
                "undelivered": {node_id: error},
                "doc_label": result.get("doc_label"), "doc_sources": result.get("doc_sources") or []}

    return policy(node_id, data, run)


# (받는 사람 users.id, 제목, 본문, run_id, 읽은 문서 label·sources). 받는 사람이 볼 수 없는 문서면 StepError
Notifier = Callable[[Sequence[int], str, str, str | None, Mapping[str, Any]], Awaitable[None]]


def notify_node(node_id: str, data: NotifyData, *, recipients: Sequence[int], notifier: Notifier | None = None,
                mail: tuple[BaseTool, Sequence[str], ToolGuards] | None = None) -> Node:
    """알림함에 넣거나 메일을 보낸다. 메일은 send_mail 툴을 툴 가드와 함께 불러 정책에 따라 승인을 받는다.
    받는 사람이 볼 수 없는 문서를 읽은 실행이면 둘 다 보내지 않는다.
    거부·반려되면 뒤 칸은 계속 돌리되 이유를 남긴다(undelivered). 그런 칸이 있으면 실행은 '실패'로 끝난다."""
    def missed(error: StepError) -> dict:
        return {"values": {node_id: {"error": str(error)}}, "undelivered": {node_id: str(error)}}

    async def run(state: WorkflowState, runtime: Runtime[RunContext]) -> dict:
        title, body = _text(render(data.title, state)), _text(render(data.message, state)) if data.message else ""
        if data.channel == "mail":
            tool, emails, guards = mail
            try:
                value, update = await call_tool(tool, {"to": list(emails), "subject": title, "body": body or title},
                                                f"wf-{node_id}", guards, state, runtime)
            except StepError as error:
                return missed(error)
            return {"values": {node_id: {"sent": value}}, "undelivered": {node_id: None}, **update}
        try:
            await notifier(recipients, title, body, runtime.context.run_id, _read_docs(state))
        except StepError as error:
            return missed(error)
        return {"values": {node_id: {"notified": len(recipients)}}, "undelivered": {node_id: None}}

    return run
