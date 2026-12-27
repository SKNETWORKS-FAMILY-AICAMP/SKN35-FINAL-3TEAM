"""실행 한 번의 컨텍스트. 서버가 채우며 LLM 이 바꿀 수 없다.

그래프를 부를 때 context=RunContext(...) 로 넘기면 미들웨어가 runtime.context 로 읽는다.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from permission.contracts import Principal


@dataclass(frozen=True)
class RunContext:
    principal: Principal
    session_id: str
    agent_id: str | None = None
    run_id: str | None = None
    workflow_role: Literal["lookup", "maker", "checker", "executor"] | None = None
    verification_held: bool = False
    # 사용자 기억(core/middleware/memory.py): write = 읽고 고침(채팅), read = 읽기만(빌더 시험), off = 안 씀(워크플로)
    memory: Literal["off", "read", "write"] = "off"
    # 에이전트에 고정한 지식 문서(spec.knowledge). 문서 검색·열람 툴이 이 안에서만 찾는다. None = 볼 수 있는 문서 전체
    knowledge: tuple[int, ...] | None = None
    # 이번 차례 사용자 말(첨부 목록 뺀 글). 첨부 읽기(core/tools/attachment.py)가 query 없이 불리면 이 말과 가까운 문단부터 준다
    question: str | None = None
    # 이번 실행에서 도구가 문서함에 저장한 문서 (core/tools/registry.made_document). 서브에이전트가 만든 것도 여기 쌓인다
    made: list[dict] = field(default_factory=list, compare=False)


def knowledge_of(spec: Mapping[str, Any]) -> tuple[int, ...] | None:
    """실행하는 spec(초안·게시 버전)의 고정 문서. 비어 있으면 None (고정 안 함)."""
    ids = tuple(int(i) for i in spec.get("knowledge") or [])
    return ids or None
