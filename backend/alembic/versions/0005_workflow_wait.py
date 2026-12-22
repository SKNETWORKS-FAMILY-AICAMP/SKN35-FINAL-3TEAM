"""workflow wait and approval due time

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-15 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0005'
down_revision: Union[str, Sequence[str], None] = '0004'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('approval_request', sa.Column('due_at', sa.DateTime(timezone=True), nullable=True))
    op.create_index('idx_approval_due', 'approval_request', ['due_at'], unique=False,
                    postgresql_where=sa.text("status = 'pending' AND due_at IS NOT NULL"))
    op.drop_constraint('ck_approval_kind', 'approval_request', type_='check')
    op.create_check_constraint('ck_approval_kind', 'approval_request', "kind IN ('tool', 'workflow_step', 'wait')")
    op.drop_constraint('ck_notification_kind', 'notification', type_='check')
    op.create_check_constraint('ck_notification_kind', 'notification',
                               "kind IN ('maturity_alert', 'notice_result', 'workflow')")


def downgrade() -> None:
    op.execute("DELETE FROM notification WHERE kind = 'workflow'")
    op.drop_constraint('ck_notification_kind', 'notification', type_='check')
    op.create_check_constraint('ck_notification_kind', 'notification', "kind IN ('maturity_alert', 'notice_result')")
    op.execute("DELETE FROM approval_request WHERE kind = 'wait'")
    op.drop_constraint('ck_approval_kind', 'approval_request', type_='check')
    op.create_check_constraint('ck_approval_kind', 'approval_request', "kind IN ('tool', 'workflow_step')")
    op.drop_index('idx_approval_due', table_name='approval_request',
                  postgresql_where=sa.text("status = 'pending' AND due_at IS NOT NULL"))
    op.drop_column('approval_request', 'due_at')
