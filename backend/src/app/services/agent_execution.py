"""Build and run the Deep Agent from a saved PostgreSQL version."""

from collections.abc import Mapping
from dataclasses import dataclass

from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from pydantic import TypeAdapter

from agents.deep.builder import AgentSpec, ModelResolver, build_agent
from app.services.runs import Runner
from core.middleware.stack import MiddlewareFactory

AGENT_SPEC = TypeAdapter(AgentSpec)


@dataclass(frozen=True)
class AgentExecution:
    tools: Mapping[str, BaseTool]
    resolve_model: ModelResolver
    middleware: MiddlewareFactory
    checkpointer: BaseCheckpointSaver
    runner: Runner

    def build(self, spec: dict, *, nested: bool = False):
        return build_agent(
            AGENT_SPEC.validate_python(spec),
            tools=self.tools,
            resolve_model=self.resolve_model,
            middleware=self.middleware,
            checkpointer=None if nested else self.checkpointer,
        )
