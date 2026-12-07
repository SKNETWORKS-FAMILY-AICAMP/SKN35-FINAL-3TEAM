"""Require a minimum security grade to access an agent."""

import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agent", sa.Column("min_grade", sa.Integer(), nullable=False, server_default=sa.text("1")))
    op.create_check_constraint("ck_agent_min_grade", "agent", "min_grade BETWEEN 1 AND 5")


def downgrade() -> None:
    op.drop_constraint("ck_agent_min_grade", "agent", type_="check")
    op.drop_column("agent", "min_grade")
