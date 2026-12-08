"""사내 문서 원본·파싱본을 DB 에 둔다 (doc_file).

예전에는 원본(HWP 등)과 파싱 JSON 이 등록한 사람 컴퓨터의 STORAGE_ROOT 에만 있어서, 같은 DB 를 쓰는 다른 팀원은
원문 보기·원본 받기를 할 수 없었다. 버전마다 원본(original)과 파싱본(parsed, 파서 결과 JSON)을 한 줄씩 둔다.
doc_version.storage_path·parsed_path 는 그대로 둔다 (디스크에 있으면 계속 쓴다).
"""

import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "doc_file",
        sa.Column("doc_version_id", sa.BigInteger(), sa.ForeignKey("doc_version.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("kind", sa.String(10), primary_key=True),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("mime_type", sa.String(100), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.CHAR(64), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("kind IN ('original', 'parsed')", name="ck_doc_file_kind"),
    )


def downgrade() -> None:
    op.drop_table("doc_file")
