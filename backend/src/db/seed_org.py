"""조직 기초 데이터(부서·직원·플랫폼 관리자)를 넣는다. 이미 있으면 확인만 한다.

    uv run --directory backend/src python -m db.seed_org
"""

import asyncio
import sys
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from .engine import dispose_engine, session_scope
from .models import Dept, User, UserRole

# The first person leads the department. Login IDs stay stable across reruns.
ROSTER = (
    ("personal-banking", "개인금융팀 (수신/창구)", ("박개인", "김수신", "이창구", "최환전")),
    ("personal-credit", "개인여신팀", ("한여신", "정주담", "오전세", "윤신용")),
    ("corporate-banking", "기업금융팀", ("서기업", "박종원", "이수출", "박외환")),
    ("wealth-management", "자산관리팀 (WM / PB)", ("최자산", "한펀드", "정신탁", "나치훈")),
    ("sales-planning", "영업·상품 기획 (개인/기업/외환/WM)", ("박상품", "김영업", "이기획", "최소싱")),
    ("investment-banking", "IB (투자금융) 및 자금시장", ("한투자", "정인수", "오채권", "윤자금")),
    ("credit-risk", "여신심사 및 리스크관리", ("서심사", "김도영", "이건전", "박위험")),
    ("digital-it", "디지털 및 IT", ("최전산", "이형민", "정데이터", "오보안")),
    ("compliance", "준법감시 및 내부통제", ("윤준법", "서감사", "김통제", "이감시")),
    ("management-support", "경영기획 및 지원", ("박경영", "한재무", "손채영", "정총무")),
)
POSITIONS = (
    ("head", "팀장", 3, "dept_head"),
    ("associate", "대리", 2, "member"),
    ("staff-1", "사원", 1, "member"),
    ("staff-2", "사원", 1, "member"),
)
PLATFORM_ADMIN = ("admin", "김관리", "플랫폼 관리자", 1, "admin")
DEPARTMENT_PREFIXES = {
    "personal-banking": "A", "personal-credit": "B", "corporate-banking": "C", "wealth-management": "D",
    "sales-planning": "E", "investment-banking": "F", "credit-risk": "G", "digital-it": "H",
    "compliance": "I", "management-support": "J",
}


def roster_login_ids() -> tuple[str, ...]:
    return tuple(f"{prefix}{number}" for prefix in DEPARTMENT_PREFIXES.values()
                 for number in range(1001, 1005)) + (PLATFORM_ADMIN[0],)


async def seed_org(session: AsyncSession) -> tuple[int, int]:
    """Insert missing roster rows in the caller's transaction."""
    # dept.name is not unique. Serialize lookup and insertion at the database.
    await session.execute(text("LOCK TABLE dept IN SHARE ROW EXCLUSIVE MODE"))
    for code, department_name, names in ROSTER:
        department = (await session.scalars(select(Dept).where(Dept.name == department_name))).one_or_none()
        if department is None:
            department = Dept(name=department_name)
            session.add(department)
            await session.flush()

        # (login_id, 옛 DB 의 이전 login_id → 있으면 새 ID 로 바꾼다, 이름, 직위, 보안등급, 역할)
        people = [
            (f"{DEPARTMENT_PREFIXES[code]}{number}", f"demo.{code}.{slot}", name, position, grade, role)
            for number, (name, (slot, position, grade, role)) in enumerate(zip(names, POSITIONS, strict=True), 1001)
        ]
        if code == "digital-it":
            admin_id, *admin_details = PLATFORM_ADMIN
            people.append((admin_id, "demo.platform.admin", *admin_details))

        for login_id, old_id, name, position, grade, role in people:
            users = (await session.scalars(select(User).where(User.login_id.in_((login_id, old_id))))).all()
            if len(users) > 1:
                raise ValueError(f"이전 ID와 새 ID가 모두 사용 중입니다: {old_id}, {login_id}")
            user = users[0] if users else None
            if user is None:
                user = User(login_id=login_id, name=name, dept_id=department.id,
                            position=position, security_grade=grade)
                session.add(user)
                await session.flush()
            elif (user.name, user.dept_id, user.position, user.security_grade) != (
                name, department.id, position, grade
            ):
                raise ValueError(f"기존 사용자 정보가 시드와 다릅니다: {login_id}")
            else:
                user.login_id = login_id

            if role == "dept_head":
                if department.head_user_id not in (None, user.id):
                    raise ValueError(f"이미 다른 팀장이 지정돼 있습니다: {department_name}")
                department.head_user_id = user.id

            for needed in {role, "member"}:  # 부서장·관리자도 직원 역할을 같이 갖는다 (화면에서 지정한 부서장과 같게)
                if await session.get(UserRole, (needed, user.id)) is None:
                    session.add(UserRole(role=needed, user_id=user.id))

    await session.flush()
    return len(ROSTER), sum(len(names) for _, _, names in ROSTER) + 1


async def main() -> None:
    load_dotenv(Path(__file__).resolve().parents[3] / ".env")
    try:
        async with session_scope() as session, session.begin():
            departments, users = await seed_org(session)
    finally:
        await dispose_engine()
    print(f"시드 확인 완료: 부서 {departments}개, 사용자 {users}명")


if __name__ == "__main__":
    loop = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=loop) as runner:
        runner.run(main())
