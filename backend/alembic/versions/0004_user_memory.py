"""user memory

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-14 23:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0004'
down_revision: Union[str, Sequence[str], None] = '0003'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'user_memory',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column('user_id', sa.BigInteger(), nullable=False),
        sa.Column('agent_id', sa.BigInteger(), nullable=True),
        sa.Column('content', sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column('updated_via', sa.String(length=10), server_default=sa.text("'agent'"), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("updated_via IN ('agent', 'user')", name='ck_user_memory_updated_via'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['agent_id'], ['agent.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    # 공통 메모(agent_id 없음)도 사용자당 하나만
    op.create_index('uq_user_memory', 'user_memory', ['user_id', 'agent_id'], unique=True,
                    postgresql_nulls_not_distinct=True)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('uq_user_memory', table_name='user_memory')
    op.drop_table('user_memory')
