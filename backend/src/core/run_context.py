"""실행 한 번의 컨텍스트. 서버가 채우며 LLM 이 바꿀 수 없다.

그래프를 부를 때 context=RunContext(...) 로 넘기면 미들웨어가 runtime.context 로 읽는다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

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
