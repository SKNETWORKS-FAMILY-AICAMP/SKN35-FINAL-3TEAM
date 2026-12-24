"""ORM 모델 — 표 구조의 단일 출처.

- 표는 alembic/ 마이그레이션이 만들고 바꾼다. CHECK·부분 유일 인덱스는 여기 적어 두면 autogenerate 가 옮긴다.
  트리거(감사 로그 추가만 허용, 퇴사자 메일 보관)는 자동 비교가 안 되어 마이그레이션에만 있다.
- 칸을 바꿀 땐: 이 파일 수정 → `alembic revision --autogenerate` → 만들어진 파일 확인.
- 대화 메시지·툴 호출·승인 대기 상태는 LangGraph 체크포인터 표에 있다 (여기서 관리하지 않음).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

from pgvector.sqlalchemy import HALFVEC
from sqlalchemy import (CHAR, BigInteger, Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, Identity, Index, Integer, LargeBinary,
                        Numeric, String, Text, TypeDecorator, text)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from core.renamed_tools import with_current_tools

EMBEDDING_DIM = 2048  # chunk.embedding 차원 — KURE-v3, halfvec(2048)
MAX_GRADE = 3  # 직원·문서 보안등급: 1 일반(사원부터) · 2 제한(대리부터) · 3 기밀(팀장)
LOCKED_GRADE = MAX_GRADE + 1  # 등급이 아니라 '공유 안 함' 표시. 직원은 가질 수 없어 아무에게도 열리지 않는다 (판단 전 첨부, 접속 정보 등)
GRADE_CHECK = f"security_grade BETWEEN 1 AND {MAX_GRADE}"
DOC_GRADE_CHECK = f"security_grade BETWEEN 1 AND {LOCKED_GRADE}"


class Base(DeclarativeBase):
    pass


class AgentSpecJSON(TypeDecorator):
    """에이전트 설정 (JSONB 그대로). 없앤 도구의 예전 ID 가 남아 있으면 읽고 쓸 때 지금 ID 로 바꾼다 (core/renamed_tools.py)."""
    impl = JSONB
    cache_ok = True

    def coerce_compared_value(self, op, value):  # spec["tools"] 처럼 안쪽을 꺼내는 질의는 JSONB 와 같게
        return self.impl.coerce_compared_value(op, value)

    def process_bind_param(self, value, dialect):
        return with_current_tools(value)

    def process_result_value(self, value, dialect):
        return with_current_tools(value)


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
    __table_args__ = (
        CheckConstraint(GRADE_CHECK, name="ck_users_security_grade"),
        CheckConstraint("failed_login_count >= 0", name="ck_users_failed_login_count"),
        Index("uq_users_external", "auth_provider", "external_id", unique=True,
              postgresql_where=text("external_id IS NOT NULL")),
    )
    id: Mapped[int] = _id()
    login_id: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    dept_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("dept.id"), nullable=False)
    position: Mapped[str | None] = mapped_column(String(50))
    security_grade: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))  # 1~MAX_GRADE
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
    __table_args__ = (CheckConstraint(GRADE_CHECK, name="ck_user_additional_dept_security_grade"),)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    dept_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("dept.id", ondelete="CASCADE"), primary_key=True)
    security_grade: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))


class UserRole(Base):
    __tablename__ = "user_role"
    __table_args__ = (CheckConstraint("role IN ('admin', 'dept_head', 'member')", name="ck_user_role_role"),)
    role: Mapped[str] = mapped_column(String(50), primary_key=True)  # admin | dept_head | member
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)


class LoginSession(Base):
    """[0007] 로그인 세션. 쿠키 토큰은 저장하지 않고 SHA-256 만 둔다."""
    __tablename__ = "login_session"
    __table_args__ = (CheckConstraint("expires_at > created_at", name="ck_login_session_expires"),)
    token_hash: Mapped[str] = mapped_column(CHAR(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = _now()
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    client_ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(300))


# ── 딥에이전트 ──────────────────────────────────────────
# 빌더에서 만드는 단위는 딥에이전트 하나다. agent 는 정체(주인·이름·공개 범위)와 편집 중인 초안을,
# agent_version 은 게시한 설정 스냅샷(AgentSpec 그대로)을 둔다. 채팅·워크플로는 게시한 버전만 쓴다.

class Agent(Base):
    __tablename__ = "agent"
    __table_args__ = (
        CheckConstraint("scope IN ('personal', 'dept', 'company')", name="ck_agent_scope"),
        CheckConstraint("status IN ('active', 'disabled')", name="ck_agent_status"),
        Index("uq_agent_default", "is_default", unique=True, postgresql_where=text("is_default")),  # 기본 에이전트는 하나
    )
    id: Mapped[int] = _id()
    owner_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    draft_spec: Mapped[dict] = mapped_column(AgentSpecJSON, nullable=False)  # 편집 중인 설정 (게시 전)
    scope: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'personal'"))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'active'"))
    disabled_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    # [0015] 홈에서 고르지 않고 바로 대화하는 기본 에이전트 (config/default_agent.yaml → db/seed_default_agent.py)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class AgentVersion(Base):
    """게시한 딥에이전트 설정. 고치지 않고 새 버전을 쌓는다. 워크플로 칸은 (agent_id, version_no) 로 가리킨다."""
    __tablename__ = "agent_version"
    __table_args__ = (Index("uq_agent_version", "agent_id", "version_no", unique=True),)
    id: Mapped[int] = _id()
    agent_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("agent.id", ondelete="CASCADE"), nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    spec: Mapped[dict] = mapped_column(AgentSpecJSON, nullable=False)  # 지시문·모델·툴·서브에이전트·미들웨어 선택
    note: Mapped[str | None] = mapped_column(String(200))
    published_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    published_at: Mapped[datetime] = _now()
    safeguard: Mapped[dict | None] = mapped_column(JSONB)  # [0011] 게시 때 지시문 판정 (core/safeguard.py). 없으면 판정 안 함


class DocumentCollection(Base):
    __tablename__ = "document_collection"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(Text)
    item_keys: Mapped[list[str]] = mapped_column(ARRAY(Text))
    updated_at: Mapped[datetime] = _now()


class UserMemory(Base):
    """사용자 기억. agent_id 가 비면 모든 에이전트가 읽는 공통 메모, 있으면 그 에이전트 전용 메모.
    직원이 대화에서 기억해 달라고 한 말을 서버가 저장하고(updated_via agent), 사용자는 내 기억 화면에서 보고 고치고 지운다."""
    __tablename__ = "user_memory"
    __table_args__ = (
        Index("uq_user_memory", "user_id", "agent_id", unique=True, postgresql_nulls_not_distinct=True),
        CheckConstraint("updated_via IN ('agent', 'user')", name="ck_user_memory_updated_via"),
    )
    id: Mapped[int] = _id()
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    agent_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("agent.id", ondelete="CASCADE"))
    content: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    updated_via: Mapped[str] = mapped_column(String(10), nullable=False, server_default=text("'agent'"))
    updated_at: Mapped[datetime] = _now()


class AgentTemplate(Base):
    """관리자가 만든 추천 템플릿. 사용자가 고르면 spec 을 복사해 자기 개인 초안으로 만든다."""
    __tablename__ = "agent_template"
    id: Mapped[int] = _id()
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    example: Mapped[str | None] = mapped_column(Text)  # '이렇게 써 보세요' 예시 요청
    spec: Mapped[dict] = mapped_column(AgentSpecJSON, nullable=False)  # 초안과 같은 모양 (서브에이전트는 기본 서브에이전트 id)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))  # 끄면 사용자 목록에서 빠진다
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = _now()
    category: Mapped[str | None] = mapped_column(String(50))
    department_id: Mapped[int | None] = mapped_column(ForeignKey("dept.id"))
    display_order: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    recommended: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    banner: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    usage_count: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))


class PasswordReset(Base):
    __tablename__ = "password_reset"
    token_hash: Mapped[str] = mapped_column(CHAR(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ScreenRole(Base):
    __tablename__ = "screen_role"
    name: Mapped[str] = mapped_column(String(50), primary_key=True)
    permissions: Mapped[dict] = mapped_column(JSONB, nullable=False)


class ScreenRoleAssignment(Base):
    __tablename__ = "screen_role_assignment"
    role: Mapped[str] = mapped_column(ForeignKey("screen_role.name", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)


class McpProbe(Base):
    __tablename__ = "mcp_probe"
    id: Mapped[int] = _id()
    server_name: Mapped[str] = mapped_column(String(50), index=True)
    status: Mapped[str] = mapped_column(String(20))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    checked_at: Mapped[datetime] = _now()


class AgentKnowledge(Base):
    """에이전트에 고정한 문서. 문서 검색 툴이 이 목록 안에서만 찾는다 (core/tools/db_docs.py 의 pinned_docs)."""
    __tablename__ = "agent_knowledge"
    agent_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("agent.id", ondelete="CASCADE"), primary_key=True)
    doc_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("doc.id", ondelete="CASCADE"), primary_key=True)


class AgentShareRequest(Base):
    __tablename__ = "agent_share_request"
    __table_args__ = (
        CheckConstraint("requested_scope IN ('dept', 'company')", name="ck_agent_share_scope"),
        CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="ck_agent_share_status"),
    )
    id: Mapped[int] = _id()
    agent_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("agent.id", ondelete="CASCADE"), nullable=False)
    requester_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    approver_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    version_no: Mapped[int | None] = mapped_column(Integer)  # 제출한 게시 버전
    dept_approved_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", name="fk_agent_share_dept_approved_by")
    )
    dept_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dept_approved_comment: Mapped[str | None] = mapped_column(Text)
    requested_scope: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'pending'"))
    comment: Mapped[str | None] = mapped_column(Text)
    requested_at: Mapped[datetime] = _now()
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    decision_comment: Mapped[str | None] = mapped_column(Text)
    safeguard: Mapped[dict | None] = mapped_column(JSONB)  # [0011] 제출한 버전의 지시문 판정 (승인자가 본다)


class AgentAssignment(Base):
    __tablename__ = "agent_assignment"
    agent_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("agent.id", ondelete="CASCADE"), primary_key=True)
    dept_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("dept.id", ondelete="CASCADE"), primary_key=True)
    assigned_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    assigned_at: Mapped[datetime] = _now()


# ── 워크플로 ────────────────────────────────────────────
# 딥에이전트를 잇는 바깥 그래프. graph JSON 의 칸은 딥에이전트(agent_id·version_no)·승인·조건 세 가지다.

class Workflow(Base):
    __tablename__ = "workflow"
    __table_args__ = (Index("idx_workflow_owner_updated", "owner_user_id", "updated_at"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    owner_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    draft_graph: Mapped[dict] = mapped_column(JSONB, nullable=False)  # 편집 중인 그래프 (게시 전)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class WorkflowRelease(Base):
    """게시한 워크플로 스냅샷. 실행은 게시본만 쓴다."""
    __tablename__ = "workflow_release"
    __table_args__ = (Index("uq_workflow_release", "workflow_id", "release_no", unique=True),)
    id: Mapped[int] = _id()
    workflow_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workflow.id", ondelete="CASCADE"),
                                                   nullable=False)
    release_no: Mapped[int] = mapped_column(Integer, nullable=False)
    graph: Mapped[dict] = mapped_column(JSONB, nullable=False)
    note: Mapped[str | None] = mapped_column(String(200))
    published_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    published_at: Mapped[datetime] = _now()


class WorkflowRun(Base):
    """워크플로 실행 한 번. 진행 상태 자체는 체크포인터(thread_id = id)에 있고, 여기는 목록·결과 요약용."""
    __tablename__ = "workflow_run"
    __table_args__ = (
        Index("idx_workflow_run_list", "workflow_id", "user_id", "started_at"),
        CheckConstraint("trigger IN ('manual', 'chat', 'schedule', 'mail', 'document', 'test')",
                        name="ck_workflow_run_trigger"),
        CheckConstraint("status IN ('queued', 'running', 'waiting', 'completed', 'failed', 'cancelled')",
                        name="ck_workflow_run_status"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    workflow_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workflow.id", ondelete="CASCADE"),
                                                   nullable=False)
    release_no: Mapped[int] = mapped_column(Integer, nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    trigger: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # waiting = 승인 대기로 멈춤
    inputs: Mapped[dict | None] = mapped_column(JSONB)
    output: Mapped[dict | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = _now()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    graph_snapshot: Mapped[dict | None] = mapped_column(JSONB)


class WorkflowShareRequest(Base):
    """워크플로 공유 요청. approved 인 줄이 지금 열려 있는 공유다: 받은 사람은 그때 승인된 버전(release_no)을 실행한다.
    만든 사람이 새 버전을 게시해도 다시 승인받기 전에는 바뀌지 않는다. 그만 공유하거나 새 승인으로 바뀌면 revoked."""
    __tablename__ = "workflow_share_request"
    __table_args__ = (
        CheckConstraint("requested_scope IN ('dept', 'company')", name="ck_workflow_share_scope"),
        CheckConstraint("status IN ('pending', 'approved', 'rejected', 'revoked')", name="ck_workflow_share_status"),
        Index("uq_workflow_share_pending", "workflow_id", unique=True, postgresql_where=text("status = 'pending'")),
        Index("uq_workflow_share_live", "workflow_id", unique=True, postgresql_where=text("status = 'approved'")),
    )
    id: Mapped[int] = _id()
    workflow_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workflow.id", ondelete="CASCADE"),
                                                   nullable=False)
    release_no: Mapped[int] = mapped_column(Integer, nullable=False)  # 제출한 게시 버전
    requester_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    approver_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    dept_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("dept.id"), nullable=False)  # 요청할 때 만든 사람의 부서
    requested_scope: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'pending'"))
    comment: Mapped[str | None] = mapped_column(Text)
    requested_at: Mapped[datetime] = _now()
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    decision_comment: Mapped[str | None] = mapped_column(Text)


class WorkflowTrigger(Base):
    __tablename__ = "workflow_trigger"
    workflow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflow.id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    configuration: Mapped[dict] = mapped_column(JSONB, nullable=False)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WorkflowEvent(Base):
    __tablename__ = "workflow_event"
    workflow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflow.id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), primary_key=True)
    event_id: Mapped[str] = mapped_column(String(150), primary_key=True)


# ── 대화 ────────────────────────────────────────────────
# 메시지·툴 호출은 LangGraph 체크포인터 표(checkpoints …)에 있다 (thread_id = chat_session.id).
# 여기는 대화 목록과 제목만 둔다.

class ChatSession(Base):
    __tablename__ = "chat_session"
    __table_args__ = (Index("idx_chat_session_user_updated", "user_id", "updated_at"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          server_default=text("gen_random_uuid()"))
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    agent_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("agent.id", ondelete="SET NULL"))
    agent_version_no: Mapped[int | None] = mapped_column(Integer)  # 대화를 시작할 때 쓴 게시 버전
    title: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()  # 메시지를 보낼 때 앱이 갱신
    agent_removed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


class ApprovalRequest(Base):
    """승인 대기함. 툴 승인(권한 미들웨어의 interrupt)과 워크플로 승인 칸이 모두 여기 쌓인다.
    (thread_id, interrupt_id) 로 멈춘 실행을 찾아 Command(resume=…) 로 이어 간다.
    kind=wait 는 워크플로 대기 칸이다: 사람이 결정하지 않고 due_at 이 지나면 서버가 이어 간다 (승인함에 보이지 않음)."""
    __tablename__ = "approval_request"
    __table_args__ = (
        Index("uq_approval_interrupt", "thread_id", "interrupt_id", unique=True),
        Index("idx_approval_pending", "approver_user_id", "status"),
        Index("idx_approval_due", "due_at", postgresql_where=text("status = 'pending' AND due_at IS NOT NULL")),
        CheckConstraint("kind IN ('tool', 'workflow_step', 'wait')", name="ck_approval_kind"),
        CheckConstraint("status IN ('pending', 'approved', 'rejected', 'timeout')", name="ck_approval_status"),
    )
    id: Mapped[int] = _id()
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    thread_id: Mapped[str] = mapped_column(String(100), nullable=False)  # chat_session.id 또는 workflow_run.id
    interrupt_id: Mapped[str] = mapped_column(String(100), nullable=False)
    requester_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    approver_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))  # 비우면 요청자 본인
    call_id: Mapped[str | None] = mapped_column(String(100))  # 툴 승인일 때
    tool_name: Mapped[str | None] = mapped_column(String(100))
    title: Mapped[str] = mapped_column(String(200), nullable=False)  # 화면에 보일 한 줄
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))  # interrupt 값
    reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'pending'"))
    created_at: Mapped[datetime] = _now()
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    resumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # 이 결정으로 실행을 이어 간 시각 (두 번 재개 방지)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # 이때까지 결정이 없으면 timeout (대기 칸은 이때 이어 감)


# ── 권한·감사 ───────────────────────────────────────────

class PolicyRule(Base):
    """ABAC 규칙 (permission/checker.py). priority 가 작은 것부터 보고 처음 맞는 규칙이 이긴다."""
    __tablename__ = "policy_rule"
    __table_args__ = (
        CheckConstraint("decision IN ('allow', 'deny', 'ask')", name="ck_policy_rule_decision"),
        CheckConstraint("decision = 'allow' OR coalesce(reason, '') <> ''", name="ck_policy_rule_reason"),
    )
    policy_rule_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    priority: Mapped[int] = mapped_column(Integer, nullable=False)
    tool: Mapped[str] = mapped_column(String(100), nullable=False)
    decision: Mapped[str] = mapped_column(String(10), nullable=False)  # allow | deny | ask
    roles: Mapped[list[str]] = mapped_column(ARRAY(String(50)), nullable=False, server_default=text("'{}'"))  # 비면 모든 사용자
    conditions: Mapped[list | None] = mapped_column(JSONB)  # [{attr, op, value | value_from}, …] 모두 참이어야 맞음
    reason: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    mode: Mapped[str] = mapped_column(String(10), server_default=text("'enforce'"))


class AuditLog(Base):
    """추가만 된다. 고치거나 지우려 하면 DB 트리거가 거부한다 (첫 마이그레이션)."""
    __tablename__ = "audit_log"
    id: Mapped[int] = _id()
    event_type: Mapped[str] = mapped_column(String(30), nullable=False, server_default=text("'tool_call'"))
    call_id: Mapped[str | None] = mapped_column(String(100))  # 외래키 없음 (대화를 지워도 남게)
    session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    agent_id: Mapped[int | None] = mapped_column(BigInteger)
    tool_name: Mapped[str | None] = mapped_column(String(100))
    arguments: Mapped[dict | None] = mapped_column(JSONB)
    principal_snapshot: Mapped[dict | None] = mapped_column(JSONB)
    context: Mapped[dict | None] = mapped_column(JSONB)  # 판정에 쓴 맥락 (툴 효과·문서 라벨·받는 사람 …)
    decision: Mapped[str | None] = mapped_column(String(10))
    reason: Mapped[str | None] = mapped_column(Text)
    rule_id: Mapped[str | None] = mapped_column(String(100))  # 외래키 없음 (규칙을 지워도 기록은 남게)
    approval: Mapped[str | None] = mapped_column(String(20))
    executed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    tool_ok: Mapped[bool | None] = mapped_column(Boolean)
    target_type: Mapped[str | None] = mapped_column(String(30))
    target_id: Mapped[int | None] = mapped_column(BigInteger)
    ts: Mapped[datetime] = _now()
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))  # 어느 실행에서 나온 판정인지


class ModelUsage(Base):
    """모델 사용량. 실행 한 구간(시작~끝, 또는 승인으로 멈춘 데까지) × 부른 모델마다 한 줄 (app/services/model_usage.py).
    한 구간의 줄들은 run_id 가 같고 kind~elapsed_ms 가 같다. 실행 수·걸린 시간은 run_id 로 묶어서 센다.
    사람·부서·에이전트는 외래키가 아니다: 에이전트를 지우거나 부서를 옮겨도 그때의 사용량으로 남는다."""
    __tablename__ = "model_usage"
    __table_args__ = (
        CheckConstraint("kind IN ('chat', 'test', 'workflow', 'draft', 'share_check', 'icon')",
                        name="ck_model_usage_kind"),
        CheckConstraint("status IN ('completed', 'waiting', 'failed', 'cancelled')", name="ck_model_usage_status"),
        Index("idx_model_usage_ts", "ts"),
    )
    id: Mapped[int] = _id()
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    thread_id: Mapped[str | None] = mapped_column(String(100))  # chat_session.id 또는 workflow_run.id
    user_id: Mapped[int | None] = mapped_column(BigInteger)
    dept_id: Mapped[int | None] = mapped_column(BigInteger)
    agent_id: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    failure_kind: Mapped[str | None] = mapped_column(String(30))  # core/usage.py 의 실패 종류
    failure_type: Mapped[str | None] = mapped_column(String(100))  # 오류 클래스 이름
    elapsed_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)  # 사람이 기다린 시간 (승인 대기는 빼고)
    model_id: Mapped[str | None] = mapped_column(String(50))  # models.yaml 키. 모델을 부르지 않은 실행은 비어 있다
    model_name: Mapped[str | None] = mapped_column(String(200))  # 그때 실제로 부른 모델 이름
    calls: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    failed_calls: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    input_tokens: Mapped[int | None] = mapped_column(BigInteger)  # 비어 있으면 모델 서버가 알려 주지 않은 것
    cached_input_tokens: Mapped[int | None] = mapped_column(BigInteger)  # input_tokens 가운데 캐시에서 읽은 것
    output_tokens: Mapped[int | None] = mapped_column(BigInteger)
    model_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))  # 모델을 부른 시간의 합
    ts: Mapped[datetime] = _now()


# ── 문서 (사내 지식) ────────────────────────────────────

class Doc(Base):
    __tablename__ = "doc"
    __table_args__ = (
        CheckConstraint(DOC_GRADE_CHECK, name="ck_doc_security_grade"),
        CheckConstraint("scope IN ('dept', 'company', 'personal')", name="ck_doc_scope"),
    )
    id: Mapped[int] = _id()
    owner_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    owner_dept_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("dept.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(30), nullable=False)  # 내규 | 매뉴얼 | 상품 | 법령 | 공문
    scope: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'company'"))  # dept | company | personal(내 문서·채팅 첨부) [0012] job 뺌
    security_grade: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'active'"))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime] = _now()  # [0008] 채팅 첨부는 여기서 30일이 지나면 지운다 (누가 쓰든 갱신)


class DocVersion(Base):
    __tablename__ = "doc_version"
    __table_args__ = (
        Index("uq_doc_version_current", "doc_id", unique=True, postgresql_where=text("is_current")),
        Index("uq_doc_version_sha256", "doc_id", "sha256", unique=True),
    )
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
    safeguard: Mapped[dict | None] = mapped_column(JSONB)  # [0011] 적재 때 지시문 판정 요약 (판정·걸림·못 한 조각 수)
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
    __table_args__ = (
        CheckConstraint(DOC_GRADE_CHECK, name="ck_chunk_security_grade"),
        CheckConstraint("scope IN ('dept', 'company', 'personal')", name="ck_chunk_scope"),
    )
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
    flagged: Mapped[str | None] = mapped_column(String(10))  # [0011] 적재 때 지시문 판정에 걸린 분류 (A1·A2). 검색에서 뺀다


class IngestJob(Base):
    """[0004] 파싱·청킹·임베딩 작업. API 는 줄만 넣고 app/ingest_worker.py 가 별도 프로세스에서 처리한다."""
    __tablename__ = "ingest_job"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'done', 'failed')", name="ck_ingest_job_status"),
        Index("idx_ingest_job_queue", "status", "priority", "id"),
    )
    id: Mapped[int] = _id()
    doc_version_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("doc_version.id", ondelete="CASCADE"),
                                                nullable=False, unique=True)
    priority: Mapped[int] = mapped_column(Integer, nullable=False)  # 작을수록 먼저. 0 = 채팅 첨부, 10 = 사내 문서
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'queued'"))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    pages: Mapped[int | None] = mapped_column(Integer)
    missing_pages: Mapped[list[int] | None] = mapped_column(ARRAY(Integer))  # 끝까지 못 읽은 쪽
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # 처리 중이라는 신호. 끊기면 다른 워커가 이어받는다
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DocShare(Base):
    """[0004] 채팅 첨부 공유. AI 는 등급만 판단하고(ai_grade) 여는지는 코드 규칙이 정한다. 부서장이 보고 취소할 수 있다."""
    __tablename__ = "doc_share"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'active', 'denied', 'revoked')", name="ck_doc_share_status"),
        CheckConstraint("num_nonnulls(target_user_id, target_dept_id) = 1", name="ck_doc_share_target"),
        CheckConstraint(f"ai_grade BETWEEN 1 AND {LOCKED_GRADE}", name="ck_doc_share_ai_grade"),
        Index("uq_doc_share_user", "doc_id", "target_user_id", unique=True,
              postgresql_where=text("status IN ('pending', 'active')")),
        Index("uq_doc_share_dept", "doc_id", "target_dept_id", unique=True,
              postgresql_where=text("status IN ('pending', 'active')")),
    )
    id: Mapped[int] = _id()
    doc_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("doc.id", ondelete="CASCADE"), nullable=False)
    requested_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    target_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    target_dept_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("dept.id"))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'pending'"))
    ai_grade: Mapped[int | None] = mapped_column(Integer)
    has_customer_info: Mapped[bool | None] = mapped_column(Boolean)
    reason: Mapped[str | None] = mapped_column(Text)  # 판단 이유 (화면에 보임)
    created_at: Mapped[datetime] = _now()
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoke_reason: Mapped[str | None] = mapped_column(Text)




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
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))  # RunContext.run_id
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


class ScheduledAction(Base):
    """예약 알림·메일 작업. 외부 발송은 중복 방지를 위해 최대 한 번만 시도한다."""
    __tablename__ = "scheduled_action"
    __table_args__ = (
        CheckConstraint("kind IN ('notification', 'mail')", name="ck_scheduled_action_kind"),
        CheckConstraint("trigger IN ('time', 'run_complete')", name="ck_scheduled_action_trigger"),
        CheckConstraint("status IN ('scheduled', 'awaiting_run', 'sending', 'sent', 'failed', 'cancelled', 'unknown')",
                        name="ck_scheduled_action_status"),
        Index("idx_scheduled_action_due", "due_at", postgresql_where=text("status = 'scheduled'")),
        Index("idx_scheduled_action_owner", "user_id", "created_at"),
        Index("idx_scheduled_action_run", "thread_id", postgresql_where=text("thread_id IS NOT NULL")),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    trigger: Mapped[str] = mapped_column(String(20), nullable=False)
    thread_id: Mapped[str | None] = mapped_column(String(100))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'scheduled'"))
    result: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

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
    __table_args__ = (CheckConstraint("kind IN ('maturity_alert', 'notice_result', 'workflow', 'agent_reminder', 'share_request', 'share_result')",
                                      name="ck_notification_kind"),)
    id: Mapped[int] = _id()
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)  # maturity_alert | notice_result | workflow | agent_reminder | share_request | share_result
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    body_dropped: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    has_customer_info: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True),
                                                         ForeignKey("chat_session.id", ondelete="SET NULL"))
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))  # RunContext.run_id
    created_at: Mapped[datetime] = _now()
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CustomerNotice(Base):
    """고객 안내 메일 발송 기록 (UC-05). 같은 대출·만기일의 sending·sent 는 한 건 (부분 유일 인덱스는 마이그레이션에)."""
    __tablename__ = "customer_notice"
    __table_args__ = (
        CheckConstraint("status IN ('sending', 'sent', 'failed', 'rejected')", name="ck_customer_notice_status"),
        Index("ux_customer_notice_once", "loan_id", "maturity_date", unique=True,
              postgresql_where=text("status IN ('sending', 'sent')")),
        Index("ix_customer_notice_user", "user_id", text("created_at DESC")),
    )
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
    __table_args__ = (
        CheckConstraint("source IN ('live', 'replay')", name="ck_market_fetch_source"),
        CheckConstraint("status IN ('loading', 'loaded', 'rejected', 'error')", name="ck_market_fetch_status"),
    )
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
    __table_args__ = (
        CheckConstraint("status IN ('accepted', 'held', 'superseded')", name="ck_market_value_status"),
        Index("ux_market_value_accepted", "series_code", "obs_date", unique=True,
              postgresql_where=text("status = 'accepted'")),
    )
    id: Mapped[int] = _id()
    series_code: Mapped[str] = mapped_column(String(20), nullable=False)
    obs_date: Mapped[date] = mapped_column(Date, nullable=False)
    value: Mapped[float] = mapped_column(Numeric(20, 6), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # accepted | held | superseded
    fetch_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("market_fetch.id"), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))



# ── 관리자 설정 ─────────────────────────────────────────



class McpServerRow(Base):
    """관리자가 등록한 MCP 서버와 그 도구 목록. 주소·토큰은 저장하지 않는다 (운영자가 정한 환경변수).
    builtin 은 코드가 있는 서버(gmail·drive·market): tools.yaml 의 url_env 를 쓰고 켜기·도구별 켜기만 바꾼다.
    나머지는 ARGUS_MCP_PROFILES 의 프로필로 붙는 범용 서버: 도구 이름은 '서버id__도구', 효과는 관리자가 고친다."""
    __tablename__ = "mcp_server"
    __table_args__ = (CheckConstraint("status IN ('connected', 'unreachable', 'unconfigured', 'disabled', 'error')",
                                      name="ck_mcp_server_status"),
                      CheckConstraint(f"max_doc_grade BETWEEN 1 AND {MAX_GRADE}", name="ck_mcp_server_max_doc_grade"))
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    label: Mapped[str] = mapped_column(String(100), nullable=False)
    profile: Mapped[str | None] = mapped_column(String(50))  # builtin 은 비운다
    builtin: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    # 반출 검사 (core/middleware/egress.py): 회사 밖 서버인지, 보낼 수 있는 최고 문서 등급 (비우면 문서를 읽은 실행에서는 못 씀)
    external: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    max_doc_grade: Mapped[int | None] = mapped_column(Integer)
    tool_settings: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))  # 도구 id → {effect, enabled, display_name, summary}
    tools: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))  # 마지막으로 받은 도구 목록
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'disabled'"))
    error: Mapped[str | None] = mapped_column(Text)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = _now()
