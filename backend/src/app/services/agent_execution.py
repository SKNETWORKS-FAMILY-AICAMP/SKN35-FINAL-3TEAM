"""Build and run the Deep Agent from a saved PostgreSQL version."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from pydantic import TypeAdapter

from agents.deep.builder import AgentSpec, ModelResolver, build_agent
from app.services.runs import Runner
from core.middleware.egress import EgressPolicy
from core.middleware.stack import MiddlewareFactory
from core.tools.attachment import ATTACHMENT_SPEC
from core.tools.table_query import TABLE_QUERY_SPEC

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


def with_attachment_reader(spec: dict, tools: Mapping[str, Any]) -> dict:
    """채팅과 파일을 받는 워크플로 칸에서는 어느 에이전트에나 파일(첨부·내 문서)을 붙일 수 있다 → 그 파일을 읽고 표를 조회하는 도구를 메인 에이전트에 붙인다.
    서브에이전트에만 있으면 메인이 기본 파일 도구로 없는 경로를 뒤지다 모델 호출 한도를 다 쓴다.
    읽기 전용이고, 부를 때마다 올린 사람·열린 공유만 읽게 다시 확인한다 (core/tools/attachment.py · table_query.py)."""
    current = list(spec.get("tools") or [])
    missing = [s.name for s in (ATTACHMENT_SPEC, TABLE_QUERY_SPEC) if s.name in tools and s.name not in current]
    return {**spec, "tools": [*current, *missing]} if missing else spec
