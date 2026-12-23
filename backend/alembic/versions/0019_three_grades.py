"""보안등급을 5단계에서 3단계로 줄인다 (1 일반 · 2 제한 · 3 기밀). 문서의 4 는 '공유 안 함' 표시 (db/models.py LOCKED_GRADE).

4·5등급 문서는 볼 수 있는 직원이 없었으므로 4(공유 안 함)로 모은다. 1~3등급 문서와 이미 끝난 공유 판단은 그대로 둬, 보던 범위가 넓어지지 않는다.
예전 코드는 첨부를 5로 저장하므로, 모든 서버가 새 코드로 바뀐 뒤에 적용한다 (새 코드는 이 마이그레이션 전에도 돈다).
"""

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

# (표, 칸, 제약 이름, 새 최고값)
LIMITS = (
    ("users", "security_grade", "ck_users_security_grade", 3),
    ("user_additional_dept", "security_grade", "ck_user_additional_dept_security_grade", 3),
    ("mcp_server", "max_doc_grade", "ck_mcp_server_max_doc_grade", 3),
    ("doc", "security_grade", "ck_doc_security_grade", 4),
    ("chunk", "security_grade", "ck_chunk_security_grade", 4),
    ("doc_share", "ai_grade", "ck_doc_share_ai_grade", 4),
)
OLD_MAX = 5


def upgrade() -> None:
    for table, column, name, top in LIMITS:
        op.execute(f"UPDATE {table} SET {column} = {top} WHERE {column} > {top}")
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"{column} BETWEEN 1 AND {top}")


def downgrade() -> None:
    for table, column, name, _ in LIMITS:
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"{column} BETWEEN 1 AND {OLD_MAX}")
