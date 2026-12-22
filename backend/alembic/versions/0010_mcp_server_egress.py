"""MCP 서버마다 외부 여부·보낼 수 있는 최고 문서 등급 (core/middleware/egress.py 의 반출 검사)."""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 모르는 서버는 외부로 본다. 기본 서버(builtin)는 서버가 뜰 때 tools.yaml 값으로 맞춘다.
    op.add_column("mcp_server", sa.Column("external", sa.Boolean(), nullable=False, server_default=sa.text("true")))
    op.add_column("mcp_server", sa.Column("max_doc_grade", sa.Integer()))
    op.create_check_constraint("ck_mcp_server_max_doc_grade", "mcp_server", "max_doc_grade BETWEEN 1 AND 5")


def downgrade() -> None:
    op.drop_constraint("ck_mcp_server_max_doc_grade", "mcp_server")
    op.drop_column("mcp_server", "max_doc_grade")
    op.drop_column("mcp_server", "external")
