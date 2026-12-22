"""Persist the screen matrix and enforce explicitly configured role restrictions."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.routers.admin import require_admin
from app.routers.auth import CurrentUser, Database
from app.services.screen_access import screen_permissions
from db.models import AuditLog, ScreenRole, ScreenRoleAssignment, User
from permission.contracts import BUILTIN_ROLES

router = APIRouter(prefix="/api/admin/screen-roles", tags=["admin"], dependencies=[Depends(require_admin)])

Screen = Literal["chat", "agents", "workflows", "templates", "documents", "inbox", "approvals", "sharing", "dashboard",
                 "admin_templates", "admin_knowledge", "mcp", "policy", "audit"]
Access = Literal["read", "write", "none"]
BUILTIN = BUILTIN_ROLES
PREFIXES = (
    ("/api/admin/dashboard", "dashboard"),
    ("/api/admin/templates", "admin_templates"),
    ("/api/admin/knowledge/documents", "admin_knowledge"),
    ("/api/admin/mcp-servers", "mcp"),
    ("/api/admin/policy-rules", "policy"),
    ("/api/admin/audit-logs", "audit"),
    ("/api/admin/share-requests", "sharing"),
    ("/api/share-requests", "sharing"),
    ("/api/approvals", "approvals"),
    ("/api/chat", "chat"),
    ("/api/documents", "documents"),
    ("/api/inbox", "inbox"),
    ("/api/document-uploads", "documents"),
    ("/api/me/collections", "documents"),
    ("/api/document-library", "documents"),
    ("/api/knowledge/documents", "agents"),  # 빌더 지식 단계 (등록은 관리자·부서장만, 라우터가 따로 본다)
    ("/api/dept-documents", "documents"),
    ("/api/attachments", "chat"),
    ("/api/agents", "agents"),
    ("/api/workflows", "workflows"),
    ("/api/templates", "templates"),
    ("/api/catalog", "agents"),
)


class MatrixIn(BaseModel):
    permissions: dict[Screen, Access]


class RoleIn(MatrixIn):
    name: str = Field(pattern=r"^screen_[a-z][a-z0-9_-]{0,42}$")


async def enforce_screen(request: Request, user: CurrentUser, session: Database):
    path = request.scope["route"].path
    screen = next((key for prefix, key in PREFIXES if path == prefix or path.startswith(prefix + "/")), None)
    if "/share-requests" in path:
        screen = "sharing"
    if screen is not None:
        # Opening an alert consumes it, so readers may delete their own inbox item as part of that action.
        dismissing_alert = path == "/api/inbox/{alert_id}" and request.method == "DELETE"
        await check_screen(session, user.id, screen, request.method not in ("GET", "HEAD") and not dismissing_alert)
    if path == "/api/agents/{agent_id}/run":
        await check_screen(session, user.id, "chat", True)


async def check_screen(session, user_id: int, screen: str, writes: bool):
    level = (await screen_permissions(session, user_id)).get(screen)
    if level == "none" or writes and level == "read":
        raise HTTPException(403, "이 화면 또는 동작을 사용할 권한이 없습니다.")


@router.get("")
async def matrix(session: Database):
    rows = list(await session.scalars(select(ScreenRole).order_by(ScreenRole.name)))
    names = {row.name for row in rows}
    return ([{"name": row.name, "permissions": row.permissions} for row in rows]
            + [{"name": name, "permissions": {}} for name in sorted(BUILTIN - names)])


@router.post("", status_code=201)
async def create_role(body: RoleIn, user: CurrentUser, session: Database):
    if body.name in BUILTIN:
        raise HTTPException(409, "기본 역할은 변경 API를 사용해 주세요.")
    session.add(ScreenRole(name=body.name, permissions=body.permissions))
    session.add(AuditLog(event_type="screen_role_changed", user_id=user.id, context={"role": body.name}))
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(409, "이미 존재하는 역할입니다.") from error
    return body


@router.put("/{role}")
async def edit_matrix(role: str, body: MatrixIn, user: CurrentUser, session: Database):
    row = await session.get(ScreenRole, role, with_for_update=True)
    if row is None:
        if role not in BUILTIN:
            raise HTTPException(404, "역할이 없습니다.")
        row = ScreenRole(name=role)
        session.add(row)
    row.permissions = body.permissions
    session.add(AuditLog(event_type="screen_role_changed", user_id=user.id, context={"role": role}))
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(409, "다른 요청이 역할을 수정했습니다. 다시 조회해 주세요.") from error
    return {"name": role, "permissions": body.permissions}


@router.put("/{role}/users/{user_id}", status_code=204)
async def assign_role(role: str, user_id: int, actor: CurrentUser, session: Database):
    if role in BUILTIN or await session.get(ScreenRole, role) is None:
        raise HTTPException(404, "할당할 수 있는 사용자 정의 역할이 없습니다.")
    user = await session.get(User, user_id, with_for_update=True)
    if user is None or not user.is_active:
        raise HTTPException(404, "활성 사용자가 없습니다.")
    if await session.get(ScreenRoleAssignment, (role, user_id)) is None:
        session.add(ScreenRoleAssignment(role=role, user_id=user_id))
        session.add(AuditLog(event_type="screen_role_assigned", user_id=actor.id, target_type="user",
                             target_id=user_id, context={"role": role}))
    await session.commit()


@router.delete("/{role}/users/{user_id}", status_code=204)
async def revoke_role(role: str, user_id: int, actor: CurrentUser, session: Database):
    if role in BUILTIN or await session.get(ScreenRole, role) is None:
        raise HTTPException(404, "할당을 해제할 수 있는 사용자 정의 역할이 없습니다.")
    assignment = await session.get(ScreenRoleAssignment, (role, user_id), with_for_update=True)
    if assignment is not None:
        await session.delete(assignment)
        session.add(AuditLog(event_type="screen_role_revoked", user_id=actor.id, target_type="user",
                             target_id=user_id, context={"role": role}))
    await session.commit()
