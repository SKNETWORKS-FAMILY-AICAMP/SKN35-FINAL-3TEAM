"""워크플로 실행 조립과 채팅 연결.

- workflow_runner: 채팅과 같은 LLM·툴 목록·권한 검사·승인·감사를 워크플로 실행기에 붙인다.
- workflow_turn:   채팅에서 워크플로 에이전트를 고르면 메시지를 시작 입력으로 워크플로를 돌리고, 결과를 답으로 저장한다.
- publish:         초안을 새 게시 버전(private_workflow_release)으로 남기고, 그 워크플로로 동작하는 개인 에이전트를 맞춘다.
                   채팅은 게시한 최신 버전만 실행한다 (저장한 초안은 게시 전까지 채팅에 반영되지 않는다).
- RunRecorder:     실행 한 번을 workflow_run 에 남긴다 (실행 기록 화면). 실행한 본인만 본다.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select, update

from contracts.harness import Message, RequiredToolLLMClient, ToolSpec
from contracts.permission import Principal
from harness import create_harness
from harness.progress import OnEvent
from harness.workflow_runner import WorkflowError, WorkflowRunner, input_fields
from services.agents import Agent
from services.container import AppServices
from services.sessions import ChatSession

log = logging.getLogger(__name__)

# 채팅 진행 그래프(agent-flow.jsx)가 아는 단계로 바꾼다. 시작 노드·건너뛴 노드는 채팅에 그리지 않는다
CHAT_KIND = {"rag_search": "search", "tool": "tool", "llm": "answer", "agent": "answer", "condition": "plan",
             "router": "plan", "human_approval": "approval"}
WORKFLOW_PROMPT = "개발자 모드 워크플로로 동작하는 에이전트입니다. 채팅 메시지를 워크플로의 시작 입력으로 넣습니다."
EXTRACT_SYSTEM = ("대화에서 워크플로 입력 항목 값을 찾아 fill_inputs 를 한 번 호출한다. "
                  "대화에 분명히 나온 값만 넣고, 없는 값은 빈 문자열로 둔다. 추측하지 않는다. "
                  "날짜는 YYYY-MM-DD 로 바꾼다 (오늘: {today}).")
GONE = "이 에이전트에 연결된 워크플로가 삭제됐거나 게시된 버전이 없어 실행할 수 없습니다. 개발자 모드에서 게시해 주세요."


async def workflow_runner(svc: AppServices, on_event: OnEvent | None = None) -> WorkflowRunner:
    from services.chat import mail_clearance, mail_recipient_lookup

    tools = await svc.available_tools()
    runner = WorkflowRunner(llm=svc.llm, tools=tools, executor=None, approver=svc.approvals,
                            audit=svc.audit, max_turns=svc.max_turns, on_event=on_event)
    # 도구 실행은 채팅 하네스의 execute_tool 그대로 (권한·승인·감사). 승인 대기 이벤트만 실행기로 넘겨받는다
    runner.executor = create_harness(llm=svc.llm, tools=tools, checker=svc.checker, approver=svc.approvals,
                                     audit=svc.audit, max_turns=svc.max_turns, tool_timeout=svc.tool_timeout,
                                     on_event=runner.tool_progress if on_event else None,
                                     # 실행 하나 = 하네스 하나라서 라벨(읽은 문서 최고 등급)이 실행 전체에 이어진다
                                     doc_grades=getattr(svc.doc_catalog, "grades", None),
                                     clearance=mail_clearance(svc, await mail_recipient_lookup(svc, tools)))
    return runner


def _uuid(value: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


async def load_release(workflow_id: str) -> tuple[int, dict] | None:
    """게시한 최신 버전 (번호, 그래프). 게시한 적 없거나 워크플로가 없으면 None."""
    from db.engine import session_scope
    from db.models import PrivateWorkflowRelease as R

    wid = _uuid(workflow_id)
    if wid is None:
        return None
    async with session_scope() as session:
        row = (await session.execute(select(R.release_no, R.graph).where(R.workflow_id == wid)
                                     .order_by(R.release_no.desc()).limit(1))).first()
    return (row.release_no, row.graph) if row else None


async def create_release(owner_pk: int, workflow_id: uuid.UUID, note: str | None) -> dict | None:
    """지금 저장된 초안을 다음 번호로 게시한다. 본인 워크플로가 아니면 None."""
    from db.engine import session_scope
    from db.models import PrivateWorkflow as W
    from db.models import PrivateWorkflowRelease as R

    async with session_scope() as session:
        # 같은 워크플로를 동시에 게시해도 번호가 겹치지 않게 워크플로 줄을 잠근다
        row = (await session.execute(select(W.name, W.graph).where(W.id == workflow_id, W.owner_user_id == owner_pk)
                                     .with_for_update())).first()
        if row is None:
            return None
        last = await session.scalar(select(func.max(R.release_no)).where(R.workflow_id == workflow_id))
        release = R(workflow_id=workflow_id, release_no=(last or 0) + 1, name=row.name, graph=row.graph,
                    note=note or None, published_by=owner_pk)
        session.add(release)
        await session.flush()
        out = {"release_no": release.release_no, "name": release.name, "graph": release.graph,
               "note": release.note, "published_at": release.published_at}
        await session.commit()
        return out


def graph_tools(graph: dict) -> tuple[str, ...]:
    """그래프가 쓰는 도구 (에이전트 목록·카드에 보여 줄 값. 실제 권한 검사는 실행할 때 도구마다 한다)."""
    names = []
    for node in graph.get("nodes", []):
        data = node.get("data", {})
        if data.get("kind") == "rag_search":
            names.append("search_doc")
        elif data.get("kind") == "tool" and data.get("toolName"):
            names.append(data["toolName"])
    return tuple(dict.fromkeys(names))


def _schema(fields: list[dict]) -> dict:
    props = {}
    for f in fields:
        prop = {"type": "string", "description": f.get("label") or f["name"]}
        if f.get("type") == "select" and f.get("options"):
            prop["enum"] = ["", *f["options"]]
        elif f.get("type") == "date":
            prop["description"] += " (YYYY-MM-DD)"
        elif f.get("type") == "number":
            prop["description"] += " (숫자만)"
        props[f["name"]] = prop
    return {"type": "object", "properties": props, "required": list(props)}


async def extract_inputs(svc: AppServices, graph: dict, session: ChatSession, content: str) -> tuple[dict, int]:
    """채팅 메시지(와 직전 질문 몇 개)에서 입력 항목 값을 뽑는다. (값, LLM 호출 수)."""
    import datetime

    fields = input_fields(graph)
    if not fields:
        return {}, 0
    recent = [m.content for m in session.messages if m.role == "user"][-3:]
    dialog = "\n".join([*(f"[이전] {t}" for t in recent), f"[이번] {content}"])
    spec = ToolSpec(name="fill_inputs", description="워크플로 입력 항목 값을 채운다", parameters=_schema(fields),
                    effect="read")
    messages = [Message("system", EXTRACT_SYSTEM.format(today=datetime.date.today().isoformat())),
                Message("user", dialog)]
    if isinstance(svc.llm, RequiredToolLLMClient):
        reply = (await svc.llm.chat_required_tool(messages, spec)).message
    else:
        reply = (await svc.llm.chat(messages, [spec])).message
    call = next((c for c in reply.tool_calls if c.tool_name == "fill_inputs"), None)
    args = call.arguments if call and isinstance(call.arguments, dict) else {}
    return {f["name"]: str(args.get(f["name"]) or "").strip() for f in fields}, 1


def missing_text(graph: dict, values: dict) -> str | None:
    """빠진 필수 항목을 되묻는 답. 다 있으면 None."""
    missing = [f for f in input_fields(graph) if f.get("required") and not values.get(f["name"])]
    if not missing:
        return None
    lines = []
    for f in missing:
        hint = {"date": " (예: 2026-12-31)", "number": " (숫자)"}.get(f.get("type"), "")
        if f.get("type") == "select":
            hint = " (" + " / ".join(f.get("options") or []) + ")"
        lines.append(f"- {f.get('label') or f['name']}{hint}")
    return "이 워크플로를 실행하려면 다음 값이 필요합니다. 알려 주세요.\n" + "\n".join(lines)


async def publish_agent(svc: AppServices, owner: Principal, workflow_id: str, name: str, graph: dict) -> Agent:
    """워크플로 하나에 에이전트 하나. 이미 있으면 이름·도구만 맞춘다 (공유 상태·대화 기록은 그대로)."""
    tools = tuple([n for n in graph_tools(graph) if await svc.tools.get(n) is not None])
    for agent in await svc.agents.visible_to(owner):
        if agent.workflow_id == workflow_id and agent.owner_user_id == owner.user_id:
            if agent.scope == "personal":  # 공유 중인 에이전트는 승인받은 그대로 둔다 (그래프는 실행할 때 최신을 읽는다)
                agent = await svc.agents.update(agent, name=name, tools=tools)
            return agent
    return await svc.agents.create(owner, name=name, system_prompt=WORKFLOW_PROMPT, tools=tools,
                                   description="개발자 모드 워크플로", workflow_id=workflow_id)


async def workflow_turn(svc: AppServices, principal: Principal, session: ChatSession, content: str, agent: Agent,
                        on_event: OnEvent | None = None):
    """채팅 1건을 워크플로로 처리한다. 답은 종료 노드의 결과. 도구는 이 대화를 연 사람의 권한으로 실행한다."""
    from services.chat import ChatTurn

    async def chat_event(event: dict) -> None:
        kind = CHAT_KIND.get(event.get("kind"))
        if on_event is None or kind is None or event.get("status") == "skipped":
            return
        await on_event({"type": "step", "id": event["id"], "kind": kind, "label": event["label"],
                        "status": event["status"], "detail": event.get("detail")})

    run_id = str(uuid.uuid4())
    async with session.lock:
        release = await load_release(agent.workflow_id)
        if release is None:
            text, stop, calls = GONE, "completed", 0
        else:
            release_no, graph = release
            recorder = RunRecorder(agent.workflow_id, principal, "chat", release_no, run_id)
            runner = await workflow_runner(svc, recorder.wrap(chat_event))
            values, extracted = await extract_inputs(svc, graph, session, content)
            # 빠진 필수 값은 실행하지 않고 되묻는다. 다음 메시지에서 직전 질문까지 함께 다시 뽑는다
            text = missing_text(graph, values)
            stop, calls = "completed", extracted
            if text is None:
                await recorder.start(content, values)
                try:
                    result = await runner.run(graph, content, principal, inputs=values,
                                              workflow_id=agent.workflow_id, run_id=run_id,
                                              session_id=session.session_id)
                except WorkflowError as e:
                    text = f"워크플로를 실행할 수 없습니다: {e}"
                    await recorder.finish("error", detail=str(e))
                except Exception:
                    await recorder.finish("error", detail="실행 중 오류가 발생했습니다.")
                    raise
                else:
                    await recorder.finish(result.status, output=result.output, detail=result.detail,
                                          llm_calls=result.llm_calls)
                    calls += result.llm_calls
                    stop = "denied" if result.status == "denied" else "completed"
                    text = result.output if result.status == "completed" else (
                        result.detail or "워크플로 실행이 실패했습니다.")
        new = [Message("user", content), Message("assistant", text)]
        session.messages.extend(new)
        await svc.sessions.record_turn(session, run_id, stop, calls, new)
    if on_event is not None:
        await on_event({"type": "step", "id": "done", "kind": "done", "label": "완료",
                        "status": "done" if stop == "completed" else "denied", "detail": None})
    return ChatTurn(session.session_id, run_id, stop, text, [], None, [])


class RunRecorder:
    """실행 한 번을 workflow_run 에 남긴다. 기록이 실패해도 실행은 계속한다 (로그만 남긴다).

    저장한 워크플로를 로그인한 사람이 실행할 때만 남긴다 (편집 중 새 워크플로·개발용 헤더 로그인은 남기지 않는다).
    steps 는 노드별 마지막 상태로 합친다 (화면 실행 패널과 같은 모양).
    """

    def __init__(self, workflow_id: str | None, principal: Principal, trigger: str, release_no: int | None = None,
                 run_id: str | None = None) -> None:
        self.workflow_id = _uuid(workflow_id) if workflow_id else None
        self.user_pk = principal.attributes.get("user_pk")
        self.trigger, self.release_no = trigger, release_no
        self.run_id = _uuid(run_id) if run_id else uuid.uuid4()
        self.steps: list[dict] = []
        self.started = False

    @property
    def enabled(self) -> bool:
        return self.workflow_id is not None and self.user_pk is not None and self.run_id is not None

    def wrap(self, on_event: OnEvent | None) -> OnEvent:
        async def record(event: dict) -> None:
            if event.get("type") == "step" and event.get("node_id"):
                self._merge(event)
            if on_event is not None:
                await on_event(event)
        return record

    def _merge(self, event: dict) -> None:
        keep = {k: event[k] for k in ("node_id", "kind", "label", "status", "detail", "branch", "elapsed_ms", "output")
                if event.get(k) is not None}
        for step in self.steps:
            if step["node_id"] == keep["node_id"]:
                step.update(keep)
                return
        self.steps.append(keep)

    async def start(self, text: str, inputs: dict | None) -> None:
        if not self.enabled:
            return
        from db.engine import session_scope
        from db.models import WorkflowRun

        try:
            async with session_scope() as session:
                session.add(WorkflowRun(id=self.run_id, workflow_id=self.workflow_id, release_no=self.release_no,
                                        user_id=self.user_pk, trigger=self.trigger, status="running",
                                        input=text[:4000], inputs=inputs or None))
                await session.commit()
            self.started = True
        except Exception:
            log.warning("워크플로 실행 기록 시작 실패", exc_info=True)

    async def finish(self, status: str, *, output: str = "", detail: str = "", llm_calls: int = 0) -> None:
        if not self.started:
            return
        from db.engine import session_scope
        from db.models import WorkflowRun

        try:
            async with session_scope() as session:
                await session.execute(update(WorkflowRun).where(WorkflowRun.id == self.run_id).values(
                    status=status, output=(output or "")[:20000] or None, detail=detail or None, steps=self.steps,
                    llm_calls=llm_calls, finished_at=datetime.now(timezone.utc)))
                await session.commit()
        except Exception:
            log.warning("워크플로 실행 기록 마감 실패", exc_info=True)
