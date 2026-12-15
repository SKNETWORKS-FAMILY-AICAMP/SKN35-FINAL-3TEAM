"""Persist the backend settings used by the user and admin screens."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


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
    op.create_table("mcp_registration", sa.Column("name", sa.String(50), primary_key=True),
                    sa.Column("profile", sa.String(50), nullable=False),
                    sa.Column("registered_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False))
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


def downgrade():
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
    op.drop_table("mcp_registration")
    op.drop_table("password_reset")
    with op.batch_alter_table("agent_template") as batch:
        batch.drop_constraint("fk_template_dept", type_="foreignkey")
        for name in ("category", "department_id", "display_order", "recommended", "banner", "usage_count"):
            batch.drop_column(name)
