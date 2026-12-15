"""dy 브랜치 화면 작업(0004_screen_operations)을 son 뒤에 합친 것.

- dy: 정책 규칙 mode, 템플릿 분류·노출 열, 비밀번호 재설정, 역할별 화면 권한(screen_role), MCP 연결 기록(mcp_probe),
  워크플로 대기열·시험 실행·트리거·이벤트.
- 화면 권한은 역할별 screen_role 로 하나만 둔다: 등급별 page_permission 을 지운다.
- MCP 서버는 mcp_server 하나로: 주소·토큰 칸을 빼고 운영자가 정한 프로필(ARGUS_MCP_PROFILES)을 고른다.
  주소로 붙던 범용 서버 줄은 지운다 (프로필로 다시 등록). 기본 서버(gmail·drive·market)는 그대로.

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

MCP_STATUS = "status IN ('connected', 'unreachable', 'unconfigured', 'disabled', 'error')"


def upgrade():
    op.add_column("policy_rule", sa.Column("mode", sa.String(10), server_default="enforce", nullable=False))
    with op.batch_alter_table("agent_template") as batch:
        batch.add_column(sa.Column("category", sa.String(50)))
        batch.add_column(sa.Column("department_id", sa.BigInteger(), sa.ForeignKey("dept.id", name="fk_template_dept")))
        batch.add_column(sa.Column("display_order", sa.Integer(), server_default="0", nullable=False))
        batch.add_column(sa.Column("recommended", sa.Boolean(), server_default=sa.false(), nullable=False))
        batch.add_column(sa.Column("banner", sa.Boolean(), server_default=sa.false(), nullable=False))
        batch.add_column(sa.Column("usage_count", sa.BigInteger(), server_default="0", nullable=False))
    op.create_table("password_reset",
                    sa.Column("token_hash", sa.CHAR(64), primary_key=True),
                    sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
                    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_password_reset_user_id", "password_reset", ["user_id"])
    op.create_table("screen_role", sa.Column("name", sa.String(50), primary_key=True),
                    sa.Column("permissions", JSONB, nullable=False))
    op.create_table("screen_role_assignment",
                    sa.Column("role", sa.String(50), sa.ForeignKey("screen_role.name", ondelete="CASCADE"),
                              primary_key=True),
                    sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="CASCADE"),
                              primary_key=True))
    op.create_table("mcp_probe", sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
                    sa.Column("server_name", sa.String(50), nullable=False),
                    sa.Column("status", sa.String(20), nullable=False),
                    sa.Column("latency_ms", sa.Integer()),
                    sa.Column("checked_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    op.create_index("ix_mcp_probe_server_name", "mcp_probe", ["server_name"])
    op.add_column("workflow_run", sa.Column("graph_snapshot", JSONB))
    op.drop_constraint("ck_workflow_run_status", "workflow_run", type_="check")
    op.create_check_constraint("ck_workflow_run_status", "workflow_run",
                               "status IN ('queued','running','waiting','completed','failed','cancelled')")
    op.drop_constraint("ck_workflow_run_trigger", "workflow_run", type_="check")
    op.create_check_constraint("ck_workflow_run_trigger", "workflow_run",
                               "trigger IN ('manual','chat','schedule','mail','document','test')")
    op.create_table("workflow_trigger",
                    sa.Column("workflow_id", UUID(), sa.ForeignKey("workflow.id", ondelete="CASCADE"), primary_key=True),
                    sa.Column("kind", sa.String(20), primary_key=True),
                    sa.Column("enabled", sa.Boolean(), nullable=False),
                    sa.Column("configuration", JSONB, nullable=False),
                    sa.Column("next_run_at", sa.DateTime(timezone=True)))
    op.create_table("workflow_event",
                    sa.Column("workflow_id", UUID(), sa.ForeignKey("workflow.id", ondelete="CASCADE"), primary_key=True),
                    sa.Column("kind", sa.String(20), primary_key=True),
                    sa.Column("event_id", sa.String(150), primary_key=True))

    op.drop_table("page_permission")
    op.execute("DELETE FROM mcp_server WHERE NOT builtin")
    op.drop_constraint("ck_mcp_server_status", "mcp_server", type_="check")
    op.execute("UPDATE mcp_server SET status = 'unreachable' WHERE status = 'error'")
    op.create_check_constraint("ck_mcp_server_status", "mcp_server", MCP_STATUS)
    op.drop_column("mcp_server", "url")
    op.drop_column("mcp_server", "token_env")
    op.add_column("mcp_server", sa.Column("profile", sa.String(50)))
    op.add_column("mcp_server", sa.Column("latency_ms", sa.Integer()))


def downgrade():
    op.drop_column("mcp_server", "latency_ms")
    op.drop_column("mcp_server", "profile")
    op.add_column("mcp_server", sa.Column("token_env", sa.String(100)))
    op.add_column("mcp_server", sa.Column("url", sa.String(500)))
    op.execute("DELETE FROM mcp_server WHERE NOT builtin")
    op.drop_constraint("ck_mcp_server_status", "mcp_server", type_="check")
    op.execute("UPDATE mcp_server SET status = 'error' WHERE status IN ('unreachable', 'unconfigured')")
    op.create_check_constraint("ck_mcp_server_status", "mcp_server", "status IN ('connected', 'error', 'disabled')")
    op.create_table(
        "page_permission",
        sa.Column("key", sa.String(60), primary_key=True),
        sa.Column("grades", postgresql.ARRAY(sa.Integer()), nullable=False),
        sa.Column("updated_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.drop_column("policy_rule", "mode")
    op.drop_table("workflow_event")
    op.drop_table("workflow_trigger")
    op.drop_constraint("ck_workflow_run_status", "workflow_run", type_="check")
    op.execute("UPDATE workflow_run SET status = 'cancelled' WHERE status = 'queued'")
    op.create_check_constraint("ck_workflow_run_status", "workflow_run",
                               "status IN ('running','waiting','completed','failed','cancelled')")
    op.drop_constraint("ck_workflow_run_trigger", "workflow_run", type_="check")
    op.execute("UPDATE workflow_run SET trigger = 'manual' WHERE trigger IN ('mail','document','test')")
    op.create_check_constraint("ck_workflow_run_trigger", "workflow_run", "trigger IN ('manual','chat','schedule')")
    op.drop_column("workflow_run", "graph_snapshot")
    op.drop_table("screen_role_assignment")
    op.drop_table("screen_role")
    op.drop_table("mcp_probe")
    op.drop_table("password_reset")
    with op.batch_alter_table("agent_template") as batch:
        batch.drop_constraint("fk_template_dept", type_="foreignkey")
        for name in ("category", "department_id", "display_order", "recommended", "banner", "usage_count"):
            batch.drop_column(name)
