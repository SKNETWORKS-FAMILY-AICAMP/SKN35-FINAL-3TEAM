"""개발자 모드 워크플로 실행기.

저장한 그래프(routers/workflows.py 의 WorkflowGraph 모양)를 시작 노드부터 실행 순서 선을 따라 돌린다.
도구 실행은 채팅과 같은 AgentRunner.execute_tool 경로라서 권한(ABAC) 검사·승인·감사 기록을 그대로 거친다.
워크플로가 권한을 우회하는 통로가 되면 안 된다.

변수: 프롬프트·검색 질문·조건 값에 {{이름}} 을 쓰면 바뀐다.
  {{input}}   시작 노드의 입력 변수 (시작 노드에서 이름을 바꿨으면 그 이름)
  {{input.customer_id}}  시작 노드에 정의한 입력 항목 값 (input_fields 참고). {{customer_id}} 로도 쓸 수 있다
  {{last}}    바로 앞 단계의 결과
  {{last.total}} / {{3.items[0].id}}  출력 JSON에서 필드 또는 배열 항목 선택
  {{3}}       노드 id 3 의 결과,  {{노드 이름}}  이름이 하나뿐인 노드의 결과
  비워 두면 앞 단계 결과({{last}})를 쓴다.

진행 이벤트 (화면 실행 패널이 노드에 상태를 그린다. 채팅 진행 이벤트 harness/progress.py 와 같은 모양에 node_id 를 더했다):
  {"type": "step", "id": "node:3", "node_id": "3", "kind": "tool", "label": "만기 고객 조회",
   "status": "running|waiting|done|denied|error|skipped", "detail": ..., "branch": "true"?, "elapsed_ms": ..., "output": ...?}
  waiting 이벤트에는 승인할 call_id 가 실린다 (POST /api/approvals/{call_id} 로 답한다).
  output 은 결과 미리보기(최대 OUTPUT_PREVIEW 자)다. 실행 기록(workflow_run.steps)에는 실행한 본인만 본다.

실패 처리 (LLM·문서 검색·도구·에이전트 노드만. 노드 data 의 값):
  retries    실패하면 다시 시도할 횟수 (0~3). 쓰기·발송 도구를 쓰는 노드는 중복 실행을 막으려고 재시도하지 않는다
  timeoutSec 노드 하나의 제한 시간 (초). 사람 승인을 기다리는 시간은 빼고 잰다
  onError    stop(기본, 실행 멈춤) | default(fallback 값을 결과로 쓰고 계속) | branch("error" 실패 경로로 계속)
  권한 거부·승인 반려는 실패가 아니라 막힘이다. 재시도·대체값으로 넘어가지 않는다 (권한 우회 방지).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from jsonschema import Draft202012Validator

from contracts.harness import LLMClient, Message, RequiredToolLLMClient, ToolRegistry, ToolSpec
from contracts.permission import (
    ApprovalHandler,
    AuditLogger,
    AuditRecord,
    Decision,
    PermissionResult,
    Principal,
    ToolCall,
)
from harness.progress import OnEvent

log = logging.getLogger(__name__)

OUTPUT_PREVIEW = 1000
MAX_LLM_CALLS = 30  # 한 번 실행에서 LLM 을 부를 수 있는 최대 횟수 (에이전트 노드 반복 포함)
SEARCH_TOOL = "search_doc"
APPROVAL_TOOL = "workflow_approval"  # 사람 승인 노드의 감사 기록·승인 카드에 쓰는 이름 (등록된 툴이 아니다)
LLM_SYSTEM = ("너는 은행 직원의 업무를 돕는다. 주어진 내용만으로 답하고, 내용에 없는 사실·숫자는 지어내지 않는다. "
              "내부 값(JSON, 문서 ID)은 그대로 옮기지 말고 사람이 읽을 문장으로 정리한다.")
ARGS_SYSTEM = ("아래 입력을 보고 도구 '{label}' 을 한 번 호출한다. 인자는 입력에 있는 값만 쓰고 지어내지 않는다.")
_VAR = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
_FIELD_REF = re.compile(r"(last|[1-9][0-9]*)([.\[].*)")
_FIELD_PART = re.compile(r"\.([A-Za-z_][A-Za-z0-9_-]*)|\[([0-9]+)\]")
_FLOW_HANDLES = {"out", "true", "false", "case_1", "case_2", "default", "approved", "rejected", "error"}
RECOVERABLE = {"llm", "rag_search", "tool", "agent"}
# 결재선 역할 (에이전트 노드 data.role). 역할마다 쓸 수 있는 툴 효과. 판정은 정책 role-effect 규칙이 한다
ROLE_EFFECTS = {"lookup": ["read"], "maker": ["read", "write"], "checker": ["read"], "executor": ["read", "write", "send"]}
ROLE_LABELS = {"lookup": "조회", "maker": "작성", "checker": "검증", "executor": "실행"}
# 역할을 정하지 않은 에이전트·도구 요소: 조회·작성만 (발송은 실행 역할 에이전트만 한다, 정책 role-effect)
NO_ROLE_EFFECTS = ["read", "write"]
# 검증 역할의 답이 '통과'로 시작해야 검증을 거친 것으로 본다 ('통과하지 못' 같은 답은 아니다)
_PASSED = re.compile(r"^[\W_]*통과(?!\s*(?:하지|못|불가|실패))")


def role_problem(graph: dict, effects: dict[str, str]) -> str | None:
    """저장 전 결재선 검사. effects: 툴 이름 → 효과. 문제가 없으면 None.
    - 발송 툴이 연결된 에이전트는 실행(executor) 역할이어야 한다
    - 실행 역할 에이전트 앞(실행 흐름 위쪽)에 검증(checker) 역할 에이전트가 있어야 한다
    실행 때도 정책(role-effect, unchecked-send)이 같은 것을 막는다. 저장 때 미리 알려 주려는 것이다."""
    nodes = {n["id"]: n for n in graph.get("nodes") or []}
    edges = graph.get("edges") or []
    parents: dict[str, set[str]] = {}
    for e in edges:
        if e.get("targetHandle") == "in":
            parents.setdefault(e["target"], set()).add(e["source"])

    def upstream(node_id: str) -> set[str]:
        seen: set[str] = set()
        todo = list(parents.get(node_id, ()))
        while todo:
            current = todo.pop()
            if current not in seen:
                seen.add(current)
                todo.extend(parents.get(current, ()))
        return seen

    for node_id, node in nodes.items():
        data = node.get("data") or {}
        if data.get("kind") == "tool" and effects.get(data.get("toolName") or "") == "send" and node_id in parents:
            return (f"'{data.get('name') or node_id}' 발송 도구는 실행 흐름에 바로 둘 수 없습니다. "
                    "실행 역할 에이전트에 연결하고 그 앞에 검증 역할 에이전트를 두어 주세요.")
        if data.get("kind") != "agent":
            continue
        name = data.get("name") or node_id
        role = data.get("role")
        tools = [nodes[e["source"]]["data"].get("toolName") for e in edges
                 if e.get("target") == node_id and e.get("targetHandle") == "tool" and e.get("source") in nodes]
        sends = [t for t in tools if effects.get(t or "") == "send"]
        if sends and role != "executor":
            return f"'{name}' 에 발송 도구({', '.join(sends)})가 연결돼 있어 역할을 '실행'으로 정해야 합니다."
        if role in ROLE_EFFECTS:
            allowed = set(ROLE_EFFECTS[role])
            wrong = [t for t in tools if effects.get(t or "") and effects[t] not in allowed]
            if wrong:
                return f"'{name}' 은 {ROLE_LABELS[role]} 역할이라 {', '.join(wrong)} 도구를 쓸 수 없습니다."
        if role == "executor" and not any((nodes[u].get("data") or {}).get("role") == "checker"
                                          for u in upstream(node_id) if u in nodes):
            return f"'{name}' (실행) 앞에 검증 역할 에이전트를 두어야 합니다."
    return None  # 실패 처리(재시도·제한 시간·대체값)를 둘 수 있는 노드
MAX_RETRIES = 3


INPUT_TYPES = ("text", "paragraph", "number", "date", "select")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def input_fields(graph: dict) -> list[dict]:
    """시작 노드에 정의한 입력 항목 [{name, label, type, required, options}]. 없으면 []."""
    for node in graph.get("nodes", []):
        if node.get("data", {}).get("kind") == "start":
            return [f for f in node["data"].get("inputs") or [] if f.get("name")]
    return []


def check_inputs(graph: dict, inputs: dict | None) -> dict[str, str]:
    """입력 항목 값을 검사해 문자열로 맞춘다. 필수 값이 없거나 형식이 틀리면 WorkflowError."""
    inputs = inputs or {}
    values: dict[str, str] = {}
    for f in input_fields(graph):
        name, label = f["name"], f.get("label") or f["name"]
        raw = inputs.get(name)
        value = "" if raw is None else str(raw).strip()
        if not value:
            if f.get("required"):
                raise WorkflowError(f"필수 입력 '{label}' 이(가) 비어 있습니다.")
            values[name] = ""
            continue
        kind = f.get("type") or "text"
        if kind == "number":
            try:
                float(value.replace(",", ""))
            except ValueError:
                raise WorkflowError(f"'{label}' 에는 숫자를 넣어야 합니다.") from None
        elif kind == "date" and not _DATE.match(value):
            raise WorkflowError(f"'{label}' 은(는) YYYY-MM-DD 형식이어야 합니다.")
        elif kind == "select" and value not in (f.get("options") or []):
            raise WorkflowError(f"'{label}' 은(는) 정해진 선택지 중 하나여야 합니다.")
        values[name] = value
    return values


def input_summary(graph: dict, values: dict[str, str]) -> str:
    """자유 입력이 없을 때 시작 노드의 결과({{last}})로 쓸 '항목: 값' 줄들."""
    return "\n".join(f"{f.get('label') or f['name']}: {values[f['name']]}"
                     for f in input_fields(graph) if values.get(f["name"]))


class WorkflowError(Exception):
    """그래프를 실행할 수 없다 (시작 노드 없음 등). 화면에 그대로 보여 줄 문장."""


class _Stop(Exception):
    """노드가 막혀(권한 거부·반려) 실행을 멈춘다."""

    def __init__(self, status: str, detail: str, *, final: bool = False):
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.final = final  # 재시도·대체값으로도 넘어가지 않는다 (LLM 호출 한도 등)


@dataclass
class WorkflowResult:
    run_id: str
    status: str  # completed | denied | error
    output: str = ""
    detail: str = ""
    llm_calls: int = 0


@dataclass
class _Run:
    run_id: str
    workflow_id: str
    principal: Principal
    outputs: dict[str, str] = field(default_factory=dict)
    values: dict[str, str] = field(default_factory=dict)  # 변수 이름 → 값
    llm_calls: int = 0
    session_id: str = ""  # 채팅에서 실행하면 그 대화 id (승인 카드가 그 대화에 뜬다). 아니면 workflow:{run_id}
    current: str | None = None  # 지금 실행 중인 노드 id (도구 승인 이벤트를 이 노드에 붙인다)
    rejected: bool = False  # 사람 승인 노드에서 반려·시간 초과가 있었는가
    waiting_since: float | None = None  # 도구 승인 대기 시작 (노드 제한 시간에서 뺀다)
    waited: float = 0.0  # 지금 노드에서 승인을 기다린 시간 합
    checked: bool = False  # 검증(checker) 역할 에이전트를 거쳤는가 (실행 역할은 이것이 참일 때만 보낸다)


class WorkflowRunner:
    retry_delay = 1.0  # 재시도 사이 대기 (초, 시도마다 늘린다). 테스트는 0 으로 둔다

    def __init__(
        self,
        *,
        llm: LLMClient,
        tools: ToolRegistry,
        executor,  # AgentRunner (execute_tool 만 쓴다). on_event 로 승인 대기 이벤트를 넘겨받는다
        approver: ApprovalHandler,
        audit: AuditLogger,
        max_turns: int = 6,
        on_event: OnEvent | None = None,
    ) -> None:
        self.llm = llm
        self.tools = tools
        self.executor = executor
        self.approver = approver
        self.audit = audit
        self.max_turns = max_turns
        self._on_event = on_event
        self._run: _Run | None = None

    # ── 이벤트 ──────────────────────────────────────────────

    async def _emit(self, node: dict, status: str, **extra: Any) -> None:
        if self._on_event is None:
            return
        event = {"type": "step", "id": f"node:{node['id']}", "node_id": node["id"], "kind": node["data"]["kind"],
                 "label": node["data"].get("name") or node["data"]["kind"], "status": status, "detail": None}
        event.update({k: v for k, v in extra.items() if v is not None})
        try:
            await self._on_event(event)
        except Exception:
            log.warning("워크플로 진행 이벤트 전달 실패", exc_info=True)

    async def tool_progress(self, event: dict) -> None:
        """AgentRunner 의 진행 이벤트 중 승인 대기만 지금 노드의 이벤트로 바꿔 보낸다."""
        run = self._run
        if run is None or run.current is None or event.get("kind") != "approval":
            return
        node = self._nodes[run.current]
        call_id = str(event.get("id", "")).removeprefix("approval:")
        if event.get("status") == "waiting":
            run.waiting_since = time.monotonic()
            approver = event.get("approver_name")  # 상급자 승인: 실행한 사람은 버튼 없이 기다린다
            await self._emit(node, "waiting", detail=f"{approver}님 승인 대기" if approver else "승인 대기", call_id=call_id,
                             routed=True if approver else None)
        else:
            if run.waiting_since is not None:
                run.waited += time.monotonic() - run.waiting_since
                run.waiting_since = None
            await self._emit(node, "running", detail=event.get("detail"))

    # ── 실행 ────────────────────────────────────────────────

    async def run(self, graph: dict, user_input: str, principal: Principal, *, inputs: dict | None = None,
                  workflow_id: str = "draft", run_id: str | None = None,
                  session_id: str | None = None) -> WorkflowResult:
        fields = check_inputs(graph, inputs)  # 틀린 입력은 아무것도 실행하기 전에 막는다
        if not user_input.strip():
            user_input = input_summary(graph, fields)
        nodes = {n["id"]: n for n in graph.get("nodes", [])}
        self._nodes = nodes
        flow = [e for e in graph.get("edges", []) if e.get("sourceHandle") in _FLOW_HANDLES and e.get("targetHandle") == "in"]
        resources = [e for e in graph.get("edges", []) if e.get("sourceHandle") == "resource"]
        starts = [n for n in nodes.values() if n["data"]["kind"] == "start"]
        if len(starts) != 1:
            raise WorkflowError("시작 요소가 정확히 하나 있어야 실행할 수 있습니다.")
        if not any(n["data"]["kind"] == "end" for n in nodes.values()):
            raise WorkflowError("종료 요소가 있어야 실행할 수 있습니다.")

        run = _Run(run_id or str(uuid.uuid4()), workflow_id, principal)
        for name, value in fields.items():
            run.values[f"input.{name}"] = value
            run.values.setdefault(name, value)
        run.session_id = session_id or f"workflow:{run.run_id}"
        self._run = run
        order = _topological(nodes, flow)
        active_edges: set[int] = set()
        incoming: dict[str, list[int]] = {nid: [] for nid in nodes}
        for i, e in enumerate(flow):
            incoming[e["target"]].append(i)
        flow_nodes = {e["source"] for e in flow} | {e["target"] for e in flow} | {starts[0]["id"]}
        result_output: str | None = None

        for nid in order:
            node = nodes[nid]
            if nid not in flow_nodes:
                continue  # 에이전트에 붙은 모델·도구 (실행 순서 밖)
            kind = node["data"]["kind"]
            live = [i for i in incoming[nid] if i in active_edges]
            if kind != "start" and not live:
                await self._emit(node, "skipped")
                continue
            last = run.outputs.get(flow[live[0]]["source"], "") if live else user_input
            run.current = nid
            await self._emit(node, "running")
            started = time.monotonic()
            try:
                output, branch, handled = await self._guarded(node, last, user_input, resources)
            except _Stop as stop:
                await self._emit(node, stop.status, detail=stop.detail, elapsed_ms=_ms(started))
                return WorkflowResult(run.run_id, "denied" if stop.status == "denied" else "error",
                                      detail=stop.detail, llm_calls=run.llm_calls)
            except Exception as e:
                log.warning("워크플로 노드 실패 (%s %s)", kind, nid, exc_info=True)
                await self._emit(node, "error", detail=_error_text(e), elapsed_ms=_ms(started))
                return WorkflowResult(run.run_id, "error", detail=_error_text(e), llm_calls=run.llm_calls)
            run.outputs[nid] = output
            name = (node["data"].get("name") or "").strip()
            if name:
                run.values.setdefault(name, output)
            if handled is None:
                await self._emit(node, "done", branch=branch, elapsed_ms=_ms(started), output=output[:OUTPUT_PREVIEW])
            else:  # 실패했지만 대체값·실패 경로로 계속한다
                how = "실패 경로로 진행" if branch == "error" else "대체값으로 진행"
                await self._emit(node, "error", detail=f"{handled} → {how}", branch=branch, elapsed_ms=_ms(started),
                                 output=output[:OUTPUT_PREVIEW])
            for i, e in enumerate(flow):
                if e["source"] == nid and e["sourceHandle"] == (branch or "out"):
                    active_edges.add(i)
            if kind == "end":
                result_output = output
        run.current = None
        if result_output is None:
            if run.rejected:  # 반려 경로를 연결하지 않았으면 거기서 끝난다
                return WorkflowResult(run.run_id, "denied", detail="승인이 반려되어 실행을 멈췄습니다.", llm_calls=run.llm_calls)
            return WorkflowResult(run.run_id, "error", detail="종료 요소까지 도달한 경로가 없습니다.", llm_calls=run.llm_calls)
        return WorkflowResult(run.run_id, "completed", output=result_output, llm_calls=run.llm_calls)

    async def _guarded(self, node: dict, last: str, user_input: str,
                       resources: list[dict]) -> tuple[str, str | None, str | None]:
        """노드를 실패 처리 설정대로 실행한다. (결과, 분기, 넘어간 실패 내용 또는 None)."""
        data, run = node["data"], self._run
        if data["kind"] not in RECOVERABLE:
            return (*await self._node(node, last, user_input, resources), None)
        retries = min(max(int(data.get("retries") or 0), 0), MAX_RETRIES)
        if retries and not await self._safe_to_retry(node, resources):
            retries = 0
        timeout = data.get("timeoutSec")
        attempt = 0
        while True:
            run.waited, run.waiting_since = 0.0, None
            try:
                work = self._node(node, last, user_input, resources)
                output, branch = await (self._limited(work, float(timeout)) if timeout else work)
                return output, branch, None
            except _Stop as stop:
                if stop.status == "denied" or stop.final:
                    raise
                error = stop.detail
            except WorkflowError:
                raise
            except TimeoutError:
                error = f"{timeout}초 안에 끝나지 않았습니다."
            except Exception as e:
                log.warning("워크플로 노드 실패 (%s %s)", data["kind"], node["id"], exc_info=True)
                error = _error_text(e)
            if attempt < retries:
                attempt += 1
                await self._emit(node, "running", detail=f"실패해 다시 시도합니다 ({attempt}/{retries}): {error}")
                await asyncio.sleep(self.retry_delay * attempt)
                continue
            mode = data.get("onError") or "stop"
            if mode == "default":
                return data.get("fallback") or "", None, error
            if mode == "branch":
                return error, "error", error
            raise _Stop("error", error)

    async def _limited(self, work, seconds: float):
        """제한 시간 안에 끝내지 못하면 TimeoutError. 승인을 기다리는 시간은 재지 않는다."""
        run, task = self._run, asyncio.ensure_future(work)
        started = time.monotonic()
        while True:
            now = time.monotonic()
            waiting = run.waiting_since is not None
            left = started + seconds + run.waited + (now - run.waiting_since if waiting else 0.0) - now
            if waiting:
                left = max(left, 1.0)  # 승인 대기 중에는 끊지 않는다 (승인에는 따로 시간 제한이 있다)
            elif left <= 0:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
                raise TimeoutError
            done, _ = await asyncio.wait({task}, timeout=left)
            if done:
                return task.result()

    async def _safe_to_retry(self, node: dict, resources: list[dict]) -> bool:
        """같은 일을 두 번 해도 되는가. 조회(read) 도구만 쓰면 된다. 쓰기·발송은 중복될 수 있어 재시도하지 않는다."""
        kind = node["data"]["kind"]
        if kind == "tool":
            names = [node["data"].get("toolName")]
        elif kind == "agent":
            names = [self._nodes[e["source"]]["data"].get("toolName") for e in resources
                     if e["target"] == node["id"] and e.get("targetHandle") == "tool" and e["source"] in self._nodes]
        else:
            return True
        for name in names:
            tool = await self.tools.get(name or "")
            if tool is not None and tool.spec.effect != "read":
                return False
        return True

    async def _node(self, node: dict, last: str, user_input: str, resources: list[dict]) -> tuple[str, str | None]:
        data, run = node["data"], self._run
        kind = data["kind"]
        if kind == "start":
            run.values[(data.get("variable") or "input").strip() or "input"] = user_input
            run.values.setdefault("input", user_input)
            return user_input, None
        if kind == "end":
            if data.get("variable"):
                run.values[data["variable"]] = last
            return last, None
        if kind == "llm":
            text = self._render(data.get("prompt"), last)
            return await self._ask([Message("system", LLM_SYSTEM), Message("user", text)]), None
        if kind == "rag_search":
            return await self._tool(SEARCH_TOOL, self._render(data.get("query"), last)), None
        if kind == "tool":
            template = data.get("argumentsTemplate")
            if template and template.strip():
                return await self._tool(data.get("toolName") or "", "", self._mapped_arguments(template, last)), None
            return await self._tool(data.get("toolName") or "", self._render(data.get("prompt"), last)), None
        if kind == "agent":
            return await self._agent(node, last, resources), None
        if kind == "condition":
            expression = data.get("expression") or ""
            operator = data.get("operator") or "=="
            expected = data.get("compareValue") or ""
            reference = _VAR.fullmatch(expression.strip())
            field = _FIELD_REF.fullmatch(reference[1].strip()) if reference else None
            if field and operator in (">", "<", ">=", "<="):
                number = self._field_value(field, last)
                if type(number) not in (int, float) or (isinstance(number, float) and not math.isfinite(number)):
                    raise WorkflowError("비교할 출력 필드에 JSON 숫자가 필요합니다.")
                try:
                    threshold = float(expected.strip().replace(",", ""))
                except ValueError:
                    raise WorkflowError("비교 기준값에 숫자가 필요합니다.") from None
                if not math.isfinite(threshold):
                    raise WorkflowError("비교 기준값에 유한한 숫자가 필요합니다.")
                matched = {">": number > threshold, "<": number < threshold,
                           ">=": number >= threshold, "<=": number <= threshold}[operator]
                return str(number), "true" if matched else "false"
            value = self._render(expression, last)
            return value, "true" if _compare(value, operator, expected) else "false"
        if kind == "router":
            value = self._render(data.get("expression"), last)
            for handle, field_name in (("case_1", "case1"), ("case_2", "case2")):
                case = (data.get(field_name) or "").strip()
                if case and case.casefold() in value.casefold():
                    return value, handle
            return value, "default"
        if kind == "human_approval":
            return last, await self._approval(node, last)
        raise WorkflowError(f"실행할 수 없는 요소입니다: {kind}")

    # ── 노드별 ──────────────────────────────────────────────

    def _field_value(self, reference: re.Match, last: str) -> Any:
        source, path = reference.groups()
        raw = last if source == "last" else self._run.outputs.get(source)
        if raw is None:
            raise WorkflowError(f"노드 {source}의 출력이 없습니다.")
        try:
            value = json.loads(raw)
        except ValueError:
            raise WorkflowError(f"{source} 출력을 JSON으로 읽을 수 없습니다.") from None
        offset = 0
        while offset < len(path):
            part = _FIELD_PART.match(path, offset)
            if not part:
                raise WorkflowError(f"출력 필드 경로가 올바르지 않습니다: {source}{path}")
            field, index = part.groups()
            if field is not None and isinstance(value, dict) and field in value:
                value = value[field]
            elif index is not None and isinstance(value, list) and len(index) <= 9 and int(index) < len(value):
                value = value[int(index)]
            else:
                raise WorkflowError(f"출력에 해당 필드 또는 배열 항목이 없습니다: {source}{path}")
            offset = part.end()
        return value

    def _mapped_arguments(self, template: str, last: str) -> dict:
        try:
            arguments = json.loads(template)
        except ValueError:
            raise WorkflowError("도구 인자 매핑을 JSON으로 읽을 수 없습니다.") from None
        if not isinstance(arguments, dict):
            raise WorkflowError("도구 인자 매핑은 JSON 객체여야 합니다.")

        def resolve(value: Any) -> Any:
            if isinstance(value, dict):
                return {key: resolve(item) for key, item in value.items()}
            if isinstance(value, list):
                return [resolve(item) for item in value]
            if isinstance(value, str):
                if not _VAR.search(value):
                    return value
                reference = _VAR.fullmatch(value.strip())
                if reference:
                    field = _FIELD_REF.fullmatch(reference[1].strip())
                    if field:
                        return self._field_value(field, last)
                rendered = self._render(value, last)
                if reference and rendered == value:
                    raise WorkflowError(f"도구 인자에 사용할 값을 찾을 수 없습니다: {value}")
                return rendered
            return value

        return resolve(arguments)

    def _render(self, template: str | None, last: str) -> str:
        if not (template or "").strip():
            return last
        names: dict[str, list[str]] = {}
        for nid, node in self._nodes.items():
            if nid in self._run.outputs:
                names.setdefault((node["data"].get("name") or "").strip(), []).append(nid)

        def value(match: re.Match) -> str:
            key = match.group(1).strip()
            field = _FIELD_REF.fullmatch(key)
            if field:
                resolved = self._field_value(field, last)
                return resolved if isinstance(resolved, str) else json.dumps(resolved, ensure_ascii=False)
            if key == "last":
                return last
            if key.startswith("input.") and key in self._run.values:
                return self._run.values[key]
            if key in self._run.outputs:
                return self._run.outputs[key]
            if len(names.get(key, [])) == 1:
                return self._run.outputs[names[key][0]]
            if key in self._run.values:
                return self._run.values[key]
            return match.group(0)  # 모르는 변수는 그대로 둔다 (실행 결과에서 보이도록)

        return _VAR.sub(value, template)

    async def _ask(self, messages: list[Message], tools: list[ToolSpec] | None = None) -> str:
        reply = await self._chat(messages, tools or [])
        return reply.content.strip()

    async def _chat(self, messages: list[Message], tools: list[ToolSpec], *, required: ToolSpec | None = None) -> Message:
        run = self._run
        if run.llm_calls >= MAX_LLM_CALLS:
            raise _Stop("error", f"한 번 실행에서 LLM 을 {MAX_LLM_CALLS}번 넘게 부를 수 없습니다.", final=True)
        run.llm_calls += 1
        if required is not None and isinstance(self.llm, RequiredToolLLMClient):
            return (await self.llm.chat_required_tool(messages, required)).message
        return (await self.llm.chat(messages, tools)).message

    def _call(self, name: str, arguments: dict, *, agent: dict | None = None) -> ToolCall:
        """agent: 결재선 역할 {id, role, effects}. 정책이 envelope.checked 와 함께 본다 (permission/context.py)."""
        run = self._run
        # 역할 없는 요소(도구 요소 등)도 에이전트 속성을 싣는다: 발송은 실행 역할만 (정책 role-effect)
        agent = agent or {"id": f"workflow:{run.workflow_id}", "role": None, "effects": NO_ROLE_EFFECTS}
        context: dict = {"envelope": {"checked": run.checked}, "agent": agent}
        return ToolCall(call_id=f"wf-{uuid.uuid4().hex[:12]}", tool_name=name, arguments=arguments,
                        principal=run.principal, session_id=run.session_id,
                        agent_id=f"workflow:{run.workflow_id}", run_id=run.run_id, context=context)

    async def _execute(self, call: ToolCall) -> str:
        outcome = await self.executor.execute_tool(call)
        if outcome.denial is not None:
            words = {"deny": "권한 정책으로 막혔습니다", "rejected": "승인이 반려됐습니다", "timeout": "승인 시간이 지났습니다"}
            why = words.get(outcome.denial.kind, '실행하지 않았습니다')
            reason = (getattr(outcome.denial, "reason", "") or "").strip()
            if outcome.denial.kind == "deny" and reason:  # 정책 문구 (예: 결재선 규칙의 이유)를 그대로 보인다
                why = f"{why}. {reason}"
            raise _Stop("denied", f"{outcome.label or call.tool_name}: {why}")
        content = outcome.message.content
        if not outcome.ok:
            raise _Stop("error", content.removeprefix("error: ")[:300])
        return content

    async def _tool(self, name: str, text: str, arguments: dict | None = None) -> str:
        tool = await self.tools.get(name)
        if tool is None:
            raise _Stop("error", f"등록되지 않은 도구입니다: {name or '(비어 있음)'}")
        spec = tool.spec
        if arguments is not None:
            error = next(Draft202012Validator(spec.parameters).iter_errors(arguments), None)
            if error:
                path = ".".join(map(str, error.absolute_path))
                raise WorkflowError(f"도구 인자가 입력 명세와 일치하지 않습니다{': ' + path if path else '.'}")
            return await self._execute(self._call(name, arguments))
        props = spec.parameters.get("properties", {}) if isinstance(spec.parameters, dict) else {}
        required = spec.parameters.get("required", []) if isinstance(spec.parameters, dict) else []
        if not props:
            return await self._execute(self._call(name, {}))
        if len(required) == 1 and props.get(required[0], {}).get("type") == "string" and len(props) == 1:
            # 문자열 인자 하나짜리 (예: 문서 검색 query) 는 입력을 그대로 넣는다. LLM 을 부르지 않아 빠르고 결과가 일정하다
            return await self._execute(self._call(name, {required[0]: text}))
        reply = await self._chat([Message("system", ARGS_SYSTEM.format(label=spec.label)), Message("user", text)],
                                 [spec], required=spec)
        calls = [c for c in reply.tool_calls if c.tool_name == name]
        if not calls:
            raise _Stop("error", f"'{spec.label}' 에 넣을 값을 입력에서 찾지 못했습니다.")
        return await self._execute(self._call(name, calls[0].arguments))

    async def _agent(self, node: dict, last: str, resources: list[dict]) -> str:
        data = node["data"]
        # 에이전트 등급은 없다 (2026-12-03 결정). 옛 그래프의 minGrade 는 읽지 않는다.
        role = data.get("role") if data.get("role") in ROLE_EFFECTS else None
        agent = {"id": f"workflow:{self._run.workflow_id}/node:{node['id']}", "role": role,
                 "effects": ROLE_EFFECTS[role] if role else NO_ROLE_EFFECTS}
        names = [self._nodes[e["source"]]["data"].get("toolName") for e in resources
                 if e["target"] == node["id"] and e.get("targetHandle") == "tool" and e["source"] in self._nodes]
        specs = []
        for name in dict.fromkeys(n for n in names if n):
            tool = await self.tools.get(name)
            if tool is not None:
                specs.append(tool.spec)
        system = LLM_SYSTEM + ("\n\n[역할]\n" + data["systemPrompt"].strip() if (data.get("systemPrompt") or "").strip() else "")
        if role:
            system += f"\n\n[결재선 역할] {ROLE_LABELS[role]}" + (
                ": 앞 단계 결과를 근거와 대조하세요. 문제가 없으면 첫 줄을 '통과'로 시작하고, 문제가 있으면 '보류'로 시작해 틀린 곳을 짚으세요. "
                "도구로 무엇을 바꾸거나 보내지 않습니다."
                if role == "checker" else "")
        messages = [Message("system", system), Message("user", self._render(data.get("prompt"), last))]
        for _ in range(self.max_turns):
            reply = await self._chat(messages, specs)
            messages.append(reply)
            if not reply.tool_calls:
                if role == "checker" and _PASSED.match(reply.content.strip()):
                    self._run.checked = True  # 검증 역할이 '통과'라고 답했다 → 뒤의 실행 역할이 보낼 수 있다
                return reply.content.strip()
            for call in reply.tool_calls:
                allowed = {s.name for s in specs}
                if call.tool_name not in allowed:
                    content = f"error: 이 에이전트에 연결되지 않은 도구입니다: {call.tool_name}"
                else:
                    content = await self._execute(self._call(call.tool_name, call.arguments, agent=agent))
                messages.append(Message("tool", content, tool_call_id=call.call_id))
        raise _Stop("error", f"에이전트가 {self.max_turns}번 안에 답을 마치지 못했습니다.")

    async def _approval(self, node: dict, last: str) -> str:
        message = (node["data"].get("approvalMessage") or "").strip() or "다음 단계를 진행할까요?"
        call = self._call(APPROVAL_TOOL, {"message": message[:500], "preview": last[:500]})
        result = PermissionResult(Decision.ASK, message, rule_id="workflow-human-approval")
        await self._emit(node, "waiting", detail="승인 대기", call_id=call.call_id)
        outcome = await self.approver.request_approval(call, result)
        await self.audit.log(AuditRecord(call, result, approval=outcome, executed=outcome == "approved"))
        await self._emit(node, "running", detail={"approved": "승인됨", "rejected": "반려됨", "timeout": "시간 초과"}[outcome])
        if outcome != "approved":
            self._run.rejected = True
        return "approved" if outcome == "approved" else "rejected"


def _topological(nodes: dict[str, dict], flow: list[dict]) -> list[str]:
    indegree = dict.fromkeys(nodes, 0)
    for e in flow:
        indegree[e["target"]] += 1
    pending = sorted((nid for nid, d in indegree.items() if d == 0), key=_order_key)
    order: list[str] = []
    while pending:
        nid = pending.pop(0)
        order.append(nid)
        for e in flow:
            if e["source"] == nid:
                indegree[e["target"]] -= 1
                if indegree[e["target"]] == 0:
                    pending.append(e["target"])
                    pending.sort(key=_order_key)
    if len(order) != len(nodes):
        raise WorkflowError("실행 흐름에 순환 연결이 있습니다.")
    return order


def _order_key(nid: str) -> tuple[int, str]:
    return (int(nid), nid) if nid.isdigit() else (10**9, nid)


def _compare(value: str, operator: str, expected: str) -> bool:
    left, right = value.strip(), expected.strip()
    if operator in (">", "<", ">=", "<="):
        try:
            a, b = float(left.replace(",", "")), float(right.replace(",", ""))
        except ValueError:
            return False
        return {">": a > b, "<": a < b, ">=": a >= b, "<=": a <= b}[operator]
    if operator == "contains":
        return right.casefold() in left.casefold()
    if operator == "not_contains":
        return right.casefold() not in left.casefold()
    equal = left.casefold() == right.casefold()
    return equal if operator == "==" else not equal


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _error_text(error: Exception) -> str:
    if isinstance(error, WorkflowError):
        return str(error)
    return "실행 중 오류가 발생했습니다." if not str(error) else f"실행 중 오류: {str(error)[:200]}"

