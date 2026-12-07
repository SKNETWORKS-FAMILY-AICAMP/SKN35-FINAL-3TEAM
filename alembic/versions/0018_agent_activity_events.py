"""Allow agent creation and deletion in the append-only audit log."""

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

PREVIOUS = "'tool_call', 'doc_register', 'work_upload', 'work_purge', 'output_download', 'agent_share', 'login', 'login_failed', 'logout'"


def upgrade() -> None:
    op.drop_constraint("audit_log_event_type_check", "audit_log", type_="check")
    op.create_check_constraint("audit_log_event_type_check", "audit_log",
                               f"event_type IN ({PREVIOUS}, 'agent_create', 'agent_delete')")


def downgrade() -> None:
    op.drop_constraint("audit_log_event_type_check", "audit_log", type_="check")
    # Keep audit history written by 0018 while restricting subsequent inserts.
    op.execute(f"ALTER TABLE audit_log ADD CONSTRAINT audit_log_event_type_check CHECK (event_type IN ({PREVIOUS})) NOT VALID")
