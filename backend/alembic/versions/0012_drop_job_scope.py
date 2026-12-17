"""직무(job) 공개 범위를 뺀다: doc·chunk scope 에서 'job', doc.domain(업무 분류), users.job(직무).

화면에서 고를 수 없었고 직무가 채워진 직원도 없어 쓰이지 않았다. 공개 범위는 company · dept · personal 만 남는다.
job 범위 문서가 남아 있으면 지우지 않고 멈춘다 (먼저 다른 범위로 옮겨야 한다).
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

JOBS = "'여신', '수신', '외환', '준법', '감사', '경영지원'"  # 되돌릴 때만 쓴다 (0001 의 값)


def _scopes(values: str) -> None:
    for table in ("doc", "chunk"):
        op.drop_constraint(f"ck_{table}_scope", table, type_="check")
        op.create_check_constraint(f"ck_{table}_scope", table, f"scope IN ({values})")


def upgrade() -> None:
    left = op.get_bind().scalar(sa.text("SELECT count(*) FROM doc WHERE scope = 'job'"))
    if left:
        raise RuntimeError(f"직무(job) 공개 문서가 {left}개 남아 있습니다. 다른 공개 범위로 옮긴 뒤 다시 실행해 주세요.")
    op.execute("ALTER TABLE doc DROP CONSTRAINT IF EXISTS ck_doc_job_scope_domain")
    op.execute("ALTER TABLE doc DROP CONSTRAINT IF EXISTS ck_doc_domain")
    op.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_job")
    _scopes("'dept', 'company', 'personal'")
    op.drop_column("doc", "domain")
    op.drop_column("users", "job")


def downgrade() -> None:
    op.add_column("users", sa.Column("job", sa.String(20)))
    op.add_column("doc", sa.Column("domain", sa.String(20)))
    _scopes("'dept', 'company', 'job', 'personal'")
    op.create_check_constraint("ck_users_job", "users", f"job IN ({JOBS})")
    op.create_check_constraint("ck_doc_domain", "doc", f"domain IN ({JOBS})")
    op.create_check_constraint("ck_doc_job_scope_domain", "doc", "scope <> 'job' OR domain IS NOT NULL")
