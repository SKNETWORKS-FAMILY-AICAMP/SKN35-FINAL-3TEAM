"""사용자 기억: 에이전트가 대화를 넘어 기억하는 메모 (user_memory 표).

에이전트에게는 파일 두 개로 보인다.
  /memories/me.md     사용자 공통 메모 (모든 에이전트가 읽는다)
  /memories/agent.md  이 에이전트 전용 메모
모든 에이전트의 메인에 항상 붙는다 (서브에이전트·참조 에이전트·워크플로 칸은 빼고).
조립 함수(agents/deep/builder.py)가 /memories/ 경로를 이 저장소로 잇는다.

지키는 것:
- 누구의 메모인지는 실행 컨텍스트(RunContext)의 사용자·에이전트로만 정한다. 모델이 고를 수 없다.
- RunContext.memory 가 write 일 때만 고친다 (시험 대화는 read, 워크플로는 off).
- 개인정보(middleware.yaml always.pii 탐지기)가 들어가면 저장하지 않는다. 최대 길이를 넘어도 저장하지 않는다.
- 고친 것·막은 것은 감사 로그(audit_log, event_type memory_write)에 남긴다. 내용은 남기지 않고 길이만.
- 이번 차례에 저장하지 않고 '기억했다'고 답하면 도구 없이 기억할 줄만 받아, 서버가 me.md 에 덧붙이는 write_file 호출을 만든다
  (middleware.yaml memory.claim_patterns·extract_prompt). 저장은 모델이 부른 것과 같은 길로 간다.
"""

from __future__ import annotations

import fnmatch
import re
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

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
from deepagents.backends.utils import create_file_data, perform_string_replacement, slice_read_response
from deepagents.middleware.memory import MemoryMiddleware
from langchain.agents.middleware import ModelRequest, ModelResponse
from langchain.agents.middleware import pii as lc_pii
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.runtime import get_runtime
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.run_context import RunContext
from db.models import AuditLog, User, UserMemory

FILES = {"me.md": "common", "agent.md": "agent"}  # 파일 이름 → 메모 종류
SOURCES = [f"/memories/{name}" for name in FILES]
WRITE_TOOLS = ("write_file", "edit_file")  # deepagents 파일 도구 중 /memories/ 를 고치는 것
SERVER_CALL = "memory-"  # 서버가 만든 저장 호출의 id 앞머리. 한 차례에 한 번만 만든다
SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


@dataclass(frozen=True)
class MemoryConfig:
    """middleware.yaml 의 memory 칸."""

    max_chars: int
    system_prompt: str
    blocked_text: str
    too_long_text: str
    readonly_text: str
    overwrite_text: str
    detectors: tuple[Callable[[str], list], ...]
    path_mentions: tuple[tuple[re.Pattern, str], ...] = ()  # 답에서 메모 경로를 지우는 [찾을 글, 바꿀 글]
    requests: tuple[re.Pattern, ...] = ()  # 직원이 기억해 달라고 하는 말 (이게 있어야 서버가 대신 저장한다)
    claims: tuple[re.Pattern, ...] = ()  # '기억했다'는 말
    claim_negation: re.Pattern | None = None  # 바로 뒤에 오면 기억했다는 말이 아님 ('기억해 두지 않을게요')
    extract_prompt: str = ""  # 저장 없이 기억했다고 답했을 때 기억할 줄만 받는 지시 ({memo}: 지금 공통 메모)
    none_answer: str = ""  # extract_prompt 에 이 답이면 저장하지 않는다

    def claims_saved(self, text: str) -> bool:
        return any(self.claim_negation is None or not self.claim_negation.search(text[found.end():])
                   for pattern in self.claims for found in pattern.finditer(text))


def memory_config(raw: Mapping[str, Any], pii: Mapping[str, Any]) -> MemoryConfig:
    detectors = [getattr(lc_pii, f"detect_{name}") for name in pii.get("types") or []]
    detectors += [_regex_detector(pattern) for pattern in (pii.get("patterns") or {}).values()]
    negation = raw.get("claim_negation")
    return MemoryConfig(max_chars=raw["max_chars"], system_prompt=raw["system_prompt"], blocked_text=raw["blocked_text"],
                        too_long_text=raw["too_long_text"], readonly_text=raw["readonly_text"],
                        overwrite_text=raw["overwrite_text"], detectors=tuple(detectors),
                        path_mentions=tuple((re.compile(a), b) for a, b in raw.get("path_mentions") or []),
                        requests=tuple(re.compile(x) for x in raw.get("request_patterns") or []),
                        claims=tuple(re.compile(x) for x in raw.get("claim_patterns") or []),
                        claim_negation=re.compile(negation) if negation else None,
                        extract_prompt=(raw.get("extract_prompt") or "").strip(), none_answer=(raw.get("none_answer") or "").strip())


def memory_written(messages: Sequence[AnyMessage]) -> bool:
    """이번 차례(마지막 사람 메시지 뒤)에 에이전트가 /memories/ 파일을 고치는 데 성공했는지."""
    turn = []
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            break
        turn.append(message)
    paths = {call["id"]: str(call["args"].get("file_path", "")) for m in turn if isinstance(m, AIMessage)
             for call in m.tool_calls if call["name"] in WRITE_TOOLS}
    return any(isinstance(m, ToolMessage) and m.status != "error" and paths.get(m.tool_call_id, "").startswith("/memories/")
               for m in turn)


def _server_called(messages: Sequence[AnyMessage]) -> bool:
    """이번 차례에 서버가 이미 저장 호출을 만들었는지 (저장이 막혀도 다시 만들지 않는다)."""
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            return False
        if isinstance(message, AIMessage) and any(str(c.get("id", "")).startswith(SERVER_CALL) for c in message.tool_calls):
            return True
    return False


def _regex_detector(pattern: str) -> Callable[[str], list]:
    compiled = re.compile(pattern)
    return lambda text: list(compiled.finditer(text))


def _file(path: str) -> str | None:
    """'/memories/me.md'(직접) 나 '/me.md'(경로 연결이 앞을 떼고 넘김) → 'me.md'."""
    name = path.rstrip("/").rsplit("/", 1)[-1]
    return name if name in FILES else None


class EditRefused(ValueError):
    """고칠 글을 찾지 못하는 등 모델에 그대로 돌려줄 오류."""


def _as_uuid(value: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None


class UserMemoryBackend(BackendProtocol):
    """user_memory 표를 파일처럼 읽고 쓰는 저장소. 그래프 안(비동기)에서만 쓴다."""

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

    async def _save(self, path: str, change: Callable[[str], tuple[str, int]], tool: str) -> tuple[str | None, int]:
        """change(지금 내용) → (새 내용, 바꾼 수). 고칠 수 없으면 EditRefused. 돌려주는 값: (모델에 줄 오류, 바꾼 수)."""
        name = _file(path)
        ctx = self._context()
        if name is None:
            return f"'{path}' 에는 쓸 수 없습니다. /memories/me.md 나 /memories/agent.md 만 씁니다.", 0
        if ctx.memory != "write":
            return self.config.readonly_text, 0
        async with self.sessions() as session:
            owner = await self._owner(session, ctx, name)
            if owner is None:
                return self.config.readonly_text, 0
            row = await self._row(session, owner)
            try:
                content, count = change(row.content if row else "")
            except EditRefused as refused:
                return str(refused), 0
            problem = await save_memory(session, self.config, owner, row, content, via="agent", tool=tool,
                                        audit_agent_id=owner[1] or _int(ctx.agent_id),
                                        session_id=_as_uuid(ctx.session_id), run_id=_as_uuid(ctx.run_id))
            await session.commit()
        return problem, count

    async def awrite(self, file_path: str, content: str) -> WriteResult:
        def change(old: str) -> tuple[str, int]:
            if old.strip() and not content.startswith(old.rstrip()):  # 새 메모이거나 덧붙이기만
                raise EditRefused(self.config.overwrite_text)
            return content, 1

        error, _ = await self._save(file_path, change, "write_file")
        return WriteResult(error=error) if error else WriteResult(path=file_path)

    async def aedit(self, file_path: str, old_string: str, new_string: str, replace_all: bool = False) -> EditResult:  # noqa: FBT001, FBT002
        def change(old: str) -> tuple[str, int]:
            result = perform_string_replacement(old, old_string, new_string, replace_all)
            if isinstance(result, str):  # 찾는 글이 없거나 여러 곳
                raise EditRefused(result)
            return result

        error, count = await self._save(file_path, change, "edit_file")
        return EditResult(error=error) if error else EditResult(path=file_path, occurrences=count)

    # 동기 호출은 쓰지 않는다 (그래프는 비동기로 돈다)
    def read(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        return ReadResult(error="사용자 기억은 비동기 실행에서만 읽을 수 있습니다.")

    def write(self, file_path: str, content: str) -> WriteResult:
        return WriteResult(error="사용자 기억은 비동기 실행에서만 고칠 수 있습니다.")

    def edit(self, file_path: str, old_string: str, new_string: str, replace_all: bool = False) -> EditResult:  # noqa: FBT001, FBT002
        return EditResult(error="사용자 기억은 비동기 실행에서만 고칠 수 있습니다.")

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


class UserMemoryMiddleware(MemoryMiddleware):
    """두 메모를 시스템 프롬프트에 넣는다. 조립 함수가 memory_backend 로 /memories/ 경로를 잇는다.
    저장하지 않고 '기억했다'고 끝낸 답은, 도구 없이 기억할 줄만 받아 me.md 에 덧붙이는 write_file 호출로 바꾼다
    (기억을 고칠 수 있는 실행에서만). 그 호출은 그래프가 보통 툴처럼 실행하고, 모델이 그 결과를 보고 다시 답한다."""

    def __init__(self, backend: UserMemoryBackend) -> None:
        super().__init__(backend=backend, sources=list(SOURCES), system_prompt=backend.config.system_prompt)
        self.memory_backend = backend

    def _unsaved_claim(self, request: ModelRequest, response: ModelResponse) -> bool:
        config = self.memory_backend.config
        context = request.runtime.context if request.runtime else None
        if not config.extract_prompt or not isinstance(context, RunContext) or context.memory != "write":
            return False
        said = next((m for m in reversed(request.messages) if isinstance(m, HumanMessage)), None)
        if said is None or not any(pattern.search(said.text) for pattern in config.requests):
            return False
        reply = next((m for m in reversed(response.result) if isinstance(m, AIMessage)), None)
        if reply is None or reply.tool_calls or not config.claims_saved(reply.text):
            return False
        return not memory_written(request.messages) and not _server_called(request.messages)

    def _extract(self, request: ModelRequest) -> ModelRequest | None:
        """기억할 줄만 받는 요청: 도구 없이, 이번 사람 말 하나만."""
        said = next((m for m in reversed(request.messages) if isinstance(m, HumanMessage)), None)
        if said is None:
            return None
        memo = (request.state.get("memory_contents") or {}).get(SOURCES[0]) or ""
        prompt = self.memory_backend.config.extract_prompt.format(memo=memo or "(없음)")
        return request.override(system_message=SystemMessage(prompt), messages=[HumanMessage(said.text)], tools=[])

    def _save_call(self, request: ModelRequest, extracted: ModelResponse) -> ModelResponse | None:
        """받은 줄을 me.md 에 덧붙이는 write_file 호출. 기억할 것이 없으면 None."""
        reply = next((m for m in reversed(extracted.result) if isinstance(m, AIMessage)), None)
        lines = [line.strip() for line in (reply.text if reply else "").splitlines() if line.strip()]
        config = self.memory_backend.config
        if not lines or (config.none_answer and lines[0].strip("'\" .") == config.none_answer):
            return None
        memo = ((request.state.get("memory_contents") or {}).get(SOURCES[0]) or "").rstrip()
        content = "\n".join([memo, *lines] if memo else lines)
        call = {"name": "write_file", "args": {"file_path": SOURCES[0], "content": content},
                "id": f"{SERVER_CALL}{uuid.uuid4().hex[:12]}", "type": "tool_call"}
        return ModelResponse(result=[AIMessage(content="", tool_calls=[call])])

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
        response = super().wrap_model_call(request, handler)
        if not self._unsaved_claim(request, response) or (extract := self._extract(request)) is None:
            return self._hide_paths(response)
        return self._save_call(request, handler(extract)) or self._hide_paths(response)

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelResponse:
        response = await super().awrap_model_call(request, handler)
        if not self._unsaved_claim(request, response) or (extract := self._extract(request)) is None:
            return self._hide_paths(response)
        return self._save_call(request, await handler(extract)) or self._hide_paths(response)
