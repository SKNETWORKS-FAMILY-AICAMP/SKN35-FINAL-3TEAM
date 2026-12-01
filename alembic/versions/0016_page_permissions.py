"""Persist the grades allowed to see workspace pages and features."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workspace_permission",
        sa.Column("permission_key", sa.String(80), primary_key=True),
        sa.Column("grades", ARRAY(sa.SmallInteger), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("workspace_permission")
