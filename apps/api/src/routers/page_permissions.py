"""Workspace visibility rules, layered over existing ownership checks."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from contracts.permission import Principal
from db.engine import session_scope
from routers.deps import current_user

router = APIRouter(tags=["workspace permissions"])
PAGES = ("chat", "create", "agents", "inbox", "documents", "shares", "templates", "tools", "knowledge")
ALL_GRADES = (1, 2, 3, 4, 5)
DEFAULTS = {page: ALL_GRADES for page in PAGES}
DEFAULTS.update({f"{page}.{feature}": grades
                 for page in ("shares",)  # 공유 요청은 이 화면 한 곳 (알림함 중복은 12/09 삭제)
                 for feature, grades in {"sent": (1, 2), "received": (3, 4, 5),
                                         "approve": (3, 4, 5), "reject": (3, 4, 5)}.items()})
DEFAULTS.update({"inbox.alerts": ALL_GRADES, "inbox.delete": ALL_GRADES})
DEFAULTS.update({f"{page}.{feature}": ALL_GRADES for page, features in {
    "chat": ("send", "attach", "history_delete"),
    "create": ("draft", "save"),
    "agents": ("run", "edit", "share", "unshare", "disable", "enable", "delete"),
    "documents": ("download", "delete"),
    "templates": ("use",),
    "tools": ("search", "detail"),
}.items() for feature in features})


async def grade_rules(session: AsyncSession) -> dict[str, tuple[int, ...]]:
    rows = (await session.execute(text("SELECT permission_key, grades FROM workspace_permission"))).all()
    return DEFAULTS | {key: tuple(grades) for key, grades in rows if key in DEFAULTS}


async def member_overrides(session: AsyncSession, user_pk: int) -> dict[str, bool]:
    rows = (await session.execute(text("""
        SELECT permission_key, allowed FROM workspace_member_permission WHERE user_id = :user_id
    """), {"user_id": user_pk})).all()
    return {key: allowed for key, allowed in rows if key in DEFAULTS}


def apply_overrides(rules: dict[str, tuple[int, ...]], overrides: dict[str, bool],
                    grade: int) -> dict[str, tuple[int, ...]]:
    return rules | {key: tuple(value for value in ALL_GRADES if (allowed if value == grade else value in rules[key]))
                    for key, allowed in overrides.items()}


async def load_rules(user: Principal) -> dict[str, tuple[int, ...]]:
    user_pk = user.attributes.get("user_pk")
    if user_pk is None or "admin" in user.roles:
        return DEFAULTS
    async with session_scope() as session:
        rules = await grade_rules(session)
        overrides = await member_overrides(session, user_pk)
    return apply_overrides(rules, overrides, user.attributes["security_grade"])


def can_access(user: Principal, rules: dict, key: str) -> bool:
    if "admin" in user.roles:
        return True
    grade = user.attributes.get("security_grade")
    if grade is None and user.attributes.get("user_pk") is None:
        grade = 3 if "dept_head" in user.roles else 2
    page, _, feature = key.partition(".")
    if feature in ("approve", "reject") and page == "shares" and grade not in rules[f"{page}.received"]:
        return False
    return grade in rules[page] and grade in rules[key]


def require_features(*keys: str):
    async def check(user: Principal = Depends(current_user)):
        rules = await load_rules(user)
        if not all(can_access(user, rules, key) for key in keys):
            raise HTTPException(403, "이 기능을 사용할 권한이 없습니다.")
    return check


def admin_user(user: Principal = Depends(current_user)) -> Principal:
    if "admin" not in user.roles or user.attributes.get("user_pk") is None:
        raise HTTPException(403, "로그인한 관리자만 권한을 설정할 수 있습니다.")
    return user


@router.get("/api/page-permissions")
async def effective_permissions(user: Principal = Depends(current_user)) -> dict[str, bool]:
    rules = await load_rules(user)
    return {key: can_access(user, rules, key) for key in rules}


@router.get("/api/admin/page-permissions")
async def admin_permissions(user: Principal = Depends(admin_user)):
    async with session_scope() as session:
        return await grade_rules(session)


class GradesIn(BaseModel):
    grades: list[Annotated[int, Field(strict=True, ge=1, le=5)]] = Field(max_length=5)


@router.put("/api/admin/page-permissions/{key}")
async def update_permission(key: str, payload: GradesIn, user: Principal = Depends(admin_user)):
    if key not in DEFAULTS:
        raise HTTPException(404, "설정할 권한을 찾을 수 없습니다.")
    grades = sorted(set(payload.grades))
    async with session_scope() as session:
        await session.execute(text("""
            INSERT INTO workspace_permission (permission_key, grades) VALUES (:key, :grades)
            ON CONFLICT (permission_key) DO UPDATE SET grades = EXCLUDED.grades
        """), {"key": key, "grades": grades})
        await session.commit()
    return grades


OverrideMode = Literal["inherit", "allow", "deny"]
MEMBER_PERMISSIONS = "/api/admin/members/{user_id}/permissions"


class OverrideIn(BaseModel):
    mode: OverrideMode


async def find_member(session: AsyncSession, user_id: str) -> Principal:
    row = (await session.execute(text("""
        SELECT u.id, u.security_grade,
               EXISTS (SELECT 1 FROM user_role r WHERE r.user_id = u.id AND r.role = 'admin') AS is_admin
        FROM users u WHERE u.login_id = :login_id
    """), {"login_id": user_id})).one_or_none()
    if row is None:
        raise HTTPException(404, "구성원을 찾을 수 없습니다.")
    return Principal(user_id, ("admin",) if row.is_admin else (),
                     {"user_pk": row.id, "security_grade": row.security_grade})


async def member_permission_view(session: AsyncSession, member: Principal) -> dict:
    grade = member.attributes["security_grade"]
    rules = await grade_rules(session)
    overrides = await member_overrides(session, member.attributes["user_pk"])
    applied = apply_overrides(rules, overrides, grade)
    return {
        "editable": "admin" not in member.roles,
        "security_grade": grade,
        "permissions": {
            key: {
                "default_allowed": grade in rules[key],
                "mode": ("allow" if overrides[key] else "deny") if key in overrides else "inherit",
                "allowed": can_access(member, applied, key),
            }
            for key in rules
        },
    }


@router.get(MEMBER_PERMISSIONS, dependencies=[Depends(admin_user)])
async def get_member_permissions(user_id: str):
    async with session_scope() as session:
        member = await find_member(session, user_id)
        return await member_permission_view(session, member)


@router.put(MEMBER_PERMISSIONS + "/{key}", dependencies=[Depends(admin_user)])
async def update_member_permission(user_id: str, key: str, payload: OverrideIn):
    if key not in DEFAULTS:
        raise HTTPException(404, "설정할 권한을 찾을 수 없습니다.")
    async with session_scope() as session:
        member = await find_member(session, user_id)
        if "admin" in member.roles:
            raise HTTPException(403, "관리자 계정에는 개별 권한을 설정할 수 없습니다.")
        params = {"user_id": member.attributes["user_pk"], "key": key}
        if payload.mode == "inherit":
            await session.execute(text("""
                DELETE FROM workspace_member_permission WHERE user_id = :user_id AND permission_key = :key
            """), params)
        else:
            await session.execute(text("""
                INSERT INTO workspace_member_permission (user_id, permission_key, allowed)
                VALUES (:user_id, :key, :allowed)
                ON CONFLICT (user_id, permission_key) DO UPDATE SET allowed = EXCLUDED.allowed
            """), {**params, "allowed": payload.mode == "allow"})
        view = await member_permission_view(session, member)
        await session.commit()
        return view
