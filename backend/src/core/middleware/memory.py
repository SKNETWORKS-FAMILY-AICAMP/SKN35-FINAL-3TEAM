"""사용자 기억: 에이전트가 대화를 넘어 기억하는 메모 (user_memory 표).

메모는 두 개다. 대화를 시작할 때 둘 다 시스템 프롬프트에 넣는다.
  /memories/me.md     사용자 공통 메모 (모든 에이전트가 읽는다)
  /memories/agent.md  이 에이전트 전용 메모
모든 에이전트의 메인에 항상 붙는다 (서브에이전트·참조 에이전트·워크플로 칸은 빼고).
조립 함수(agents/deep/builder.py)가 /memories/ 경로를 이 저장소로 잇는다.

저장은 애플리케이션만 한다. 에이전트는 읽기만 하고, 파일 도구로 고치려 하면 거절한다.
  직원이 기억해 달라고 하면(memory.request_patterns) 답하기 전에(before_agent) 사내 모델(memory.extract_model)이
  직원의 말에서만 기억할 줄을 뽑고, 서버가 공통·에이전트 메모로 나눠 저장한다. 문서·도구 결과·답변은 뽑는 모델에 주지 않는다.
  '- 항목: 내용' 줄은 같은 항목 줄을 바꾸고, 나머지는 덧붙인다. 결과는 state 의 memory_result 에 남아 화면에 보이고,
  답하는 모델에도 알려 준다 (saved_note·failed_note). 저장한 뒤에 답하므로 모델이 결과를 모른 채 지어내지 않는다.

지키는 것:
- 누구의 메모인지는 실행 컨텍스트(RunContext)의 사용자·에이전트로만 정한다. 모델이 고를 수 없다.
- RunContext.memory 가 write 일 때만 저장한다 (시험 대화는 read, 워크플로는 off).
- 개인정보(middleware.yaml always.pii 탐지기)가 들어가면 저장하지 않는다. 최대 길이를 넘어도 저장하지 않는다.
- 저장한 것·막은 것은 감사 로그(audit_log, event_type memory_write)에 남긴다. 내용은 남기지 않고 길이만.
"""

from __future__ import annotations

import fnmatch
import logging
import re
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Annotated, Any, NotRequired, TypedDict

from deepagents.backends.protocol import (
    BackendProtocol,
    EditResult,
    FileDownloadResponse,
    GlobResult,
    GrepResult,
    LsResult,
    ReadResult,
    WriteResult,
)
from deepagents.backends.utils import create_file_data, slice_read_response
from deepagents.middleware._utils import append_to_system_message
from deepagents.middleware.memory import MemoryMiddleware, MemoryState
from langchain.agents.middleware import ModelRequest, ModelResponse
from langchain_core.language_models import BaseChatModel
from langchain.agents.middleware import pii as lc_pii
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.runtime import Runtime, get_runtime
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.run_context import RunContext
from db.models import AuditLog, User, UserMemory

FILES = {"me.md": "common", "agent.md": "agent"}  # 파일 이름 → 메모 종류
SOURCES = [f"/memories/{name}" for name in FILES]
COMMON, AGENT = FILES
EXTRACT_TOOL = "memory_extract"  # 감사 로그에 남는 저장 이름
ITEM = re.compile(r"^-\s*([^:：]{1,30})[:：]")  # '- 항목: 내용' 의 항목
log = logging.getLogger(__name__)
SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


@dataclass(frozen=True)
class MemoryConfig:
    """middleware.yaml 의 memory 칸."""

    max_chars: int
    system_prompt: str
    blocked_text: str
    too_long_text: str
    readonly_text: str
    failed_text: str  # 뽑는 모델을 부르지 못해 저장하지 못했을 때 직원에게 보일 말
    saved_note: str  # 저장한 뒤 답하는 모델에 알려 줄 말
    failed_note: str  # 저장하지 못했을 때 답하는 모델에 알려 줄 말 ({reason}: 직원에게 보일 이유)
    detectors: tuple[Callable[[str], list], ...]
    path_mentions: tuple[tuple[re.Pattern, str], ...] = ()  # 답에서 메모 경로를 지우는 [찾을 글, 바꿀 글]
    requests: tuple[re.Pattern, ...] = ()  # 직원이 기억해 달라고 하는 말 (이게 있어야 서버가 뽑아 저장한다)
    extract_model: str | None = None  # 기억할 줄을 뽑는 모델 id (models.yaml, 사내 모델만)
    extract_prompt: str = ""  # 기억할 줄만 받는 지시 ({memo}: 지금 메모, {agent_mark}: 아래 표시)
    agent_mark: str = ""  # 이 에이전트 전용 메모로 갈 줄 앞의 표시
    earlier_messages: int = 0  # 뽑는 모델에 같이 줄, 앞서 직원이 한 말의 수 ('이렇게'가 무엇인지 알아듣게)
    none_answer: str = ""  # extract_prompt 에 이 답이면 저장하지 않는다

    def asked(self, text: str) -> bool:
        return any(pattern.search(text) for pattern in self.requests)


def memory_config(raw: Mapping[str, Any], pii: Mapping[str, Any]) -> MemoryConfig:
    detectors = [getattr(lc_pii, f"detect_{name}") for name in pii.get("types") or []]
    detectors += [_regex_detector(pattern) for pattern in (pii.get("patterns") or {}).values()]
    return MemoryConfig(max_chars=raw["max_chars"], system_prompt=raw["system_prompt"], blocked_text=raw["blocked_text"],
                        too_long_text=raw["too_long_text"], readonly_text=raw["readonly_text"],
                        failed_text=raw["failed_text"], saved_note=raw["saved_note"], failed_note=raw["failed_note"],
                        detectors=tuple(detectors),
                        path_mentions=tuple((re.compile(a), b) for a, b in raw.get("path_mentions") or []),
                        requests=tuple(re.compile(x) for x in raw.get("request_patterns") or []),
                        extract_model=raw.get("extract_model"), extract_prompt=(raw.get("extract_prompt") or "").strip(),
                        agent_mark=raw.get("agent_mark") or "", earlier_messages=raw.get("earlier_messages") or 0, none_answer=(raw.get("none_answer") or "").strip())


def split_lines(text: str, agent_mark: str) -> dict[str, list[str]]:
    """뽑는 모델의 답 → {메모 파일: 넣을 줄}. 표시(agent_mark)가 붙은 줄은 에이전트 메모, 나머지 '- ' 줄은 공통 메모."""
    found: dict[str, list[str]] = {}
    for line in map(str.strip, text.splitlines()):
        body = line.removeprefix("-").strip()
        marked = bool(agent_mark) and body.startswith(agent_mark)
        if marked:
            body = body.removeprefix(agent_mark).strip().removeprefix("-").strip()
        if body and (marked or line.startswith("-")):
            found.setdefault(AGENT if marked else COMMON, []).append(f"- {body}")
    return found


def merge_lines(memo: str, lines: Sequence[str]) -> str:
    """뽑은 줄을 메모에 넣는다. '- 항목: 내용' 이면 같은 항목 줄을 바꾸고, 아니면 끝에 덧붙인다. 이미 있는 줄은 넘긴다."""
    current = [line for line in memo.splitlines() if line.strip()]
    for line in lines:
        if line in current:
            continue
        item = ITEM.match(line)
        same = next((i for i, old in enumerate(current) if item and (m := ITEM.match(old)) and m[1].strip() == item[1].strip()), None)
        if same is None:
            current.append(line)
        else:
            current[same] = line
    return "\n".join(current)


def _regex_detector(pattern: str) -> Callable[[str], list]:
    compiled = re.compile(pattern)
    return lambda text: list(compiled.finditer(text))


def _file(path: str) -> str | None:
    """'/memories/me.md'(직접) 나 '/me.md'(경로 연결이 앞을 떼고 넘김) → 'me.md'."""
    name = path.rstrip("/").rsplit("/", 1)[-1]
    return name if name in FILES else None


def _as_uuid(value: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None


class UserMemoryBackend(BackendProtocol):
    """user_memory 표를 파일처럼 읽는 저장소. 저장은 amerge 로만 한다. 그래프 안(비동기)에서만 쓴다."""

    def __init__(self, config: MemoryConfig, sessions: SessionFactory) -> None:
        self.config = config
        self.sessions = sessions

    # ── 누구의 어느 메모인가 ──

    @staticmethod
    def _context() -> RunContext:
        context = get_runtime().context
        if not isinstance(context, RunContext):
            raise RuntimeError("사용자 기억은 RunContext 를 넘긴 실행에서만 쓸 수 있습니다.")
        return context

    async def _owner(self, session: AsyncSession, ctx: RunContext, name: str) -> tuple[int, int | None] | None:
        user_id = await session.scalar(select(User.id).where(User.login_id == ctx.principal.user_id))
        if user_id is None:
            return None
        if FILES[name] == "common":
            return user_id, None
        return (user_id, int(ctx.agent_id)) if ctx.agent_id and ctx.agent_id.isdigit() else None

    @staticmethod
    async def _row(session: AsyncSession, owner: tuple[int, int | None]) -> UserMemory | None:
        user_id, agent_id = owner
        agent = UserMemory.agent_id.is_(None) if agent_id is None else UserMemory.agent_id == agent_id
        return await session.scalar(select(UserMemory).where(UserMemory.user_id == user_id, agent))

    async def _content(self, path: str) -> str | None:
        name = _file(path)
        ctx = self._context()
        if name is None or ctx.memory == "off":
            return None
        async with self.sessions() as session:
            owner = await self._owner(session, ctx, name)
            row = await self._row(session, owner) if owner else None
        return row.content if row and row.content else None

    # ── 읽기 ──

    async def aread(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        content = await self._content(file_path)
        if content is None:
            return ReadResult(error=f"File '{file_path}' not found")
        return slice_read_response(create_file_data(content), offset, limit)

    async def adownload_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        out = []
        for path in paths:
            content = await self._content(path)
            out.append(FileDownloadResponse(path=path, content=content.encode("utf-8"), error=None) if content is not None
                       else FileDownloadResponse(path=path, content=None, error="file_not_found"))
        return out

    async def als(self, path: str) -> LsResult:
        entries = []
        for name in FILES:
            if (content := await self._content(name)) is not None:
                entries.append({"path": f"/{name}", "is_dir": False, "size": len(content.encode("utf-8"))})
        return LsResult(entries=entries)

    async def aglob(self, pattern: str, path: str | None = None) -> GlobResult:
        listed = (await self.als(path or "/")).entries or []
        return GlobResult(matches=[e for e in listed if fnmatch.fnmatch(e["path"].lstrip("/"), pattern.lstrip("/"))])

    async def agrep(self, pattern: str, path: str | None = None, glob: str | None = None, **_: Any) -> GrepResult:
        return GrepResult(matches=[])  # 메모는 짧아 read 로 충분하다

    # ── 쓰기 ──

    async def amerge(self, name: str, lines: Sequence[str]) -> str | None:
        """뽑은 줄을 메모(FILES 의 이름)에 넣는다 (merge_lines). 돌려주는 값: 저장하지 못한 이유, 저장했으면 None."""
        ctx = self._context()
        if ctx.memory != "write":
            return self.config.readonly_text
        async with self.sessions() as session:
            owner = await self._owner(session, ctx, name)
            if owner is None:
                return self.config.readonly_text
            row = await self._row(session, owner)
            old = row.content if row else ""
            if (content := merge_lines(old, lines)) == old:  # 이미 적혀 있다
                return None
            problem = await save_memory(session, self.config, owner, row, content, via="agent", tool=EXTRACT_TOOL,
                                        audit_agent_id=owner[1] or _int(ctx.agent_id),
                                        session_id=_as_uuid(ctx.session_id), run_id=_as_uuid(ctx.run_id))
            await session.commit()
        return problem

    async def awrite(self, file_path: str, content: str) -> WriteResult:
        return self.write(file_path, content)

    async def aedit(self, file_path: str, old_string: str, new_string: str, replace_all: bool = False) -> EditResult:  # noqa: FBT001, FBT002
        return self.edit(file_path, old_string, new_string, replace_all)

    # 에이전트의 파일 도구로는 고칠 수 없다. 동기 읽기는 쓰지 않는다 (그래프는 비동기로 돈다)
    def read(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        return ReadResult(error="사용자 기억은 비동기 실행에서만 읽을 수 있습니다.")

    def write(self, file_path: str, content: str) -> WriteResult:
        return WriteResult(error=self.config.readonly_text)

    def edit(self, file_path: str, old_string: str, new_string: str, replace_all: bool = False) -> EditResult:  # noqa: FBT001, FBT002
        return EditResult(error=self.config.readonly_text)

    def ls(self, path: str) -> LsResult:
        return LsResult(entries=[])

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        return [FileDownloadResponse(path=p, content=None, error="file_not_found") for p in paths]


def _int(value: str | None) -> int | None:
    return int(value) if value and value.isdigit() else None


def memory_problem(config: MemoryConfig, content: str) -> str | None:
    """저장하면 안 되는 이유 (개인정보·너무 김). 괜찮으면 None."""
    if any(detect(content) for detect in config.detectors):
        return config.blocked_text
    if len(content) > config.max_chars:
        return config.too_long_text.format(max_chars=config.max_chars)
    return None


async def save_memory(session: AsyncSession, config: MemoryConfig, owner: tuple[int, int | None], row: UserMemory | None,
                      content: str, *, via: str, tool: str | None = None, audit_agent_id: int | None = None,
                      session_id: uuid.UUID | None = None, run_id: uuid.UUID | None = None) -> str | None:
    """검사를 지나면 메모를 저장한다. 저장했든 막았든 감사 로그를 남긴다 (내용 없이 길이만). 커밋은 부른 쪽이."""
    problem = memory_problem(config, content)
    if problem is None:
        if row is None:
            row = UserMemory(user_id=owner[0], agent_id=owner[1])
            session.add(row)
        row.content, row.updated_via, row.updated_at = content, via, datetime.now(timezone.utc)
        await session.flush()
    session.add(AuditLog(
        event_type="memory_write", user_id=owner[0], agent_id=audit_agent_id if audit_agent_id is not None else owner[1],
        session_id=session_id, run_id=run_id, tool_name=tool, context={"via": via},
        arguments={"scope": "agent" if owner[1] else "common", "chars": len(content)},
        executed=problem is None, tool_ok=problem is None, reason=problem,
        target_type="user_memory", target_id=row.id if row is not None and row.id else None,
    ))
    return problem


class MemoryResult(TypedDict):
    """이번 차례의 저장 결과. saved 가 False 면 reason 을 직원에게 보인다."""

    saved: bool
    reason: str | None


class UserMemoryState(MemoryState):
    memory_result: NotRequired[Annotated[MemoryResult | None, "기억해 달라는 말이 없었거나 기억할 것이 없었으면 None"]]


class UserMemoryMiddleware(MemoryMiddleware):
    """두 메모를 시스템 프롬프트에 넣는다. 조립 함수가 memory_backend 로 /memories/ 경로를 잇는다.
    직원이 기억해 달라고 한 차례면 답하기 전에(before_agent) 기억할 줄을 뽑아 저장하고, 결과를 모델에 알려 준다.
    extractor 는 사내 모델(memory.extract_model)을 만드는 함수다. None 이면 저장하지 않는다."""

    state_schema = UserMemoryState

    def __init__(self, backend: UserMemoryBackend, extractor: Callable[[], BaseChatModel] | None = None) -> None:
        super().__init__(backend=backend, sources=list(SOURCES), system_prompt=backend.config.system_prompt)
        self.memory_backend = backend
        self.extractor = extractor

    async def abefore_agent(self, state: UserMemoryState, runtime: Runtime, config: RunnableConfig) -> dict[str, Any]:
        result = await self._store(state, runtime.context)
        if result and result["saved"]:  # 같은 대화에서 전에 읽어 둔 메모가 있어도, 방금 저장한 줄까지 다시 읽는다
            state = {key: value for key, value in state.items() if key != "memory_contents"}
        loaded = await super().abefore_agent(state, runtime, config)
        return {**(loaded or {}), "memory_result": result}  # 앞 차례의 결과가 남지 않게 늘 새로 적는다

    def modify_request(self, request: ModelRequest) -> ModelRequest:
        request = super().modify_request(request)
        if (result := request.state.get("memory_result")) is None:
            return request
        config = self.memory_backend.config
        note = config.saved_note if result["saved"] else config.failed_note.format(reason=result["reason"])
        return request.override(system_message=append_to_system_message(request.system_message, note))

    def _hide_paths(self, response: ModelResponse) -> ModelResponse:
        """직원에게 갈 답(도구 호출 없는 글)에서 메모 파일 경로를 지운다."""
        mentions = self.memory_backend.config.path_mentions
        for message in response.result:
            if isinstance(message, AIMessage) and not message.tool_calls and isinstance(message.content, str):
                text = message.content
                for pattern, replacement in mentions:
                    text = pattern.sub(replacement, text)
                message.content = text
        return response

    def wrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> ModelResponse:
        return self._hide_paths(super().wrap_model_call(request, handler))

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelResponse:
        return self._hide_paths(await super().awrap_model_call(request, handler))

    def _said(self, state: Mapping[str, Any], context: Any) -> str | None:
        """기억할 줄을 뽑아야 하는 차례면 뽑는 모델에 줄 글(직원의 말만), 아니면 None."""
        config = self.memory_backend.config
        if self.extractor is None or not config.extract_prompt or not isinstance(context, RunContext) or context.memory != "write":
            return None
        # 긴 대화를 줄인 요약도 HumanMessage 로 들어온다 (lc_source). 직원의 말이 아니므로 뺀다
        said = [m.text for m in state.get("messages") or [] if isinstance(m, HumanMessage) and not m.additional_kwargs.get("lc_source")]
        if not said:
            return None
        now = context.question or said[-1]  # question: 첨부 안내를 뺀 이번 말
        if not config.asked(now):
            return None
        earlier = said[:-1][-config.earlier_messages:] if config.earlier_messages else []
        return "\n".join([*(f"[앞서 한 말] {text}" for text in earlier), f"[이번 말] {now}"])

    async def _store(self, state: Mapping[str, Any], context: Any) -> MemoryResult | None:
        if (said := self._said(state, context)) is None:
            return None
        config, backend = self.memory_backend.config, self.memory_backend
        try:
            memos = {path: found.content.decode("utf-8") for path, found in zip(SOURCES, await backend.adownload_files(SOURCES), strict=True)
                     if found.content}
            memo = "\n".join([memos.get(SOURCES[0], ""), *(
                f"- {config.agent_mark} {line.removeprefix('-').strip()}" for line in memos.get(SOURCES[1], "").splitlines() if line.strip())])
            prompt = config.extract_prompt.format(memo=memo.strip() or "(없음)", agent_mark=config.agent_mark)
            reply = await self.extractor().ainvoke([SystemMessage(prompt), HumanMessage(said)])
        except Exception:  # 저장하지 못해도 답은 한다. 저장만 실패로 알린다
            log.exception("기억할 줄을 뽑지 못했습니다")
            return {"saved": False, "reason": config.failed_text}
        if reply.text.strip().strip("'\" .-") == config.none_answer:
            return None
        found = split_lines(reply.text, config.agent_mark)
        problems = [problem for name, lines in found.items() if (problem := await backend.amerge(name, lines))]
        if problems:
            log.info("기억을 저장하지 않았습니다: %s", problems[0])
            return {"saved": False, "reason": problems[0]}
        return {"saved": True, "reason": None} if found else None
