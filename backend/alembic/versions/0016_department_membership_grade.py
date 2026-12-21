"""복수 부서 소속마다 보안 등급을 저장한다."""

from alembic import op
import sqlalchemy as sa

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_additional_dept", sa.Column("security_grade", sa.Integer(), server_default=sa.text("1"), nullable=False))
    op.execute("UPDATE user_additional_dept AS additional SET security_grade = users.security_grade FROM users WHERE users.id = additional.user_id")
    op.create_check_constraint("ck_user_additional_dept_security_grade", "user_additional_dept", "security_grade BETWEEN 1 AND 5")


def downgrade() -> None:
    op.drop_constraint("ck_user_additional_dept_security_grade", "user_additional_dept", type_="check")
    op.drop_column("user_additional_dept", "security_grade")
