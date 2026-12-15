"""chat attachments: personal scope, ingest queue, sharing

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-15 15:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '0004'
down_revision: Union[str, Sequence[str], None] = '0003'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OPEN_SHARE = sa.text("status IN ('pending', 'active')")


def _scopes(values: str) -> None:
    for table in ('doc', 'chunk'):
        op.drop_constraint(f'ck_{table}_scope', table, type_='check')
        op.create_check_constraint(f'ck_{table}_scope', table, f"scope IN ({values})")


def upgrade() -> None:
    """Upgrade schema."""
    _scopes("'dept', 'company', 'job', 'personal'")
    op.add_column('doc', sa.Column('last_used_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False))
    op.create_table(
        'ingest_job',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column('doc_version_id', sa.BigInteger(), nullable=False),
        sa.Column('priority', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), server_default=sa.text("'queued'"), nullable=False),
        sa.Column('attempts', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.Column('pages', sa.Integer(), nullable=True),
        sa.Column('missing_pages', postgresql.ARRAY(sa.Integer()), nullable=True),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('heartbeat_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('queued', 'running', 'done', 'failed')", name='ck_ingest_job_status'),
        sa.ForeignKeyConstraint(['doc_version_id'], ['doc_version.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('doc_version_id'),
    )
    op.create_index('idx_ingest_job_queue', 'ingest_job', ['status', 'priority', 'id'], unique=False)
    op.create_table(
        'doc_share',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column('doc_id', sa.BigInteger(), nullable=False),
        sa.Column('requested_by', sa.BigInteger(), nullable=False),
        sa.Column('target_user_id', sa.BigInteger(), nullable=True),
        sa.Column('target_dept_id', sa.BigInteger(), nullable=True),
        sa.Column('status', sa.String(length=20), server_default=sa.text("'pending'"), nullable=False),
        sa.Column('ai_grade', sa.Integer(), nullable=True),
        sa.Column('has_customer_info', sa.Boolean(), nullable=True),
        sa.Column('reason', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revoked_by', sa.BigInteger(), nullable=True),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revoke_reason', sa.Text(), nullable=True),
        sa.CheckConstraint("status IN ('pending', 'active', 'denied', 'revoked')", name='ck_doc_share_status'),
        sa.CheckConstraint('num_nonnulls(target_user_id, target_dept_id) = 1', name='ck_doc_share_target'),
        sa.CheckConstraint('ai_grade BETWEEN 1 AND 5', name='ck_doc_share_ai_grade'),
        sa.ForeignKeyConstraint(['doc_id'], ['doc.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['requested_by'], ['users.id']),
        sa.ForeignKeyConstraint(['target_user_id'], ['users.id']),
        sa.ForeignKeyConstraint(['target_dept_id'], ['dept.id']),
        sa.ForeignKeyConstraint(['revoked_by'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('uq_doc_share_user', 'doc_share', ['doc_id', 'target_user_id'], unique=True, postgresql_where=OPEN_SHARE)
    op.create_index('uq_doc_share_dept', 'doc_share', ['doc_id', 'target_dept_id'], unique=True, postgresql_where=OPEN_SHARE)


def downgrade() -> None:
    """Downgrade schema. 개인 범위가 없던 때로 돌아가므로 채팅 첨부는 지운다."""
    op.drop_table('doc_share')
    op.drop_table('ingest_job')
    op.execute("DELETE FROM doc WHERE scope = 'personal'")
    op.drop_column('doc', 'last_used_at')
    _scopes("'dept', 'company', 'job'")
