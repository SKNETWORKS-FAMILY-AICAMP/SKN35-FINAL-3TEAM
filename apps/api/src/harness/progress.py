"""에이전트 진행 이벤트 (계약 밖, 선택). 채팅 화면의 진행 그래프(React Flow)가 쓴다.

AgentRunner(on_event=...) 에 콜백을 주면 단계가 바뀔 때마다 부른다. 콜백이 없으면 아무 일도 하지 않는다.
콜백이 실패해도 에이전트 실행은 계속된다 (화면 문제로 업무가 멈추면 안 된다).

이벤트 모양 (routers/chat.py 의 /messages/stream 이 그대로 보낸다):
    {"type": "step", "id": "tool:call_1", "kind": "search", "label": "사내 문서 검색",
     "status": "running", "detail": None}

  kind    plan(계획) · search(조회·검색) · tool(등록·발송 작업) · approval(사람 승인)
          · answer(답 작성) · check(답 검증) · done(완료)
  status  running · waiting(승인 대기) · done · denied · error

보내지 않는 것: 툴 인자 원문, 검색어, 질문·답 본문, 고객 정보, 내부 프롬프트.
label 은 툴의 화면 이름(ToolSpec.label)이나 서버가 정한 고정 문구, detail 도 서버가 정한 고정 문구만 쓴다.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from contracts.harness import ToolSpec

log = logging.getLogger(__name__)

OnEvent = Callable[[dict[str, Any]], Awaitable[None]]

# 단계별 화면 문구 (detail 에도 이 문구들만 쓴다)
PLAN = "계획 세우기"
ANSWER = "답 작성"
CHECK = "답 검증"
DONE = "완료"
APPROVAL = "사람 승인"


def tool_kind(spec: ToolSpec) -> str:
    """조회 툴은 '검색', 등록·발송 툴은 '작업'으로 나눠 그린다."""
    return "search" if spec.effect == "read" else "tool"


class Progress:
    def __init__(self, on_event: OnEvent | None = None) -> None:
        self._on_event = on_event
        self._count: dict[str, int] = {}

    @property
    def enabled(self) -> bool:
        return self._on_event is not None

    def new_id(self, kind: str) -> str:
        """같은 단계를 여러 번 지나갈 때 구분하는 id (answer:1, answer:2 ...)."""
        self._count[kind] = self._count.get(kind, 0) + 1
        return f"{kind}:{self._count[kind]}"

    async def step(self, id: str, kind: str, label: str, status: str, detail: str | None = None, **extra) -> None:
        """extra: 값이 있는 것만 이벤트에 더한다 (예: approver_name, 상급자 승인 대기)."""
        if self._on_event is None:
            return
        try:
            await self._on_event({"type": "step", "id": id, "kind": kind, "label": label,
                                  "status": status, "detail": detail, **{k: v for k, v in extra.items() if v is not None}})
        except Exception:
            log.warning("진행 이벤트 전달 실패 (%s %s)", kind, status, exc_info=True)
