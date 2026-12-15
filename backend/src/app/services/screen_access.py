from sqlalchemy import select

from db.models import ScreenRole, ScreenRoleAssignment, UserRole

ADMIN_READ_SCREENS = {"dashboard", "audit", "policy"}


async def screen_permissions(session, user_id: int) -> dict:
    roles = select(UserRole.role).where(UserRole.user_id == user_id).union(
        select(ScreenRoleAssignment.role).where(ScreenRoleAssignment.user_id == user_id))
    matrices = await session.scalars(select(ScreenRole.permissions).where(ScreenRole.name.in_(roles)))
    permissions = {}
    priority = {"write": 0, "read": 1, "none": 2}
    for matrix in matrices:
        for key, value in matrix.items():
            if key not in permissions or priority[value] > priority[permissions[key]]:
                permissions[key] = value
    return permissions
