"""기본 에이전트 표시: 홈에서 고르지 않고 바로 대화하는 에이전트 (하나만)"""

from alembic import op
import sqlalchemy as sa

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agent", sa.Column("is_default", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.create_index("uq_agent_default", "agent", ["is_default"], unique=True, postgresql_where=sa.text("is_default"))


def downgrade() -> None:
    op.drop_index("uq_agent_default", table_name="agent")
    op.drop_column("agent", "is_default")
