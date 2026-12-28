"""실행 진행 단계: 답이 나오기까지의 흐름 → 화면 RunStep (프론트 src/api/types.ts, 채팅에 한 줄씩 쌓인다).

단계마다 stage 가 무슨 일인지 알린다.
  plan(계획: 모델이 다음에 할 일을 정함 · 할 일 정리) · search(조회·검색: 읽기 도구) · subagent(서브에이전트에 맡김)
  · tool(작업 실행: 쓰기·발송 도구) · approval(사람 승인 대기) · answer(답 작성) · done(완료)

- 도는 중: Runner 가 그래프를 stream_mode=["tasks", "updates"], subgraphs=True 로 돌리며 넘기는 조각을 StepTracker 가
  읽어 step 이벤트로 보낸다. 모델 호출은 시작할 때(tasks) 단계를 열고, 끝난 결과(updates)로 계획인지 답인지 정한다.
  같은 단계(id)는 실행 중 → 완료/실패/승인 대기로 갱신된다.
- 다 끝난 대화: 체크포인터에 남은 메시지로 같은 단계를 다시 만든다 (steps_from_messages). 서브에이전트 안의 도구 호출은
  서브에이전트 상태에만 있어 다시 만들 수 없고, 서브에이전트 단계 하나로 남는다.
- 답 글은 지금처럼 실행이 끝난 뒤 한 번에 보낸다 (message_delta). 여기서는 단계만 다룬다.
- 보내는 것: 도구·서브에이전트의 화면 이름, 짧게 자른 첫 인자(검색어 등. 문단 번호 같은 내부 번호는 뺀다). 도구 결과·답 본문·프롬프트는 보내지 않는다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.tools import BaseTool

from agents.workflow.compiler import JOIN, LOOP_DONE
from agents.workflow.nodes import error_text
from core.renamed_tools import renamed_tools

logger = logging.getLogger(__name__)

Step = dict[str, Any]
DETAIL_LENGTH = 60
MODEL_NODE = "model"  # 딥에이전트(create_agent) 그래프에서 모델을 부르는 노드

# 딥에이전트가 스스로 붙이는 도구 (tools.yaml 에 없음): 화면 이름, 읽기 여부
BUILTIN_TOOLS = {
    "write_todos": ("할 일 정리", False), "write_file": ("파일 쓰기", False), "edit_file": ("파일 고치기", False),
    "read_file": ("파일 읽기", True), "ls": ("파일 목록", True), "glob": ("파일 찾기", True), "grep": ("파일 내용 찾기", True),
}
GENERAL_SUBAGENT = ("general-purpose", "범용 도우미")
PLAN_LABEL, ANSWER_LABEL, DONE_LABEL = "계획 세우기", "답 작성", "완료"


class StepLabels:
    """도구·서브에이전트 이름 → 화면 이름 (tools.yaml display_name, subagents.yaml label)과 읽기 도구인지."""

    def __init__(self, tools: Mapping[str, BaseTool] | None = None, subagents: Mapping[str, str] | None = None) -> None:
        meta = {name: tool.metadata or {} for name, tool in (tools or {}).items()}
        self.tools = {name: str(m.get("display_name") or name) for name, m in meta.items()}
        self.reads = {name for name, m in meta.items() if m.get("effect") == "read"}
        self.subagents = {GENERAL_SUBAGENT[0]: GENERAL_SUBAGENT[1], **(subagents or {})}

    @classmethod
    def load(cls, tools: Mapping[str, BaseTool]) -> StepLabels:
        try:
            from agents.deep.subagents import load_subagents

            subagents = {key: entry.label for key, entry in load_subagents().items()}
        except Exception:  # 이름을 못 읽어도 실행은 돌아야 한다
            logger.exception("서브에이전트 이름을 읽지 못했습니다")
            subagents = {}
        return cls(tools, subagents)

    def _current(self, name: str) -> str:
        """없앤 도구를 쓴 지난 대화도 지금 도구 이름으로 보이게."""
        return name if name in self.tools else renamed_tools().get(name, name)

    def tool(self, name: str) -> str:
        name = self._current(name)
        return self.tools.get(name) or BUILTIN_TOOLS.get(name, (name,))[0]

    def is_read(self, name: str) -> bool:
        return self._current(name) in self.reads or BUILTIN_TOOLS.get(name, ("", False))[1]

    def subagent(self, name: str) -> str:
        return self.subagents.get(name) or name


def _short(value: Any) -> str | None:
    text = " ".join(str(value).split())
    if not text:
        return None
    return text if len(text) <= DETAIL_LENGTH else text[:DETAIL_LENGTH - 1] + "…"


def _clean(step: Step) -> Step:
    return {k: v for k, v in step.items() if v is not None}


def describe(call: Mapping[str, Any], labels: StepLabels, *, nested: bool = False) -> Step:
    """도구 호출 하나 → 실행 중 단계. 서브에이전트 안의 호출은 nested 로 알린다."""
    name, args = str(call.get("name") or ""), call.get("args") or {}
    if name == "task":
        sub = str(args.get("subagent_type") or "")
        step = {"kind": "subagent", "stage": "subagent", "label": labels.subagent(sub),
                "detail": _short(args.get("description") or "")}
    elif name == "write_todos":
        todos = [t for t in args.get("todos") or [] if isinstance(t, Mapping)]
        doing = next((t.get("content") for t in todos if t.get("status") == "in_progress"), None)
        step = {"kind": "todo", "stage": "plan", "label": labels.tool(name),
                "detail": _short(doing) if doing else (f"{len(todos)}개" if todos else None)}
    else:
        first = args.get("query") or next((v for k, v in args.items() if isinstance(v, str) and v.strip()
                                           and k != "id" and not k.endswith("_id")), None) \
            if isinstance(args, Mapping) else None
        detail = _short(first) if first else None
        stage = "search" if labels.is_read(name) else "tool"
        if nested:
            stage = "subagent"
        step = {"kind": "tool", "stage": stage, "label": labels.tool(name), "detail": detail}
    if nested:
        step["nested"] = True
    return _clean({"id": str(call.get("id") or name), **step, "status": "running"})


def _messages(value: Any) -> Iterable[BaseMessage]:
    """노드 갱신 값에서 메시지를 꺼낸다: {"messages": [...]} · Overwrite · Command · 그 목록."""
    if value is None:
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            yield from _messages(item)
        return
    update = getattr(value, "update", None)  # Command
    if update is not None and not isinstance(value, Mapping):
        yield from _messages(update)
        return
    if isinstance(value, Mapping):
        found = value.get("messages")
        found = getattr(found, "value", found)  # Overwrite
        if isinstance(found, (list, tuple)):
            yield from (m for m in found if isinstance(m, BaseMessage))


class StepTracker:
    """stream 조각을 읽어 단계가 생기거나 바뀔 때마다 publish(step) 한다."""

    def __init__(self, publish: Callable[[Step], None], labels: StepLabels) -> None:
        self.publish = publish
        self.labels = labels
        self.steps: dict[str, Step] = {}
        self._model: str | None = None  # 지금 도는 (맨 위) 모델 호출 단계 id

    def _set(self, step: Step) -> None:
        if self.steps.get(step["id"]) == step:
            return
        self.steps[step["id"]] = step
        self.publish(dict(step))

    def _acted(self) -> bool:
        return any(s["stage"] not in ("plan", "answer") for s in self.steps.values())

    def model_started(self, step_id: str) -> None:
        """모델 호출 시작: 아직 아무것도 안 했으면 계획, 도구 결과를 받은 뒤면 답 작성으로 본다 (끝나면 결과로 고친다)."""
        self._model = step_id
        stage, label = ("answer", ANSWER_LABEL) if self._acted() else ("plan", PLAN_LABEL)
        self._set({"id": step_id, "kind": "model", "stage": stage, "label": label, "status": "running"})

    def model_finished(self, message: AIMessage, step_id: str | None = None) -> None:
        """모델 답이 왔다: 도구를 부르면 계획, 아니면 답 작성."""
        step_id = step_id or self._model or f"model:{message.id or len(self.steps)}"
        self._model = None
        stage, label = ("plan", PLAN_LABEL) if message.tool_calls else ("answer", ANSWER_LABEL)
        self._set({"id": step_id, "kind": "model", "stage": stage, "label": label, "status": "done"})

    def feed(self, namespace: Sequence[str], mode: str, data: Any) -> None:
        nested = bool(namespace)
        if mode == "tasks":
            if not nested and isinstance(data, Mapping) and data.get("name") == MODEL_NODE and "input" in data:
                self.model_started(f"model:{data.get('id')}")
            return
        if not isinstance(data, Mapping):
            return
        for node, value in data.items():
            if node.startswith("__"):  # __interrupt__ 등은 끝날 때 처리한다
                continue
            for message in _messages(value):
                if isinstance(message, AIMessage):
                    if not nested and node == MODEL_NODE:
                        self.model_finished(message)
                    for call in message.tool_calls:
                        if call.get("id") not in self.steps:
                            self._set(describe(call, self.labels, nested=nested))
                elif isinstance(message, ToolMessage) and message.tool_call_id in self.steps:
                    status = "failed" if message.status == "error" else "done"
                    self._set({**self.steps[message.tool_call_id], "status": status})

    def finish(self, status: str) -> None:
        """실행이 끝났다: 아직 도는 단계를 정리하고, 다 끝났으면 완료 단계를 붙인다.

        승인 대기로 멈췄으면 그 도구 단계는 사람 승인 칸(approval)으로 옮긴다.
        """
        for step in list(self.steps.values()):
            if step["status"] != "running":
                continue
            if status == "waiting" and step["kind"] in ("tool", "subagent") and not step.get("nested"):
                self._set({**step, "stage": "approval", "status": "waiting"})
            else:
                self._set({**step, "status": "failed" if status in ("failed", "waiting") else "done"})
        if status == "completed":
            self._set({"id": "done", "kind": "model", "stage": "done", "label": DONE_LABEL, "status": "done"})


def steps_from_messages(messages: Sequence[BaseMessage], labels: StepLabels, *, completed: bool = True) -> list[Step]:
    """한 번의 답(사람 말 뒤 ~ AI 답까지)에 쌓인 메시지 → 단계 목록 (지난 대화 다시 보기)."""
    tracker = StepTracker(lambda step: None, labels)
    for index, message in enumerate(messages):
        if isinstance(message, AIMessage):
            tracker.model_finished(message, f"model:{message.id or index}")
        tracker.feed((), "updates", {"history": {"messages": [message]}})
    tracker.finish("completed" if completed else "stopped")
    return list(tracker.steps.values())


class WorkflowLog:
    """워크플로 칸마다 언제 시작해 어떻게 끝났는지. 지나가는 node 이벤트를 모아 두었다가 workflow_run.output 에 남긴다
    (실패·멈춤이면 그래프 상태가 돌아오지 않아, 여기 모은 값이 어디까지 됐는지 보여 주는 유일한 기록이다)."""

    def __init__(self, made: Sequence[dict] = ()) -> None:
        self.steps: dict[str, dict[str, Any]] = {}
        self.values: dict[str, Any] = {}
        self.made = made  # 이번에 도구가 문서함에 저장한 문서 (RunContext.made, 도는 동안 쌓인다)

    def add(self, event: Mapping[str, Any]) -> None:
        if event.get("type") != "node" or "activity" in event:
            return
        now, node_id, status = datetime.now(timezone.utc).isoformat(), event["node_id"], event["status"]
        step = self.steps.get(node_id)
        if status == "running" and (step is None or step["status"] != "running"):
            step = {"started_at": now}  # 되돌아와 다시 돌면 새로 센다
        self.steps[node_id] = {**(step or {"started_at": now}), "status": status,
                               **({} if status == "running" else {"finished_at": now})}
        if "output" in event:
            self.values[node_id] = event["output"]

    def close(self, status: str) -> None:
        """실행이 끝났는데 도는 중으로 남은 칸: 실패·멈춤이면 거기서 끊긴 것이다."""
        for step in self.steps.values():
            if step["status"] == "running":
                step.update(status="done" if status == "completed" else "failed" if status == "failed" else "skipped",
                            finished_at=datetime.now(timezone.utc).isoformat())

    def merge(self, output: Mapping[str, Any] | None) -> dict[str, Any]:
        """앞서 저장한 결과(승인 전까지)에 이번에 돈 칸을 더한 output. 승인·대기 칸은 처음 물은 때부터 센다."""
        output = dict(output or {})
        steps = dict(output.get("steps") or {})
        for node_id, step in self.steps.items():
            before = steps.get(node_id)
            started = before["started_at"] if before and before["status"] == "waiting" else step["started_at"]
            steps[node_id] = {**step, "started_at": started}
        documents = {doc["document_id"]: doc for doc in [*(output.get("documents") or []), *self.made]}
        return {**output, "steps": steps, "nodes": {**(output.get("nodes") or {}), **self.values}, "documents": list(documents.values())}


def workflow_progress(publish: Callable[[dict], None], loops: frozenset[str] = frozenset(),
                      labels: StepLabels | None = None) -> Callable[[Sequence[str], str, Any], None]:
    """워크플로 stream 조각(tasks)으로 바깥 그래프의 칸이 시작·끝날 때마다 node 이벤트를 낸다 (실행 중 지금 단계 표시).

    에이전트 안쪽(서브그래프)에서는 지금 부르는 도구 이름만 activity 로 알린다 (labels 를 줄 때. 오래 도는 칸이 멈춘 것처럼 보이지 않게).
    반복 칸(loops)은 항목 처리 중에는 실행 중이고 결과를 모은 뒤에 끝난다.
    실행이 끝나면 live_runs 가 모든 칸 값을 한 번 더 보낸다.
    """
    def inside(namespace: Sequence[str], data: Mapping[str, Any]) -> None:
        for node, value in data.items():
            if node.startswith("__"):  # __interrupt__ 등
                continue
            for message in _messages(value):
                for call in message.tool_calls if isinstance(message, AIMessage) else ():
                    step = describe(call, labels)
                    publish({"type": "node", "node_id": namespace[0].partition(":")[0].partition("__")[0], "status": "running",
                             "activity": " · ".join(filter(None, (step["label"], step.get("detail"))))})

    def feed(namespace: Sequence[str], mode: str, data: Any) -> None:
        if not isinstance(data, Mapping):
            return
        if namespace:
            if labels is not None and mode == "updates":
                inside(namespace, data)
            return
        if mode != "tasks":
            return
        name = str(data.get("name") or "")
        node_id, _, part = name.partition("__")  # 반복 칸의 칸id__item · 칸id__done 도 칸id 로 본다
        if not node_id or f"__{part}" == JOIN:  # __start__ 같은 그래프 안쪽 노드, 갈래를 기다리는 앞자리
            return
        if "result" not in data:
            publish({"type": "node", "node_id": node_id, "status": "running"})
            return
        if data.get("interrupts"):
            publish({"type": "node", "node_id": node_id, "status": "waiting"})
            return
        if data.get("error") is not None:
            publish({"type": "node", "node_id": node_id, "status": "failed", "output": {"error": error_text(data["error"])}})
            return
        if node_id in loops and f"__{part}" != LOOP_DONE:
            return
        values = (data.get("result") or {}).get("values")
        if isinstance(values, Mapping) and node_id in values:
            value = values[node_id]
            failed = isinstance(value, Mapping) and "error" in value
            publish({"type": "node", "node_id": node_id, "status": "failed" if failed else "done", "output": value})

    return feed
