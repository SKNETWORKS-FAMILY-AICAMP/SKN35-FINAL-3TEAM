"""Store an administrator's minimum grade and enabled state for each tool."""

import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tool_access",
        sa.Column("name", sa.String(100), primary_key=True),
        sa.Column("min_grade", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.CheckConstraint("min_grade BETWEEN 1 AND 5", name="ck_tool_access_min_grade"),
    )


def downgrade() -> None:
    op.drop_table("tool_access")
