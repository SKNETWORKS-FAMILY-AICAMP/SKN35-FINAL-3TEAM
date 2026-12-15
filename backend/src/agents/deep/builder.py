"""에이전트 설정 → create_deep_agent 조립.

빌더(자연어·설정 화면)로 만든 딥에이전트는 모두 AgentSpec 하나가 되고, 여기서 같은 방식으로 조립된다.
워크플로에서는 딥에이전트 칸 하나가 이 함수로 만들어진다.
지키는 것:
- 메인과 모든 서브에이전트에 미들웨어 묶음(서버 가드 + 사용자가 고른 것)을 꽂는다
  (deepagents 는 메인 미들웨어를 isolated 서브에이전트에 물려주지 않는다).
- deepagents 가 자동으로 만드는 general-purpose 서브에이전트도 같은 이름으로 덮어써서 가드를 꽂는다.
- 서브에이전트 툴은 항상 명시한다 (비우면 메인 툴을 전부 물려받기 때문).
- 사용자 기억을 고르면 메인 에이전트에만 붙이고, /memories/ 경로를 그 저장소로 잇는다 (나머지 파일은 대화 안에만).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from deepagents import SubAgent, create_deep_agent
from deepagents.backends import CompositeBackend, StateBackend
from deepagents.middleware.subagents import GENERAL_PURPOSE_SUBAGENT
from langchain.agents.structured_output import ToolStrategy
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph

from core.middleware.memory import UserMemoryMiddleware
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
    subagents: tuple[SubAgentSpec, ...] = ()
    middleware: tuple[MiddlewareChoice, ...] = ()


ModelResolver = Callable[[str | None], BaseChatModel]


def _pick_tools(names: Sequence[str], registry: Mapping[str, BaseTool]) -> list[BaseTool]:
    missing = [n for n in names if n not in registry]
    if missing:
        raise KeyError(f"등록되지 않은 툴입니다: {', '.join(missing)}")
    return [registry[n] for n in names]


def build_agent(
    spec: AgentSpec,
    *,
    tools: Mapping[str, BaseTool],
    resolve_model: ModelResolver,
    middleware: MiddlewareFactory,
    checkpointer: BaseCheckpointSaver | None = None,
    response_format: type | None = None,
) -> CompiledStateGraph:
    """AgentSpec 하나를 실행 가능한 그래프로 만든다. 실행할 때 context=RunContext(...) 를 넘긴다.
    response_format: 워크플로 칸이 받을 구조화 출력 (pydantic 모델). 결과는 state["structured_response"]."""
    main_model = resolve_model(spec.model_id)
    main_tools = _pick_tools(spec.tools, tools)
    main_middleware = middleware(spec.model_id, spec.middleware)
    memory = next((m for m in main_middleware if isinstance(m, UserMemoryMiddleware)), None)

    subagents: list[SubAgent] = [
        SubAgent(
            name=GENERAL_PURPOSE_SUBAGENT["name"],
            description=GENERAL_PURPOSE_SUBAGENT["description"],
            system_prompt=GENERAL_PURPOSE_SUBAGENT["system_prompt"],
            model=main_model,
            tools=main_tools,
            middleware=[m for m in middleware(spec.model_id, spec.middleware) if not isinstance(m, UserMemoryMiddleware)],
        )
    ]
    for sub in spec.subagents:
        if sub.name == GENERAL_PURPOSE_SUBAGENT["name"]:
            raise ValueError(f"서브에이전트 이름 {sub.name} 은 예약된 이름입니다")
        sub_model_id = sub.model_id or spec.model_id
        subagents.append(
            SubAgent(
                name=sub.name,
                description=sub.description,
                system_prompt=sub.system_prompt,
                model=resolve_model(sub.model_id) if sub.model_id else main_model,
                tools=_pick_tools(sub.tools, tools),
                middleware=middleware(sub_model_id, sub.middleware),
            )
        )

    return create_deep_agent(
        model=main_model,
        tools=main_tools,
        system_prompt=spec.system_prompt,
        middleware=main_middleware,
        subagents=subagents,
        backend=CompositeBackend(default=StateBackend(), routes={"/memories/": memory.memory_backend}) if memory else None,
        context_schema=RunContext,
        response_format=ToolStrategy(response_format) if response_format else None,
        checkpointer=checkpointer,
        name=spec.name,
    )
