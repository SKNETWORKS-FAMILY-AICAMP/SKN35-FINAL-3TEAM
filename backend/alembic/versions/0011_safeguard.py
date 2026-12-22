"""Kanana Safeguard 판정 결과 (core/safeguard.py): 게시 버전·공유 요청의 지시문 판정, 적재 때 청크 판정."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 판정하지 않았으면 비워 둔다 (판정 서버가 꺼져 있거나 이 기능 전에 만든 것)
    op.add_column("agent_version", sa.Column("safeguard", JSONB()))
    op.add_column("agent_share_request", sa.Column("safeguard", JSONB()))
    op.add_column("doc_version", sa.Column("safeguard", JSONB()))
    op.add_column("chunk", sa.Column("flagged", sa.String(10)))


def downgrade() -> None:
    op.drop_column("chunk", "flagged")
    op.drop_column("doc_version", "safeguard")
    op.drop_column("agent_share_request", "safeguard")
    op.drop_column("agent_version", "safeguard")
