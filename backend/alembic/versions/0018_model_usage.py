"""model usage per run"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "model_usage",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("thread_id", sa.String(100)),
        sa.Column("user_id", sa.BigInteger()),
        sa.Column("dept_id", sa.BigInteger()),
        sa.Column("agent_id", sa.BigInteger()),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("failure_kind", sa.String(30)),
        sa.Column("failure_type", sa.String(100)),
        sa.Column("elapsed_ms", sa.BigInteger(), nullable=False),
        sa.Column("model_id", sa.String(50)),
        sa.Column("model_name", sa.String(200)),
        sa.Column("calls", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("failed_calls", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("input_tokens", sa.BigInteger()),
        sa.Column("cached_input_tokens", sa.BigInteger()),
        sa.Column("output_tokens", sa.BigInteger()),
        sa.Column("model_ms", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("kind IN ('chat', 'test', 'workflow', 'draft', 'share_check', 'icon')",
                           name="ck_model_usage_kind"),
        sa.CheckConstraint("status IN ('completed', 'waiting', 'failed', 'cancelled')", name="ck_model_usage_status"),
    )
    op.create_index("idx_model_usage_ts", "model_usage", ["ts"])


def downgrade() -> None:
    op.drop_table("model_usage")
