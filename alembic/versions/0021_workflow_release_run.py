"""Workflow releases (draft vs published) and run history."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 게시 스냅샷. 되돌리기도 새 release 로 남는다 (지우거나 고치지 않는다)
    op.create_table(
        "private_workflow_release",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), primary_key=True),
        sa.Column("workflow_id", UUID(as_uuid=True), sa.ForeignKey("private_workflow.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("release_no", sa.Integer, nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("graph", JSONB, nullable=False),
        sa.Column("note", sa.String(200)),
        sa.Column("published_by", sa.BigInteger, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("workflow_id", "release_no", name="uq_workflow_release_no"),
        sa.CheckConstraint("release_no >= 1", name="ck_workflow_release_no"),
    )
    op.create_table(
        "workflow_run",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("workflow_id", UUID(as_uuid=True), sa.ForeignKey("private_workflow.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("release_no", sa.Integer),  # NULL = 초안 테스트 실행
        sa.Column("user_id", sa.BigInteger, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("trigger", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("input", sa.Text),
        sa.Column("inputs", JSONB),
        sa.Column("output", sa.Text),
        sa.Column("detail", sa.Text),
        sa.Column("steps", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("llm_calls", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("trigger IN ('test', 'chat', 'schedule')", name="ck_workflow_run_trigger"),
        sa.CheckConstraint("status IN ('running', 'completed', 'denied', 'error')", name="ck_workflow_run_status"),
    )
    op.create_index("idx_workflow_run_list", "workflow_run", ["workflow_id", "user_id", "started_at"])
    # 이미 채팅에 추가한 워크플로는 지금 그래프를 1번 게시로 옮긴다 (채팅이 게시본만 읽게 바뀌므로)
    op.execute("""
        INSERT INTO private_workflow_release (workflow_id, release_no, name, graph, note, published_by)
        SELECT w.id, 1, w.name, w.graph, '채팅 연결 당시 버전', w.owner_user_id
          FROM private_workflow w
         WHERE EXISTS (SELECT 1 FROM agent a WHERE a.workflow_id = w.id)
    """)


def downgrade() -> None:
    op.drop_table("workflow_run")
    op.drop_table("private_workflow_release")
