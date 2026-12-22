"""share-request notifications"""

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_notification_kind", "notification", type_="check")
    op.create_check_constraint(
        "ck_notification_kind", "notification",
        "kind IN ('maturity_alert', 'notice_result', 'workflow', 'agent_reminder', 'share_request', 'share_result')",
    )
    op.execute("""
        UPDATE policy_rule SET decision = 'ask', reason = '알림 예약을 실행하기 전에 승인이 필요합니다.', enabled = true
        WHERE policy_rule_id = 'system-schedule_notification'
    """)


def downgrade() -> None:
    op.execute("DELETE FROM notification WHERE kind IN ('share_request', 'share_result')")
    op.drop_constraint("ck_notification_kind", "notification", type_="check")
    op.create_check_constraint(
        "ck_notification_kind", "notification",
        "kind IN ('maturity_alert', 'notice_result', 'workflow', 'agent_reminder')",
    )
