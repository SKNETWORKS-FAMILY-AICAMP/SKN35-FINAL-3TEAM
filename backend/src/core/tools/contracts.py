"""Shared tool input metadata and business results."""

from dataclasses import dataclass, field
from typing import Any, Literal, NotRequired, Protocol, TypedDict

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
    destructive: bool = False  # 있던 내용을 덮어쓰거나 지운다. 승인 카드에 경고로 보인다

    @property
    def label(self) -> str:
        return self.display_name or self.name


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    ok: bool
    content: str
    data: Any = None


class ApprovalPreview(TypedDict):
    """승인 카드에 보일 지금 상태 (바뀌기 전 값, 취소할 예약 등). 모델에는 주지 않는다."""

    title: str
    items: dict[str, Any]  # 이름 → 값 (글 또는 표 모양의 행들)
    note: NotRequired[str | None]


class Tool(Protocol):
    """선택: async def approval_preview(call) -> ApprovalPreview | None 를 두면 승인을 요청하기 직전에 부른다. 읽기만 해야 한다."""

    spec: ToolSpec

    async def run(self, call: ToolCall) -> ToolResult: ...
