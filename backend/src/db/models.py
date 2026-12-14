"""ORM 모델 — docs/architecture/schema.postgres.sql (팀 ERD, 24개 표) 와 같은 표·칸.

- 표를 만들고 바꾸는 건 alembic/ 마이그레이션이 한다. 이 파일은 코드에서 표를 읽고 쓰기 위한 지도다.
  그래서 CHECK 제약·트리거·부분 인덱스는 여기 다시 적지 않고 마이그레이션에만 둔다 (한 곳에서만 관리).
- 팀 ERD 에서 바꾼 것은 [DB 추가](0002)·[0003]·[0011]·[0012] 처럼 마이그레이션 번호로 표시한다.
- 칸을 바꿀 땐: 마이그레이션 추가 → 이 파일 수정 → tests/db 의 모델·DB 일치 테스트로 확인.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

from pgvector.sqlalchemy import HALFVEC
from sqlalchemy import (CHAR, BigInteger, Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, Identity, Index, Integer, LargeBinary,
                        Numeric, String, Text, text)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

EMBEDDING_DIM = 2048  # chunk.embedding 차원 — [0004] KURE-v3, halfvec(2048)


class Base(DeclarativeBase):
    pass


def _id() -> Mapped[int]:
    """BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY — 값은 DB 가 정한다."""
    return mapped_column(BigInteger, Identity(always=True), primary_key=True)


def _now() -> Mapped[datetime]:
    """TIMESTAMPTZ NOT NULL DEFAULT now()"""
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


# ── 조직 ────────────────────────────────────────────────

class Dept(Base):
    __tablename__ = "dept"
    id: Mapped[int] = _id()
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    head_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", name="fk_dept_head",
                                                                               use_alter=True))


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = _id()
    login_id: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    dept_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("dept.id"), nullable=False)
    position: Mapped[str | None] = mapped_column(String(50))
    security_grade: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))  # 1~5
    job: Mapped[str | None] = mapped_column(String(20))  # [0024] 직무 (여신·수신·외환·준법·감사·경영지원)
    # [DB 추가] 사내 통합 로그인(SSO) 연결용. 로그인 방식이 정해지기 전까지 비어 있다.
    auth_provider: Mapped[str | None] = mapped_column(String(30))   # 예: ldap, saml, oidc
    external_id: Mapped[str | None] = mapped_column(String(255))    # SSO 쪽 계정 ID
    # [0007] 로그인. 비밀번호 원문은 저장하지 않는다 (scrypt 해시만)
    password_hash: Mapped[str | None] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    failed_login_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UserAdditionalDept(Base):
    __tablename__ = "user_additional_dept"
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    dept_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("dept.id", ondelete="CASCADE"), primary_key=True)


class UserRole(Base):
    __tablename__ = "user_role"
    role: Mapped[str] = mapped_column(String(50), primary_key=True)  # admin | dept_head | member
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)


class LoginSession(Base):
    """[0007] 로그인 세션. 쿠키 토큰은 저장하지 않고 SHA-256 만 둔다."""
    __tablename__ = "login_session"
    token_hash: Mapped[str] = mapped_column(CHAR(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = _now()
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    client_ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(300))


# ── 에이전트 ────────────────────────────────────────────

class PrivateWorkflow(Base):
    __tablename__ = "private_workflow"
    __table_args__ = (Index("idx_private_workflow_owner_updated", "owner_user_id", "updated_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    owner_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    graph: Mapped[dict] = mapped_column(JSONB, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    updated_at: Mapped[datetime] = _now()


class PrivateWorkflowRelease(Base):
    """[0021] 게시한 워크플로 스냅샷. 채팅·일정 실행은 가장 큰 release_no 를 쓴다 (초안 편집은 반영되지 않는다)."""
    __tablename__ = "private_workflow_release"
    id: Mapped[int] = _id()
    workflow_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("private_workflow.id", ondelete="CASCADE"),
                                                   nullable=False)
    release_no: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    graph: Mapped[dict] = mapped_column(JSONB, nullable=False)
    note: Mapped[str | None] = mapped_column(String(200))
    published_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    published_at: Mapped[datetime] = _now()


class WorkflowRun(Base):
    """[0021] 워크플로 실행 기록. 실행한 본인만 본다. steps 는 노드별 상태·결과 미리보기."""
    __tablename__ = "workflow_run"
    __table_args__ = (Index("idx_workflow_run_list", "workflow_id", "user_id", "started_at"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    workflow_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("private_workflow.id", ondelete="CASCADE"),
                                                   nullable=False)
    release_no: Mapped[int | None] = mapped_column(Integer)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    trigger: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    input: Mapped[str | None] = mapped_column(Text)
    inputs: Mapped[dict | None] = mapped_column(JSONB)
    output: Mapped[str | None] = mapped_column(Text)
    detail: Mapped[str | None] = mapped_column(Text)
    steps: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    llm_calls: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    started_at: Mapped[datetime] = _now()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentTemplate(Base):
    __tablename__ = "agent_template"
    id: Mapped[int] = _id()
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    example: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    updated_at: Mapped[datetime] = _now()


class AgentTemplateTool(Base):
    __tablename__ = "agent_template_tool"
    tool_name: Mapped[str] = mapped_column(String(100), primary_key=True)
    template_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("agent_template.id", ondelete="CASCADE"),
                                             primary_key=True)


class Agent(Base):
    __tablename__ = "agent"
    __table_args__ = (CheckConstraint("min_grade BETWEEN 1 AND 5", name="ck_agent_min_grade"),)
    id: Mapped[int] = _id()
    owner_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    scope: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'personal'"))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'active'"))
    min_grade: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))  # [0024] 쓰지 않음
    template_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("agent_template.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()
    disabled_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))  # [0008]
    # [0020] 개발자 모드 워크플로로 동작하는 에이전트 (채팅에서 고르면 워크플로를 실행한다)
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True),
                                                         ForeignKey("private_workflow.id", ondelete="SET NULL"))


class ToolAccess(Base):
    __tablename__ = "tool_access"
    __table_args__ = (CheckConstraint("min_grade BETWEEN 1 AND 5", name="ck_tool_access_min_grade"),)
    name: Mapped[str] = mapped_column(String(100), primary_key=True)
    # 0023과 구버전 서버의 호환을 위해 보존하며 현재 도구 실행·목록에서는 읽지 않는다.
    min_grade: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))


class AgentTool(Base):
    __tablename__ = "agent_tool"
    tool_name: Mapped[str] = mapped_column(String(100), primary_key=True)
    agent_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("agent.id", ondelete="CASCADE"), primary_key=True)


class AgentShareRequest(Base):
    __tablename__ = "agent_share_request"
    id: Mapped[int] = _id()
    agent_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("agent.id", ondelete="CASCADE"), nullable=False)
    requester_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    approver_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    requested_scope: Mapped[str] = mapped_column(String(20), nullable=False)  # dept | company
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'pending'"))
    comment: Mapped[str | None] = mapped_column(Text)
    requested_at: Mapped[datetime] = _now()
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))  # [0008]
    decision_comment: Mapped[str | None] = mapped_column(Text)  # [0008]


class AgentAssignment(Base):
    __tablename__ = "agent_assignment"
    agent_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("agent.id", ondelete="CASCADE"), primary_key=True)
    dept_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("dept.id", ondelete="CASCADE"),
                                         primary_key=True)
    assigned_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    assigned_at: Mapped[datetime] = _now()


# ── 대화 ────────────────────────────────────────────────

class ChatSession(Base):
    __tablename__ = "chat_session"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          server_default=text("gen_random_uuid()"))
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    agent_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("agent.id", ondelete="SET NULL"))
    title: Mapped[str | None] = mapped_column(String(200))
    updated_at: Mapped[datetime] = _now()  # 메시지가 추가되면 DB 트리거가 갱신
    agent_removed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))  # [0008]


class AgentRun(Base):
    __tablename__ = "agent_run"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          server_default=text("gen_random_uuid()"))
    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True),
                                                  ForeignKey("chat_session.id", ondelete="CASCADE"), nullable=False)
    llm_calls: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    stop_reason: Mapped[str | None] = mapped_column(String(20))  # completed | max_turns | denied
    started_at: Mapped[datetime] = _now()
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    denial: Mapped[dict | None] = mapped_column(JSONB)  # 0009: denied 일 때 무엇이 왜 막혔는지


class Message(Base):
    __tablename__ = "message"
    id: Mapped[int] = _id()
    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True),
                                                  ForeignKey("chat_session.id", ondelete="CASCADE"), nullable=False)
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("agent_run.id", ondelete="SET NULL"))
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)  # system | user | assistant | tool
    content: Mapped[str | None] = mapped_column(Text)
    tool_call_id: Mapped[str | None] = mapped_column(String(100))
    has_work_data: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


class ToolCall(Base):
    __tablename__ = "tool_call"
    call_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    message_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("message.id", ondelete="CASCADE"), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    tool_name: Mapped[str] = mapped_column(String(100), nullable=False)
    arguments: Mapped[dict | None] = mapped_column(JSONB)
    ok: Mapped[bool | None] = mapped_column(Boolean)
    result_content: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    has_work_data: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


class ApprovalRequest(Base):
    __tablename__ = "approval_request"
    id: Mapped[int] = _id()
    call_id: Mapped[str] = mapped_column(String(100), ForeignKey("tool_call.call_id", ondelete="CASCADE"),
                                         nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'pending'"))
    reason: Mapped[str] = mapped_column(Text, nullable=False)


# ── 권한·감사 ───────────────────────────────────────────

class PolicyRule(Base):
    __tablename__ = "policy_rule"
    policy_rule_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    priority: Mapped[int] = mapped_column(Integer, nullable=False)
    tool: Mapped[str] = mapped_column(String(100), nullable=False)
    decision: Mapped[str] = mapped_column(String(10), nullable=False)  # allow | deny | ask
    conditions: Mapped[dict | None] = mapped_column(JSONB)
    reason: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))


class AuditLog(Base):
    """추가만 된다. 고치거나 지우려 하면 DB 트리거가 거부한다 (마이그레이션 0002)."""
    __tablename__ = "audit_log"
    id: Mapped[int] = _id()
    event_type: Mapped[str] = mapped_column(String(30), nullable=False, server_default=text("'tool_call'"))
    call_id: Mapped[str | None] = mapped_column(String(100))  # 0010: tool_call 외래키 없음 (대화를 지워도 남게)
    session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    agent_id: Mapped[int | None] = mapped_column(BigInteger)
    tool_name: Mapped[str | None] = mapped_column(String(100))
    arguments: Mapped[dict | None] = mapped_column(JSONB)
    principal_snapshot: Mapped[dict | None] = mapped_column(JSONB)
    decision: Mapped[str | None] = mapped_column(String(10))
    reason: Mapped[str | None] = mapped_column(Text)
    rule_id: Mapped[str | None] = mapped_column(String(100))  # 0010: 정책은 yaml 에 있어 policy_rule 외래키 없음
    approval: Mapped[str | None] = mapped_column(String(20))
    executed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    tool_ok: Mapped[bool | None] = mapped_column(Boolean)
    target_type: Mapped[str | None] = mapped_column(String(30))
    target_id: Mapped[int | None] = mapped_column(BigInteger)
    ts: Mapped[datetime] = _now()
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))  # 0010: 어느 요청에서 나온 판정인지


# ── 문서 (사내 지식) ────────────────────────────────────

class Doc(Base):
    __tablename__ = "doc"
    id: Mapped[int] = _id()
    owner_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    owner_dept_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("dept.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(30), nullable=False)  # 내규 | 매뉴얼 | 상품 | 법령 | 공문
    scope: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'company'"))  # dept | company | job
    security_grade: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    domain: Mapped[str | None] = mapped_column(String(20))  # [0024] 업무 분류 (직무). 비어 있으면 공통
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'active'"))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DocVersion(Base):
    __tablename__ = "doc_version"
    id: Mapped[int] = _id()
    doc_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("doc.id", ondelete="CASCADE"), nullable=False)  # [0003] document_id → doc_id
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    storage_path: Mapped[str] = mapped_column(String(500), nullable=False)  # STORAGE_ROOT 기준 상대 경로
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'processing'"))
    sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    effective_date: Mapped[date | None] = mapped_column(Date)
    parse_profile: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'accurate'"))
    parsed_path: Mapped[str | None] = mapped_column(String(500))
    registered_at: Mapped[datetime] = _now()


class DocFile(Base):
    """[0027] 문서 버전의 원본(original)·파싱본(parsed JSON). 팀원 누구나 원문 보기·원본 받기를 할 수 있게 DB 에 둔다."""
    __tablename__ = "doc_file"
    doc_version_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("doc_version.id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(10), primary_key=True)  # original | parsed
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = _now()


class Chunk(Base):
    """청킹 확정 때 바뀔 수 있는 표 (벡터 위치·칸 구성)."""
    __tablename__ = "chunk"
    id: Mapped[int] = _id()
    doc_version_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("doc_version.id", ondelete="CASCADE"),
                                                nullable=False)  # [0003] document_version_id → doc_version_id
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    page: Mapped[int | None] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    owner_dept_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    scope: Mapped[str] = mapped_column(String(20), nullable=False)
    security_grade: Mapped[int] = mapped_column(Integer, nullable=False)
    heading_path: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    embedding: Mapped[list[float] | None] = mapped_column(HALFVEC(EMBEDDING_DIM))  # [0004] vector(1024) → halfvec(2048)


class Citation(Base):
    __tablename__ = "citation"
    message_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("message.id", ondelete="CASCADE"), primary_key=True)
    chunk_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("chunk.id", ondelete="CASCADE"), primary_key=True)
    score: Mapped[float | None] = mapped_column(Float(24))  # REAL


class AgentKnowledge(Base):
    __tablename__ = "agent_knowledge"
    id: Mapped[int] = _id()
    agent_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("agent.id", ondelete="CASCADE"), nullable=False)
    doc_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("doc.id", ondelete="CASCADE"))  # [0003] document_id → doc_id
    category: Mapped[str | None] = mapped_column(String(30))


# ── 작업 파일 ───────────────────────────────────────────

class WorkFile(Base):
    __tablename__ = "work_file"
    id: Mapped[int] = _id()
    session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True),
                                                         ForeignKey("chat_session.id", ondelete="SET NULL"))
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    storage_path: Mapped[str | None] = mapped_column(String(500))
    original_deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    parsed_path: Mapped[str | None] = mapped_column(String(500))
    pii_found: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    pii_summary: Mapped[dict | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'uploaded'"))
    uploaded_at: Mapped[datetime] = _now()
    last_used_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ── 산출물 ──────────────────────────────────────────────

class OutputFile(Base):
    __tablename__ = "output_file"
    id: Mapped[int] = _id()
    owner_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True),
                                                         ForeignKey("chat_session.id", ondelete="SET NULL"))
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("agent_run.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    storage_path: Mapped[str] = mapped_column(String(500), nullable=False)
    sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    has_customer_info: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    created_at: Mapped[datetime] = _now()
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    public_id: Mapped[str | None] = mapped_column(CHAR(32), unique=True)  # [0013] 화면·툴이 쓰는 문서 번호
    kind: Mapped[str] = mapped_column(String(30), nullable=False, server_default=text("'form'"))  # [0013]



class MailDispatch(Base):
    """[0026] "메일로 보내기" 요청 키. 같은 키로 두 번 발송하지 않게 막는다 (services/mail_dispatches.py)."""
    __tablename__ = "mail_dispatch"
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    request_key: Mapped[str] = mapped_column(String(100), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    result: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _now()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

class OutputSource(Base):
    __tablename__ = "output_source"
    id: Mapped[int] = _id()
    output_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("output_file.id", ondelete="CASCADE"), nullable=False)
    work_file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("work_file.id"))
    doc_version_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("doc_version.id"))  # [0003]


# ── 개인 메일 (커넥터 mcp-servers/gmail) — [0011 초안] ─────────
# 직원이 연결한 개인 Gmail 을 관계형 DB 에만 저장한다 (벡터DB · chunk 대상 아님).
# 읽고 쓰는 곳은 커넥터뿐이고, 모든 조회에 owner_user_id = 로그인 사용자 조건이 붙는다.

class MailAccount(Base):
    __tablename__ = "mail_account"
    owner_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    connected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class MailMessage(Base):
    __tablename__ = "mail_message"
    __table_args__ = (Index("ix_mail_owner_thread", "owner_user_id", "thread_id"),
                      Index("ix_mail_owner_sent", "owner_user_id", text("sent_at DESC")))
    owner_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    message_id: Mapped[str] = mapped_column(String(64), primary_key=True)           # Gmail 메시지 ID
    thread_id: Mapped[str] = mapped_column(String(64), nullable=False)              # Gmail 스레드 ID
    sender: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    to_addrs: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    cc_addrs: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    bcc_addrs: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    subject: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    labels: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    body: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    body_omitted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    content_hash: Mapped[str] = mapped_column(String(80), nullable=False)           # 같으면 다시 쓰지 않음
    synced_at: Mapped[datetime] = _now()


class MailSyncState(Base):
    __tablename__ = "mail_sync_state"
    owner_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    last_sync_end: Mapped[float | None] = mapped_column(Float)    # epoch 초
    window_start: Mapped[float | None] = mapped_column(Float)
    window_end: Mapped[float | None] = mapped_column(Float)
    checkpoint: Mapped[dict | None] = mapped_column(JSONB)        # NULL 이면 진행 중 아님
    job_id: Mapped[str | None] = mapped_column(String(64))


class MailSyncFailure(Base):
    __tablename__ = "mail_sync_failure"
    __table_args__ = (Index("ix_mail_failure_owner_job", "owner_user_id", "job_id"),)
    id: Mapped[int] = _id()
    owner_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    job_id: Mapped[str] = mapped_column(String(64), nullable=False)
    message_id: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(String(30), nullable=False)  # fetch_error | too_large | invalid_message
    detail: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    created_at: Mapped[datetime] = _now()


class MailSyncRun(Base):
    __tablename__ = "mail_sync_run"
    __table_args__ = (Index("ix_mail_run_owner", "owner_user_id", "id"),)
    id: Mapped[int] = _id()
    owner_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    job_id: Mapped[str] = mapped_column(String(64), nullable=False)
    mode: Mapped[str] = mapped_column(String(20), nullable=False)    # incremental | full | prune
    summary: Mapped[dict] = mapped_column(JSONB, nullable=False)
    finished_at: Mapped[datetime] = _now()


class MailArchive(Base):
    """[0012 초안] 퇴사(삭제)한 직원의 메일. users 를 지우기 직전에 트리거(trg_users_archive_mail)가 복사한다.
    직원이 이미 없으므로 users 외래키는 없다. 관리자만 본다 (MCP 툴로 열지 않음)."""
    __tablename__ = "mail_archive"
    __table_args__ = (Index("ix_mail_archive_user_thread", "former_user_id", "thread_id"),
                      Index("ix_mail_archive_user_sent", "former_user_id", text("sent_at DESC")),
                      Index("ix_mail_archive_login", "former_login_id"))
    former_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    message_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    former_login_id: Mapped[str] = mapped_column(String(100), nullable=False)
    former_name: Mapped[str] = mapped_column(String(100), nullable=False)
    former_dept_id: Mapped[int | None] = mapped_column(BigInteger)
    account_email: Mapped[str | None] = mapped_column(String(255))
    thread_id: Mapped[str] = mapped_column(String(64), nullable=False)
    sender: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    to_addrs: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    cc_addrs: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    bcc_addrs: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    subject: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    labels: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    body: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    body_omitted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    content_hash: Mapped[str] = mapped_column(String(80), nullable=False)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    archived_at: Mapped[datetime] = _now()


# ── 알림함·고객 안내 발송 기록 — [0013] ─────────────────

class Notification(Base):
    """직원 알림함. 받는 사람만 연다. 지우면 deleted_at 만 채운다."""
    __tablename__ = "notification"
    id: Mapped[int] = _id()
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)  # maturity_alert | notice_result
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    body_dropped: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    has_customer_info: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True),
                                                         ForeignKey("chat_session.id", ondelete="SET NULL"))
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("agent_run.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _now()
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CustomerNotice(Base):
    """고객 안내 메일 발송 기록 (UC-05). 같은 대출·만기일의 sending·sent 는 한 건 (부분 유일 인덱스는 마이그레이션에)."""
    __tablename__ = "customer_notice"
    id: Mapped[int] = _id()
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    loan_id: Mapped[str] = mapped_column(String(50), nullable=False)
    maturity_date: Mapped[date] = mapped_column(Date, nullable=False)
    recipient: Mapped[str] = mapped_column(String(255), nullable=False)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'sending'"))
    message_id: Mapped[str | None] = mapped_column(String(100))
    call_id: Mapped[str | None] = mapped_column(String(100))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = _now()


# ── 시장 DB (UC-02-1) — [0014] ──────────────────────────

class MarketFetch(Base):
    """금리·환율 받은 기록 한 번 (성공·빈 응답·오류·거부 모두)."""
    __tablename__ = "market_fetch"
    id: Mapped[int] = _id()
    source: Mapped[str] = mapped_column(String(20), nullable=False)  # live | replay
    requested_start: Mapped[date] = mapped_column(Date, nullable=False)
    requested_end: Mapped[date] = mapped_column(Date, nullable=False)
    file_path: Mapped[str | None] = mapped_column(String(500))
    sha256: Mapped[str | None] = mapped_column(CHAR(64))
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # loading | loaded | rejected | error
    detail: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    error: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = _now()
    loaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MarketValue(Base):
    """계열·관측일별 값. accepted 는 (계열, 관측일)마다 하나 (부분 유일 인덱스는 마이그레이션에)."""
    __tablename__ = "market_value"
    id: Mapped[int] = _id()
    series_code: Mapped[str] = mapped_column(String(20), nullable=False)
    obs_date: Mapped[date] = mapped_column(Date, nullable=False)
    value: Mapped[float] = mapped_column(Numeric(20, 6), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # accepted | held | superseded
    fetch_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("market_fetch.id"), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

