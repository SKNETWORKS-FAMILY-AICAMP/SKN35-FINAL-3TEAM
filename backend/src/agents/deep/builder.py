"""에이전트 설정 → create_deep_agent 조립.

빌더(자연어·설정 화면)로 만든 딥에이전트는 모두 AgentSpec 하나가 되고, 여기서 같은 방식으로 조립된다.
워크플로에서는 딥에이전트 칸 하나가 이 함수로 만들어진다.
지키는 것:
- 메인과 모든 서브에이전트에 미들웨어 묶음(서버 가드 + 사용자가 고른 것)을 꽂는다
  (deepagents 는 메인 미들웨어를 isolated 서브에이전트에 물려주지 않는다).
- deepagents 가 자동으로 만드는 general-purpose 서브에이전트도 같은 이름으로 덮어써서 가드를 꽂고, 지시문을 우리 것(한국어)으로 바꾼다.
- 서브에이전트 툴은 항상 넘긴다. 툴 없이 글만 쓰는 서브에이전트는 빈 목록을 넘긴다 (넘기지 않으면 메인 툴을 전부 물려받는다).
- 사용자 기억을 고르면 메인 에이전트에만 붙이고, /memories/ 경로를 그 저장소로 잇는다 (나머지 파일은 대화 안에만).
- 게시된 에이전트를 서브에이전트로 쓸 때(AgentRefSpec)는 그 버전 spec 으로 에이전트를 통째로 조립해
  CompiledSubAgent 로 붙인다 (자기 서브에이전트·가드까지). 참조는 한 단계만: 참조한 에이전트가 또 참조를 가지면 거절.
  버전 spec 은 실행 전에 채워 둔다 (app/services/agent_drafts.resolve_agent_refs — DB·권한 확인).
- 가드마다 실행 주체(actor: 메인·서브에이전트·참조 에이전트)를 넘겨 감사 기록·승인 카드에 남긴다.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from deepagents import SubAgent, create_deep_agent
from deepagents.backends import CompositeBackend, StateBackend
from deepagents.middleware.subagents import GENERAL_PURPOSE_SUBAGENT, CompiledSubAgent
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph

from core.config import load_yaml
from core.middleware.memory import UserMemoryMiddleware
from core.middleware.output_fields import OutputFieldsMiddleware
from core.middleware.stack import MiddlewareChoice, MiddlewareFactory
from core.run_context import RunContext


@dataclass(frozen=True)
class SubAgentSpec:
    name: str
    description: str  # 메인 모델이 언제 이 서브에이전트에 맡길지 정하는 설명
    system_prompt: str
    tools: tuple[str, ...] = ()
    model_id: str | None = None  # None 이면 메인 에이전트 모델
    middleware: tuple[MiddlewareChoice, ...] = ()


@dataclass(frozen=True)
class AgentSpec:
    name: str
    system_prompt: str
    model_id: str | None = None  # None 이면 모델 목록의 default
    tools: tuple[str, ...] = ()
    subagents: tuple[SubAgentSpec | AgentRefSpec, ...] = ()
    middleware: tuple[MiddlewareChoice, ...] = ()


@dataclass(frozen=True)
class AgentRefSpec:
    """게시된 에이전트를 서브에이전트로 쓰기. 버전은 고정한다 (워크플로 칸과 같은 약속)."""

    agent_id: int
    version_no: int
    name: str  # 메인 모델이 task 툴로 부를 이름
    description: str  # 메인 모델이 언제 맡길지 정하는 설명
    spec: AgentSpec | None = None  # 그 버전의 spec. 실행 전에 채운다 (저장할 때는 비운다)


def model_ids(spec: AgentSpec) -> list[str | None]:
    """이 에이전트가 쓰는 모델 id 모두 (서브에이전트·참조 에이전트 포함). None 은 모델 목록의 default."""
    found = [spec.model_id]
    for sub in spec.subagents:
        if isinstance(sub, AgentRefSpec):
            found += model_ids(sub.spec) if sub.spec is not None else []
        else:
            found.append(sub.model_id or spec.model_id)
    return found


class MissingTools(LookupError):
    """에이전트에 넣은 도구가 지금 서버에 없다 (도구 서버가 꺼졌거나 도구를 없앰). 문장은 화면에 그대로 보인다."""


def require_tools(spec: AgentSpec, registry: Mapping[str, BaseTool]) -> None:
    """이 에이전트와 서브에이전트·참조 에이전트가 쓰는 도구가 모두 있는지. 없으면 빼고 돌리지 않고 MissingTools."""
    def names(item: AgentSpec | SubAgentSpec) -> list[str]:
        subs = [sub.spec if isinstance(sub, AgentRefSpec) else sub for sub in getattr(item, "subagents", ())]
        return [*item.tools, *(name for sub in subs if sub is not None for name in names(sub))]

    if missing := [name for name in dict.fromkeys(names(spec)) if name not in registry]:
        raise MissingTools(f"지금 쓸 수 없는 도구가 있습니다: {', '.join(missing)}")


ModelResolver = Callable[[str | None], BaseChatModel]


def build_agent(
    spec: AgentSpec,
    *,
    tools: Mapping[str, BaseTool],
    resolve_model: ModelResolver,
    middleware: MiddlewareFactory,
    checkpointer: BaseCheckpointSaver | None = None,
    response_format: type | None = None,
    actor: Mapping[str, Any] | None = None,
    user_memory: bool = True,
) -> CompiledStateGraph:
    """AgentSpec 하나를 실행 가능한 그래프로 만든다. 실행할 때 context=RunContext(...) 를 넘긴다.
    response_format: 워크플로 칸이 받을 구조화 출력 (pydantic 모델). 답을 마친 뒤 채운다 (core/middleware/output_fields.py).
        결과는 state["structured_response"].
    actor: 이 에이전트의 실행 주체 (감사 기록용). 비우면 메인 에이전트.
    user_memory: 메인 에이전트에 사용자 기억을 붙일지. 서브에이전트에는 붙이지 않는다 (참조 에이전트·워크플로 칸은 False)."""
    require_tools(spec, tools)
    actor = dict(actor or {"kind": "main", "name": spec.name})
    main_model = resolve_model(spec.model_id)
    main_tools = [tools[name] for name in spec.tools]
    main_middleware = middleware(spec.model_id, spec.middleware, actor=actor, memory=user_memory)
    memory = next((m for m in main_middleware if isinstance(m, UserMemoryMiddleware)), None)

    general = load_yaml("subagents.yaml")["general"]
    subagents: list[SubAgent] = [
        SubAgent(
            name=GENERAL_PURPOSE_SUBAGENT["name"],
            description=general["description"],
            system_prompt=general["system_prompt"],
            model=main_model,
            tools=main_tools,
            middleware=middleware(spec.model_id, spec.middleware, actor=_sub_actor(GENERAL_PURPOSE_SUBAGENT["name"], actor)),
        )
    ]
    names = [sub.name for sub in spec.subagents]
    if len(names) != len(set(names)):
        raise ValueError("서브에이전트 이름이 겹칩니다")
    for sub in spec.subagents:
        if sub.name == GENERAL_PURPOSE_SUBAGENT["name"]:
            raise ValueError(f"서브에이전트 이름 {sub.name} 은 예약된 이름입니다")
        if isinstance(sub, AgentRefSpec):
            subagents.append(_compiled(sub, tools, resolve_model, middleware))
            continue
        sub_model_id = sub.model_id or spec.model_id
        subagents.append(
            SubAgent(
                name=sub.name,
                description=sub.description,
                system_prompt=sub.system_prompt,
                model=resolve_model(sub.model_id) if sub.model_id else main_model,
                tools=[tools[name] for name in sub.tools],
                middleware=middleware(sub_model_id, sub.middleware, actor=_sub_actor(sub.name, actor)),
            )
        )

    return create_deep_agent(
        model=main_model,
        tools=main_tools,
        system_prompt=spec.system_prompt,
        middleware=[*([OutputFieldsMiddleware(response_format)] if response_format else []), *main_middleware],
        subagents=subagents,
        backend=CompositeBackend(default=StateBackend(), routes={"/memories/": memory.memory_backend}) if memory else None,
        context_schema=RunContext,
        checkpointer=checkpointer,
        name=spec.name,
    )


def _sub_actor(name: str, owner: Mapping[str, Any]) -> dict[str, Any]:
    """서브에이전트의 실행 주체. 참조 에이전트 안의 서브에이전트면 어느 참조 안인지(in)도 남긴다."""
    found: dict[str, Any] = {"kind": "subagent", "name": name}
    if owner.get("kind") != "main":
        found["in"] = dict(owner)
    return found


def _compiled(ref: AgentRefSpec, tools: Mapping[str, BaseTool], resolve_model: ModelResolver,
              middleware: MiddlewareFactory) -> CompiledSubAgent:
    if ref.spec is None:
        raise ValueError(f"서브에이전트 {ref.name}: 게시 에이전트의 버전을 불러오지 않았습니다")
    if any(isinstance(sub, AgentRefSpec) for sub in ref.spec.subagents):
        raise ValueError(f"서브에이전트 {ref.name}: 게시 에이전트를 쓰는 에이전트는 서브에이전트로 쓸 수 없습니다 (한 단계만)")
    # 체크포인터는 주지 않는다: 부모 것 하나로 승인(interrupt) 뒤 이어 간다
    graph = build_agent(ref.spec, tools=tools, resolve_model=resolve_model, middleware=middleware,
                        actor={"kind": "agent_ref", "name": ref.name, "agent_id": ref.agent_id,
                               "version_no": ref.version_no}, user_memory=False)
    return CompiledSubAgent(name=ref.name, description=ref.description, runnable=graph)
