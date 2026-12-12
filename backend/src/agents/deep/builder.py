"""에이전트 설정 → create_deep_agent 조립.

빌더(폼·템플릿·자연어)로 만든 에이전트는 모두 AgentSpec 하나가 되고, 여기서 같은 방식으로 조립된다.
지키는 것:
- 메인과 모든 서브에이전트에 같은 가드 미들웨어 묶음을 꽂는다
  (deepagents 는 메인 미들웨어를 isolated 서브에이전트에 물려주지 않는다).
- deepagents 가 자동으로 만드는 general-purpose 서브에이전트도 같은 이름으로 덮어써서 가드를 꽂는다.
- 서브에이전트 툴은 항상 명시한다 (비우면 메인 툴을 전부 물려받기 때문).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from deepagents import SubAgent, create_deep_agent
from deepagents.middleware.subagents import GENERAL_PURPOSE_SUBAGENT
from langchain.agents.middleware import AgentMiddleware
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph

from core.run_context import RunContext


@dataclass(frozen=True)
class SubAgentSpec:
    name: str
    description: str  # 메인 모델이 언제 이 서브에이전트에 맡길지 정하는 설명
    system_prompt: str
    tools: tuple[str, ...] = ()
    model_id: str | None = None  # None 이면 메인 에이전트 모델


@dataclass(frozen=True)
class AgentSpec:
    name: str
    system_prompt: str
    model_id: str | None = None  # None 이면 모델 목록의 default
    tools: tuple[str, ...] = ()
    subagents: tuple[SubAgentSpec, ...] = field(default_factory=tuple)


ModelResolver = Callable[[str | None], BaseChatModel]
GuardFactory = Callable[[], Sequence[AgentMiddleware]]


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
    guards: GuardFactory,
    checkpointer: BaseCheckpointSaver | None = None,
) -> CompiledStateGraph:
    """AgentSpec 하나를 실행 가능한 그래프로 만든다. 실행할 때 context=RunContext(...) 를 넘긴다."""
    main_model = resolve_model(spec.model_id)
    main_tools = _pick_tools(spec.tools, tools)

    subagents: list[SubAgent] = [
        SubAgent(
            name=GENERAL_PURPOSE_SUBAGENT["name"],
            description=GENERAL_PURPOSE_SUBAGENT["description"],
            system_prompt=GENERAL_PURPOSE_SUBAGENT["system_prompt"],
            model=main_model,
            tools=main_tools,
            middleware=list(guards()),
        )
    ]
    for sub in spec.subagents:
        if sub.name == GENERAL_PURPOSE_SUBAGENT["name"]:
            raise ValueError(f"서브에이전트 이름 {sub.name} 은 예약된 이름입니다")
        subagents.append(
            SubAgent(
                name=sub.name,
                description=sub.description,
                system_prompt=sub.system_prompt,
                model=resolve_model(sub.model_id) if sub.model_id else main_model,
                tools=_pick_tools(sub.tools, tools),
                middleware=list(guards()),
            )
        )

    return create_deep_agent(
        model=main_model,
        tools=main_tools,
        system_prompt=spec.system_prompt,
        middleware=list(guards()),
        subagents=subagents,
        context_schema=RunContext,
        checkpointer=checkpointer,
        name=spec.name,
    )
