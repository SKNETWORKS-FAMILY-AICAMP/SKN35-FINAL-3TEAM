"""Build and run the Deep Agent from a saved PostgreSQL version."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from langchain.agents.middleware import AgentMiddleware
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from pydantic import TypeAdapter

from agents.deep.builder import AgentSpec, ModelResolver, build_agent
from app.services.runs import Runner
from core.middleware.egress import EgressPolicy
from core.middleware.stack import MiddlewareFactory

AGENT_SPEC = TypeAdapter(AgentSpec)


@dataclass(frozen=True)
class AgentExecution:
    tools: Mapping[str, BaseTool]
    resolve_model: ModelResolver
    middleware: MiddlewareFactory
    checkpointer: BaseCheckpointSaver
    runner: Runner
    # 모델 없이 툴만 부를 때 거는 가드 (워크플로 툴·알림 칸). core/middleware/stack.tool_middleware
    tool_middleware: Callable[[], list[AgentMiddleware]] | None = None
    # 외부 모델 사용 권한 판정·기록. 그래프 밖에서 모델을 부르는 곳(AI 초안)과 빌더 카탈로그가 쓴다
    egress: EgressPolicy | None = None

    def build(self, spec: dict, *, nested: bool = False, response_format: type | None = None):
        return build_agent(
            AGENT_SPEC.validate_python(spec),
            tools=self.tools,
            resolve_model=self.resolve_model,
            middleware=self.middleware,
            checkpointer=None if nested else self.checkpointer,
            response_format=response_format,
            user_memory=not nested,  # 워크플로 칸에는 기억을 붙이지 않는다
        )
