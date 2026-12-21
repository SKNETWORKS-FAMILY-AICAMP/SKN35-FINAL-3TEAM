"""권한 계약 (에이전트 실행 ↔ 권한). 옛 레포 contracts/permission.py 에서 옮겨 왔다.
core/middleware/permission.py 가 툴을 실행하기 직전에 반드시 await PermissionChecker.check() 를 호출한다.
모든 프로토콜 메서드는 async 다 (정책·감사 저장소가 DB/네트워크일 수 있으므로).
- ALLOW: 바로 실행
- DENY : 실행하지 않고, reason 을 툴 결과(에러)로 LLM 에게 돌려준다
- ASK  : LangGraph interrupt() 로 사용자 승인을 기다린 뒤 결과에 따라 실행/거부

권한 쪽은 이 파일의 타입만 보고 구현하고, 하네스 쪽은 구현을 몰라도 된다.
여기를 바꾸려면 하네스·권한 담당 둘 다 동의해야 한다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, Protocol, runtime_checkable

# 코드가 뜻을 아는 기본 역할 (user_role.role). 화면 권한용 사용자 정의 역할은 screen_role 에 따로 있다
ADMIN, DEPT_HEAD, MEMBER = "admin", "dept_head", "member"
BUILTIN_ROLES = frozenset({ADMIN, DEPT_HEAD, MEMBER})

# 외부 모델 사용도 같은 정책 규칙으로 판정한다. 규칙의 tool 에 'model:<models.yaml id>' 를 적는다.
# 모델 판정에는 tool '*' 규칙을 쓰지 않는다 (툴용 규칙이 모델 허용으로 새지 않게). 맞는 규칙이 없으면 기본값(거절).
MODEL_RULE_PREFIX = "model:"


def model_rule_name(model_id: str) -> str:
    return MODEL_RULE_PREFIX + model_id


class Decision(str, Enum):
    ALLOW = "allow"
    DENY = "deny"
    ASK = "ask"


@dataclass(frozen=True)
class Principal:
    """누가 요청했는가. ABAC 판단의 기준 (역할 + 속성).

    attributes 표준 키 (ERD users 테이블과 같은 이름):
      dept_id  소속 부서 ID
      position       직급
      security_grade 보안등급 (int, 클수록 높음)
    필요하면 키를 더 넣어도 된다. 값은 로그인 시점에 서버가 채우며 LLM 이 바꿀 수 없다.
    """

    user_id: str
    roles: tuple[str, ...] = ()
    # dict 라서 해시에서는 뺀다 (Principal 자체는 계속 해시 가능)
    attributes: dict[str, Any] = field(default_factory=dict, hash=False)


@dataclass(frozen=True)
class ToolCall:
    """LLM 이 요청한 툴 호출 1건."""

    call_id: str  # LLM 이 준 tool_call id (결과를 돌려줄 때 짝 맞추기용)
    tool_name: str
    arguments: dict[str, Any]
    principal: Principal
    session_id: str
    agent_id: str | None = None  # 어떤 에이전트로 실행 중인지 (None = 에이전트 밖의 실행). 감사 로그용
    run_id: str | None = None  # 어떤 실행(RunContext.run_id) 안의 호출인지
    # 판정에 쓰는 주체 밖 속성 (LLM 이 아니라 서버가 채운다). 표준 키:
    #   tool      {effect}                       툴 효과 (read · write · send · approval)
    #   agent     {id, role, effects}            어떤 역할의 에이전트가 부르는가 (워크플로 역할 노드)
    #   envelope  {label, sources, held}         이번 실행이 읽은 문서의 최고 등급·근거·검증 보류 여부
    #   recipient {external, clearance}          발송 툴의 받는 사람
    #   env       {business_hours}               환경
    #   model     {id, external, max_doc_grade}  외부 모델 사용 판정 (tool_name 이 'model:<id>' 일 때)
    #   destination {server, external, max_doc_grade}  툴이 데이터를 보내는 MCP 서버 (반출 검사·감사 기록)
    # dict 라서 해시에서는 뺀다.
    context: dict[str, Any] = field(default_factory=dict, hash=False)


@dataclass(frozen=True)
class PermissionResult:
    decision: Decision
    reason: str = ""  # DENY/ASK 일 때 사람이 읽을 이유 (LLM·사용자에게 그대로 보여줌)
    rule_id: str | None = None  # 어떤 정책 규칙에 걸렸는지 (없으면 기본값 적용)
    approver: str | None = None  # 지정 승인자의 로그인 ID


@runtime_checkable
class PermissionChecker(Protocol):
    async def check(self, call: ToolCall) -> PermissionResult: ...

# 승인 요청의 결과 (DB approval_request.status 와 같은 값)
#   approved  사용자가 승인함 → 실행
#   rejected  사용자가 거절함
#   timeout   정해진 시간 안에 응답이 없음
ApprovalOutcome = Literal["approved", "rejected", "timeout"]


@dataclass(frozen=True)
class AuditRecord:
    """권한 판정 1건의 기록. 감사 로그 한 줄(JSONL)에 해당."""

    call: ToolCall
    result: PermissionResult
    approval: ApprovalOutcome | None = None  # ASK 였을 때 승인 결과, 그 외엔 None
    executed: bool = False
    tool_ok: bool | None = None  # executed 일 때 툴이 성공(ToolResult.ok)했는지. 실행 안 했으면 None
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    event_type: str = "tool_call"


@runtime_checkable
class AuditLogger(Protocol):
    async def log(self, record: AuditRecord) -> None: ...


# ── 공통 정책 규칙 (ABAC) ───────────────────────────────────
#
# 정책 파일 형식(YAML 등)은 각자 자유. 다만 공통 테스트를 돌리려면
# 아래 PolicyRule 목록을 받아 체커를 만들 수 있어야 한다.
# 매칭 규칙:
# - 목록 순서대로 보고 처음 맞는 규칙이 이긴다.
# - tool 이 "*" 이면 모든 툴에 맞는다.
# - roles 가 비어 있으면 모든 사용자, 아니면 principal.roles 중 하나라도 겹치면 맞는다.
# - conditions 는 모두(AND) 참이어야 맞는다. 비어 있으면 조건 없음.
# - 맞는 규칙이 없으면 default 결정, rule_id=None.
# - DENY / ASK 결과의 reason 은 비어 있으면 안 된다.
#
# Condition 평가:
# - attr / value_from 은 "principal.<키>" 또는 "args.<키>" 경로다.
#     principal.user_id, principal.roles, principal.<attributes 의 키>
#     args.<툴 인자 키>  (점으로 중첩 dict 를 따라간다: args.target.dept_id)
#   ToolCall.context 의 키도 경로로 쓴다: tool.effect, agent.role, agent.effects,
#     envelope.label, envelope.held, recipient.external, recipient.clearance, env.business_hours,
#     content.risk (보낼 글의 위험 분류 코드 목록, Kanana Siren: I1~I4), content.checked (모든 조각을 판정했는지)
# - 비교 대상은 value_from 이 있으면 그 경로의 값, 없으면 value.
# - attr 또는 value_from 경로에 값이 없으면 그 조건은 거짓이다.
#   (그래서 DENY 규칙이 속성 누락으로 빠져나갈 수 있다. 위험한 툴은 default 를 deny/ask 로 둘 것)
# - 타입이 안 맞아 비교할 수 없으면 (예: "3" > 2) 예외 없이 거짓이다.
# - op:
#     eq, ne                 같다 / 다르다
#     gt, gte, lt, lte       크기 비교 (숫자)
#     in, not_in             값이 비교 대상(리스트) 안에 있다 / 없다
#     contains               값(리스트·문자열)이 비교 대상을 포함한다


ConditionOp = Literal["eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in", "contains"]


@dataclass(frozen=True)
class Condition:
    attr: str
    op: ConditionOp
    value: Any = None
    value_from: str | None = None  # 다른 경로 값과 비교할 때 (예: "principal.dept_id")


@dataclass(frozen=True)
class PolicyRule:
    id: str
    tool: str  # 툴 이름 또는 "*"
    decision: Decision
    roles: tuple[str, ...] = ()
    reason: str = ""
    conditions: tuple[Condition, ...] = ()
