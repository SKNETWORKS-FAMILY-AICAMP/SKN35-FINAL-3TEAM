"""Link a personal agent to a developer-mode workflow (chat runs the workflow)."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 워크플로를 지우면 에이전트 연결만 끊는다 (대화 기록은 남는다). 워크플로 하나에 에이전트 하나
    op.add_column("agent", sa.Column("workflow_id", UUID(as_uuid=True),
                                     sa.ForeignKey("private_workflow.id", ondelete="SET NULL"), nullable=True))
    op.create_index("uq_agent_workflow", "agent", ["workflow_id"], unique=True,
                    postgresql_where=sa.text("workflow_id IS NOT NULL"))


def downgrade() -> None:
    op.drop_index("uq_agent_workflow", table_name="agent")
    op.drop_column("agent", "workflow_id")
