"""문서 등급 라벨과 외부 전송 검사.

툴 결과(artifact 또는 JSON 본문)에 나온 doc_id 를 모아 등급을 찾는다.
  - 라벨: 이번 실행에서 모델이 읽은 사내 문서의 최고 등급을 상태(doc_label)에 둔다.
    권한 미들웨어가 이 값을 ToolCall.context["envelope"]["label"] 로 넘겨, 발송 툴 판정에 쓸 수 있게 한다.
    서브에이전트가 읽은 문서도 상태로 메인에 올라온다 (max 로 합친다).
  - 외부 전송 검사: 외부 모델(models.yaml external: true)이면 max_doc_grade 를 넘는 문서가 든 툴 결과를
    모델에 넘기지 않는다. max_doc_grade 가 null 이면 문서가 든 결과는 모두 넘기지 않는다.
    넘기지 않은 결과는 모델이 보지 않았으므로 라벨을 올리지 않는다. 넘기지 않으면 on_withheld 로 알린다 (감사 기록, egress.py).
    모델 사용 권한·외부 MCP 로 나가는 인자 검사는 egress.py 가 한다.
등급을 모르면(조회 함수가 없거나 실패) 가장 높은 등급으로 본다.
고객 데이터(대출·심사 건)는 doc_id 가 없어 라벨에 들어가지 않는다.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable, Iterable
from typing import Annotated, Any, NotRequired

from langchain.agents.middleware import AgentMiddleware, AgentState, ToolCallRequest
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from core.models import ModelSpec

log = logging.getLogger(__name__)

DocGrades = Callable[[list[str]], Awaitable[dict[str, int]]]  # doc_id 목록 → {doc_id: 등급}
Withheld = Callable[[ToolCallRequest, int, str], Awaitable[None]]  # (요청, 등급, 이유) — 넘기지 않은 결과 기록


def _max(a: int | None, b: int | None) -> int | None:
    return b if a is None else a if b is None else max(a, b)


def _union(a: list[str] | None, b: list[str] | None) -> list[str]:
    return sorted(set(a or ()) | set(b or ()))


class LabelState(AgentState):
    doc_label: NotRequired[Annotated[int | None, _max]]  # 읽은 문서의 최고 등급. 아무것도 안 읽었으면 없음
    doc_sources: NotRequired[Annotated[list[str], _union]]  # 읽은 doc_id


def doc_ids(value: Any) -> set[str]:
    """JSON 값 안의 모든 doc_id (중첩 dict·list 를 따라간다)."""
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "doc_id" and isinstance(item, (str, int)) and not isinstance(item, bool):
                found.add(str(item))
            else:
                found |= doc_ids(item)
    elif isinstance(value, list):
        for item in value:
            found |= doc_ids(item)
    return found


def result_doc_ids(message: ToolMessage) -> set[str]:
    found = doc_ids(message.artifact) if message.artifact is not None else set()
    if isinstance(message.content, str) and message.content.lstrip()[:1] in ("{", "["):
        try:
            found |= doc_ids(json.loads(message.content))
        except ValueError:
            pass
    return found


class DocLabelMiddleware(AgentMiddleware[LabelState]):
    name = "doc_label"
    state_schema = LabelState

    def __init__(
        self,
        grades: DocGrades | None,
        model: ModelSpec | None,  # None: 모델 없이 툴만 부를 때 (워크플로 툴 칸) — 외부 전송 검사 없음
        guarded_tools: Iterable[str],
        *,
        unknown_grade: int,
        withheld_text: str,
        on_withheld: Withheld | None = None,
    ) -> None:
        super().__init__()
        self.grades = grades
        self.model = model
        self.guarded_tools = frozenset(guarded_tools)
        self.unknown_grade = unknown_grade
        self.withheld_text = withheld_text
        self.on_withheld = on_withheld

    async def _grade(self, ids: set[str]) -> int:
        if self.grades is None:
            return self.unknown_grade
        try:
            found = await self.grades(sorted(ids))
        except Exception:
            log.warning("문서 등급 조회 실패 (가장 높은 등급으로 본다)", exc_info=True)
            return self.unknown_grade
        return max(int(found[i]) if i in found else self.unknown_grade for i in ids)

    def _blocked(self, grade: int) -> bool:
        if self.model is None or not self.model.external:
            return False
        return self.model.max_doc_grade is None or grade > self.model.max_doc_grade

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command]],
    ) -> ToolMessage | Command:
        response = await handler(request)
        if request.tool_call["name"] not in self.guarded_tools or not isinstance(response, ToolMessage):
            return response
        if response.status == "error":
            return response
        ids = result_doc_ids(response)
        if not ids:
            return response
        grade = await self._grade(ids)
        if self._blocked(grade):
            if self.on_withheld is not None:
                await self.on_withheld(request, grade, self.withheld_text)
            return response.model_copy(update={"content": self.withheld_text, "artifact": None, "status": "error"})
        return Command(update={"messages": [response], "doc_label": grade, "doc_sources": sorted(ids)})
