"""Shared tool input metadata and business results."""

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from permission.contracts import ToolCall


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any] = field(
        default_factory=lambda: {"type": "object", "properties": {}}
    )
    display_name: str = ""
    effect: Literal["read", "write", "send"] = "write"
    domain: str = ""
    requires_approval: bool = False

    @property
    def label(self) -> str:
        return self.display_name or self.name


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    ok: bool
    content: str
    data: Any = None


class Tool(Protocol):
    spec: ToolSpec

    async def run(self, call: ToolCall) -> ToolResult: ...
