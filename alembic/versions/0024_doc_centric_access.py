"""문서 중심 권한 (2026-12-03 결정): 직무(업무 분류), 직무 한정 문서, 에이전트 문서 고정.

- users.job / doc.domain: 직무 6개 (여신·수신·외환·준법·감사·경영지원). 비어 있으면 직무 없음·공통 문서
- doc.scope / chunk.scope 에 'job' 추가: 문서 직무(doc.domain)와 같은 직무의 직원만 본다
- agent_knowledge: 같은 문서를 두 번 고정하지 않게 (agent_id, doc_id) 유일
- agent.min_grade 는 더 쓰지 않는다 (에이전트 필요 등급은 고정 문서에서 계산). 다른 브랜치 호환을 위해 칸은 둔다
"""

import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None

JOBS = ("여신", "수신", "외환", "준법", "감사", "경영지원")
_JOB_LIST = ", ".join(f"'{job}'" for job in JOBS)


def _drop_scope_checks(table: str) -> None:
    """scope 칸의 CHECK 를 이름과 상관없이 지운다 (0001 에서 이름 없이 만들어 DB 마다 이름이 다를 수 있다)."""
    op.execute(f"""
        DO $$
        DECLARE c record;
        BEGIN
            FOR c IN SELECT conname FROM pg_constraint
                     WHERE conrelid = '{table}'::regclass AND contype = 'c'
                       AND pg_get_constraintdef(oid) LIKE '%scope%'
            LOOP
                EXECUTE format('ALTER TABLE {table} DROP CONSTRAINT %I', c.conname);
            END LOOP;
        END $$;
    """)


def upgrade() -> None:
    op.add_column("users", sa.Column("job", sa.String(20), comment="직무 (업무 분류)"))
    op.create_check_constraint("ck_users_job", "users", f"job IN ({_JOB_LIST})")
    op.add_column("doc", sa.Column("domain", sa.String(20), comment="업무 분류. 비어 있으면 공통"))
    op.create_check_constraint("ck_doc_domain", "doc", f"domain IN ({_JOB_LIST})")
    for table in ("doc", "chunk"):
        _drop_scope_checks(table)
        op.create_check_constraint(f"ck_{table}_scope", table, "scope IN ('dept', 'company', 'job')")
    # 직무 한정 문서는 업무 분류가 있어야 한다
    op.create_check_constraint("ck_doc_job_scope_domain", "doc", "scope <> 'job' OR domain IS NOT NULL")
    op.create_unique_constraint("uq_agent_knowledge_doc", "agent_knowledge", ["agent_id", "doc_id"])
    op.execute("COMMENT ON COLUMN agent.min_grade IS '쓰지 않음 (0024): 필요 등급은 고정 문서(agent_knowledge)에서 계산'")


def downgrade() -> None:
    op.execute("COMMENT ON COLUMN agent.min_grade IS NULL")
    op.drop_constraint("uq_agent_knowledge_doc", "agent_knowledge", type_="unique")
    op.drop_constraint("ck_doc_job_scope_domain", "doc", type_="check")
    for table in ("doc", "chunk"):
        op.execute(f"UPDATE {table} SET scope = 'dept' WHERE scope = 'job'")   # 넓히지 않고 소유 부서로 좁힌다
        op.drop_constraint(f"ck_{table}_scope", table, type_="check")
        op.create_check_constraint(f"{table}_scope_check", table, "scope IN ('dept', 'company')")
    op.drop_constraint("ck_doc_domain", "doc", type_="check")
    op.drop_column("doc", "domain")
    op.drop_constraint("ck_users_job", "users", type_="check")
    op.drop_column("users", "job")
