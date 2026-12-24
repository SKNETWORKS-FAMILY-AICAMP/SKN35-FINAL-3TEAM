"""워크플로 공유 요청 표. 새 표 하나만 더하므로 예전 코드도 그대로 돈다.

에이전트 공유 표(agent_share_request)를 같이 쓰지 않는다: agent_id 가 비면 예전 코드의 공유 화면이 깨진다.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workflow_share_request",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("workflow_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("workflow.id", ondelete="CASCADE"), nullable=False),
        sa.Column("release_no", sa.Integer(), nullable=False),
        sa.Column("requester_id", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("approver_id", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("dept_id", sa.BigInteger(), sa.ForeignKey("dept.id"), nullable=False),
        sa.Column("requested_scope", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("comment", sa.Text()),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.Column("decided_by", sa.BigInteger(), sa.ForeignKey("users.id")),
        sa.Column("decision_comment", sa.Text()),
        sa.CheckConstraint("requested_scope IN ('dept', 'company')", name="ck_workflow_share_scope"),
        sa.CheckConstraint("status IN ('pending', 'approved', 'rejected', 'revoked')", name="ck_workflow_share_status"),
    )
    op.create_index("uq_workflow_share_pending", "workflow_share_request", ["workflow_id"], unique=True,
                    postgresql_where=sa.text("status = 'pending'"))
    op.create_index("uq_workflow_share_live", "workflow_share_request", ["workflow_id"], unique=True,
                    postgresql_where=sa.text("status = 'approved'"))


def downgrade() -> None:
    op.drop_table("workflow_share_request")
