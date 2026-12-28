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
    editable: tuple[str, ...] = ()  # 결정할 사람이 승인하면서 고칠 수 있는 글 인자 (메일 제목·본문). 받는 사람처럼 대상을 바꾸는 인자는 넣지 않는다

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
    """선택 1: async def approval_preview(call) -> ApprovalPreview | None 를 두면 승인을 요청하기 직전에 부른다. 읽기만 해야 한다.
    선택 2: async def check(call) -> str | None 를 두면 승인을 처음 요청하기 전에 부른다. 이대로는 실행할 수 없으면 그 이유를 돌려준다
    (빠진 입력, 지난 시각 등). 그러면 승인 카드를 띄우지 않고 이유를 모델에 돌려줘 고쳐 부르게 한다. 읽기만 해야 하고 run 과 같은 검사를 쓴다."""

    spec: ToolSpec

    async def run(self, call: ToolCall) -> ToolResult: ...
