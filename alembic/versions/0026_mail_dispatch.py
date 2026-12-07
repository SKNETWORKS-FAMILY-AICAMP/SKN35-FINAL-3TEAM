"""메일 발송 요청 키 (routers/mail.py "메일로 보내기"). 같은 요청 키로 두 번 발송하지 않게 막는다.

예전에는 data/mail_dispatches.sqlite3 에만 있었다. STORE=db 면 이 표를 쓴다 (services/mail_dispatches.py DbMailDispatchStore).
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "mail_dispatch",
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("request_key", sa.String(100), primary_key=True),
        sa.Column("fingerprint", sa.CHAR(64), nullable=False),
        sa.Column("result", JSONB()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
    )


def downgrade() -> None:
    op.drop_table("mail_dispatch")
