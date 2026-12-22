"""예약 작업 공통 대기열과 에이전트 알림함 종류"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "scheduled_action",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("trigger", sa.String(length=20), nullable=False),
        sa.Column("thread_id", sa.String(length=100)),
        sa.Column("due_at", sa.DateTime(timezone=True)),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=20), server_default=sa.text("'scheduled'"), nullable=False),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text())),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("kind IN ('notification', 'mail')", name="ck_scheduled_action_kind"),
        sa.CheckConstraint("trigger IN ('time', 'run_complete')", name="ck_scheduled_action_trigger"),
        sa.CheckConstraint("status IN ('scheduled', 'awaiting_run', 'sending', 'sent', 'failed', 'cancelled', 'unknown')",
                           name="ck_scheduled_action_status"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_scheduled_action_due", "scheduled_action", ["due_at"], unique=False,
                    postgresql_where=sa.text("status = 'scheduled'"))
    op.create_index("idx_scheduled_action_owner", "scheduled_action", ["user_id", "created_at"], unique=False)
    op.create_index("idx_scheduled_action_run", "scheduled_action", ["thread_id"], unique=False,
                    postgresql_where=sa.text("thread_id IS NOT NULL"))
    op.execute("""
        INSERT INTO scheduled_action
            (id, user_id, kind, trigger, due_at, payload, status, result, created_at, updated_at, sent_at)
        SELECT id, user_id, 'mail', 'time', send_at,
               jsonb_build_object('mailbox_user_id', mailbox_user_id, 'to', to_addrs,
                                  'cc', cc_addrs, 'subject', subject, 'body', body),
               status, result, created_at, updated_at, sent_at
        FROM scheduled_mail
    """)
    op.drop_index("idx_scheduled_mail_owner", table_name="scheduled_mail")
    op.drop_index("idx_scheduled_mail_due", table_name="scheduled_mail")
    op.drop_table("scheduled_mail")

    op.drop_constraint("ck_notification_kind", "notification", type_="check")
    op.create_check_constraint("ck_notification_kind", "notification",
                               "kind IN ('maturity_alert', 'notice_result', 'workflow', 'agent_reminder')")
    op.execute("""
        INSERT INTO policy_rule (policy_rule_id, priority, tool, roles, conditions, decision, reason, enabled, mode)
        VALUES
          ('system-schedule_notification', 10, 'schedule_notification', ARRAY[]::varchar[], '[]'::jsonb, 'ask', '알림 예약을 실행하기 전에 승인이 필요합니다.', true, 'enforce'),
          ('system-list_scheduled_actions', 10, 'list_scheduled_actions', ARRAY[]::varchar[], '[]'::jsonb, 'allow', NULL, true, 'enforce'),
          ('system-cancel_scheduled_action', 10, 'cancel_scheduled_action', ARRAY[]::varchar[], '[]'::jsonb, 'allow', NULL, true, 'enforce')
        ON CONFLICT (policy_rule_id) DO UPDATE SET priority = EXCLUDED.priority, decision = EXCLUDED.decision,
          reason = EXCLUDED.reason, enabled = EXCLUDED.enabled, mode = EXCLUDED.mode
    """)


def downgrade() -> None:
    op.execute("DELETE FROM policy_rule WHERE policy_rule_id IN ('system-schedule_notification', 'system-list_scheduled_actions', 'system-cancel_scheduled_action')")
    op.drop_constraint("ck_notification_kind", "notification", type_="check")
    op.create_check_constraint("ck_notification_kind", "notification",
                               "kind IN ('maturity_alert', 'notice_result', 'workflow')")
    op.create_table(
        "scheduled_mail",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("mailbox_user_id", sa.String(length=64), nullable=False),
        sa.Column("to_addrs", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("cc_addrs", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("send_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text())),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("status IN ('scheduled', 'sending', 'sent', 'failed', 'cancelled', 'unknown')",
                           name="ck_scheduled_mail_status"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_scheduled_mail_due", "scheduled_mail", ["send_at"], unique=False,
                    postgresql_where=sa.text("status = 'scheduled'"))
    op.create_index("idx_scheduled_mail_owner", "scheduled_mail", ["user_id", "created_at"], unique=False)
    op.execute("""
        INSERT INTO scheduled_mail
            (id, user_id, mailbox_user_id, to_addrs, cc_addrs, subject, body, send_at,
             status, result, created_at, updated_at, sent_at)
        SELECT id, user_id, payload->>'mailbox_user_id', payload->'to', payload->'cc',
               payload->>'subject', payload->>'body', due_at,
               CASE WHEN status IN ('scheduled', 'sending', 'sent', 'failed', 'cancelled', 'unknown')
                    THEN status ELSE 'unknown' END,
               result, created_at, updated_at, sent_at
        FROM scheduled_action WHERE kind = 'mail'
    """)
    op.drop_index("idx_scheduled_action_run", table_name="scheduled_action")
    op.drop_index("idx_scheduled_action_owner", table_name="scheduled_action")
    op.drop_index("idx_scheduled_action_due", table_name="scheduled_action")
    op.drop_table("scheduled_action")
