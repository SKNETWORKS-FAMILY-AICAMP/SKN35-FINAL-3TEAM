"""메인 서버가 켜질 때 한 번 조립하는 부분: MCP·업무 도구 + 모델 + 미들웨어 → 딥에이전트.

    runtime = await create_runtime(data_dir, checkpointer=...)
    agent = runtime.build(AgentSpec(...))          # 워크플로에서는 노드 하나가 된다
    await agent.ainvoke(inputs, config, context=RunContext(principal=..., session_id=...))

MCP 서버는 따로 켠다. Gmail·Drive·시장은 {GMAIL_MCP|GDRIVE_MCP|MARKET_MCP}_URL 이 있으면 등록하고 호출할 때 접속한다.
EXTRA_MCP_URLS 서버는 여기서 도구 목록을 받으므로 먼저 켜져 있어야 한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph

from agents.deep.builder import AgentSpec, ModelResolver, build_agent
from core.middleware.injection_guard import InjectionGuard
from core.middleware.stack import GuardDeps, MiddlewareFactory, load_middleware_config, middleware_factory
from core.models import ModelCatalog, build_chat_model, load_catalog
from core.safeguard import ContentCheck
from core.tools.catalog import build_tools
from permission.contracts import AuditLogger, PermissionChecker
from permission.dev import EffectChecker, LogAudit


@dataclass(frozen=True)
class AgentRuntime:
    tools: dict[str, BaseTool]
    resolve_model: ModelResolver
    middleware: MiddlewareFactory
    checkpointer: BaseCheckpointSaver | None

    def build(self, spec: AgentSpec) -> CompiledStateGraph:
        return build_agent(spec, tools=self.tools, resolve_model=self.resolve_model,
                           middleware=self.middleware, checkpointer=self.checkpointer)


async def create_runtime(
    data_dir: Path,
    *,
    checkpointer: BaseCheckpointSaver | None,
    checker: PermissionChecker | None = None,
    audit: AuditLogger | None = None,
    catalog: ModelCatalog | None = None,
    resolve_model: ModelResolver | None = None,
    **tool_options: Any,
) -> AgentRuntime:
    """checkpointer 가 없으면 승인(interrupt) 뒤에 이어서 실행할 수 없다. tool_options 는 build_tools 로 넘긴다."""
    catalog = catalog or load_catalog()
    tools = await build_tools(data_dir, **tool_options)
    deps = GuardDeps(checker=checker or EffectChecker(), audit=audit or LogAudit(), tools=tools,
                     injection_guard=InjectionGuard.from_env(), content_check=ContentCheck.from_config())
    return AgentRuntime(
        tools=tools,
        resolve_model=resolve_model or (lambda model_id: build_chat_model(catalog.get(model_id))),
        middleware=middleware_factory(load_middleware_config(), deps, catalog),
        checkpointer=checkpointer,
    )
