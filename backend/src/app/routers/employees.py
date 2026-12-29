"""직원 계정: 목록·추가·고치기·퇴사 처리와 관리자·부서장 지정.

- 첫 비밀번호는 정하지 않는다. 계정을 만들면 재설정 코드를 한 번 보여 주고, 받은 사람이 직접 정한다.
- 퇴사자는 지우지 않고 비활성화한다. 로그인과 예약 실행은 막히고, 공유한 에이전트는 그대로 쓴다.
- 내 권한·등급·재직 상태는 내가 바꾸지 못하고, 활성 관리자는 언제나 한 명 이상 남는다.
추가 부서와 재설정 코드 다시 발급은 admin.py, 직접 만든 화면 역할 배정은 screen_roles.py 에 있다."""

from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError

from app.routers.admin import issue_reset_code, require_admin
from app.routers.auth import CurrentUser, Database
from db.models import (
    MAX_GRADE, Agent, AgentShareRequest, ApprovalRequest, AuditLog, Dept, LoginSession, PasswordReset, ScreenRoleAssignment, User,
    UserAdditionalDept, UserRole, Workflow, WorkflowShareRequest, WorkflowTrigger,
)
from permission.contracts import ADMIN, BUILTIN_ROLES, DEPT_HEAD, MEMBER

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(require_admin)])

Name = Annotated[str, Field(min_length=1, max_length=100)]
Position = Annotated[str, Field(max_length=50)]
Grade = Annotated[int, Field(ge=1, le=MAX_GRADE)]
PRIVILEGED = {"is_admin", "is_dept_head", "security_grade", "is_active"}  # 본인이 스스로 바꿀 수 없는 것


class UserIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    login_id: str = Field(pattern=r"^[A-Za-z0-9._-]{1,100}$")
    name: Name
    dept_id: int = Field(gt=0)
    position: Position | None = None
    security_grade: Grade


class UserPatch(BaseModel):
    """보낸 값만 바꾼다. 비울 수 있는 것은 직급뿐이다."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: Name | None = None
    dept_id: int | None = Field(default=None, gt=0)
    position: Position | None = None
    security_grade: Grade | None = None
    is_admin: bool | None = None
    is_dept_head: bool | None = None
    is_active: bool | None = None


async def users_out(session: Database, rows: list[tuple[User, str]]) -> list[dict]:
    ids = [user.id for user, _ in rows]
    roles: dict[int, list[str]] = {uid: [] for uid in ids}
    screen_roles: dict[int, list[str]] = {uid: [] for uid in ids}
    for table, out in ((UserRole, roles), (ScreenRoleAssignment, screen_roles)):
        for uid, role in await session.execute(select(table.user_id, table.role).where(table.user_id.in_(ids))
                                               .order_by(table.role)):
            out[uid].append(role)
    return [{"id": user.id, "login_id": user.login_id, "name": user.name, "dept_id": user.dept_id, "dept_name": dept,
             "position": user.position, "security_grade": user.security_grade, "is_active": user.is_active,
             "has_password": user.password_hash is not None, "last_login_at": user.last_login_at,
             "roles": roles[user.id], "screen_roles": screen_roles[user.id]} for user, dept in rows]


async def _user_out(session: Database, user: User) -> dict:
    dept = await session.scalar(select(Dept.name).where(Dept.id == user.dept_id))
    (item,) = await users_out(session, [(user, dept)])
    return item


@router.get("/departments")
async def departments(session: Database):
    rows = await session.execute(select(Dept, User.name).outerjoin(User, User.id == Dept.head_user_id).order_by(Dept.name))
    return [{"id": dept.id, "name": dept.name, "head": {"id": dept.head_user_id, "name": head} if head else None}
            for dept, head in rows]


@router.get("/users")
async def list_employees(
    session: Database,
    q: Annotated[str, Query(max_length=100)] = "",
    status: Literal["active", "inactive", "all"] = "active",
    dept_id: Annotated[int | None, Query(gt=0)] = None,
    role: Annotated[str | None, Query(max_length=50)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    query = select(User, Dept.name).join(Dept, Dept.id == User.dept_id)
    if term := q.strip():
        query = query.where(or_(User.name.icontains(term, autoescape=True), User.login_id.icontains(term, autoescape=True)))
    if status != "all":
        query = query.where(User.is_active.is_(status == "active"))
    if dept_id is not None:
        query = query.where(User.dept_id == dept_id)
    if role is not None:
        table = UserRole if role in BUILTIN_ROLES else ScreenRoleAssignment
        query = query.where(User.id.in_(select(table.user_id).where(table.role == role)))
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    rows = (await session.execute(query.order_by(Dept.name, User.login_id).offset(offset).limit(limit))).all()
    return {"items": await users_out(session, [(user, dept) for user, dept in rows]), "total_count": total}


@router.get("/users/{user_id}")
async def employee(user_id: int, session: Database):
    """한 사람 + 비활성화하기 전에 알아야 할 것 (남는 공유 에이전트, 비는 부서장 자리, 기다리는 승인, 멈출 예약)."""
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(404, "사용자를 찾을 수 없습니다.")

    def count(model, *where):
        return session.scalar(select(func.count()).select_from(model).where(*where))

    owned = (Agent.owner_user_id == user.id, Agent.status == "active")
    return {**await _user_out(session, user), "impact": {
        "shared_agents": await count(Agent, *owned, Agent.scope != "personal"),
        "personal_agents": await count(Agent, *owned, Agent.scope == "personal"),
        "headed_departments": list(await session.scalars(select(Dept.name).where(Dept.head_user_id == user.id))),
        "pending_approvals": await count(ApprovalRequest, ApprovalRequest.approver_user_id == user.id,
                                         ApprovalRequest.status == "pending"),
        "scheduled_workflows": await count(WorkflowTrigger, WorkflowTrigger.enabled, WorkflowTrigger.workflow_id.in_(
            select(Workflow.id).where(Workflow.owner_user_id == user.id))),
    }}


@router.post("/users", status_code=201)
async def create_employee(body: UserIn, actor: CurrentUser, session: Database, response: Response):
    await _department(session, body.dept_id)
    user = User(**{**body.model_dump(), "position": body.position or None})
    session.add(user)
    try:
        await session.flush()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(409, "이미 쓰고 있는 사번입니다.") from error
    session.add(UserRole(role=MEMBER, user_id=user.id))
    token, expires = await issue_reset_code(session, user.id)
    _audit(session, actor, user, "user_created", {"dept_id": user.dept_id, "security_grade": user.security_grade})
    await session.flush()
    await session.refresh(user)
    result = {"user": await _user_out(session, user), "token": token, "expires_at": expires}
    await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return result


@router.patch("/users/{user_id}")
async def change_employee(user_id: int, body: UserPatch, actor: CurrentUser, session: Database):
    user = await session.get(User, user_id, with_for_update=True)
    if user is None:
        raise HTTPException(404, "사용자를 찾을 수 없습니다.")
    wanted = body.model_dump(exclude_unset=True)
    if any(value is None for key, value in wanted.items() if key != "position"):
        raise HTTPException(422, "직급 말고는 비울 수 없습니다.")
    if "position" in wanted:
        wanted["position"] = wanted["position"] or None
    roles = set(await session.scalars(select(UserRole.role).where(UserRole.user_id == user.id)))
    before = {"name": user.name, "dept_id": user.dept_id, "position": user.position,
              "security_grade": user.security_grade, "is_active": user.is_active,
              "is_admin": ADMIN in roles, "is_dept_head": DEPT_HEAD in roles}
    if wanted.get("is_active") is False:  # 다시 활성화해도 예전 권한이 살아나지 않게 함께 거둔다
        wanted |= {"is_admin": False, "is_dept_head": False}
    changes = {key: value for key, value in wanted.items() if before[key] != value}
    if user.id == actor.id and PRIVILEGED & changes.keys():
        raise HTTPException(403, "본인의 권한·보안 등급·재직 상태는 다른 관리자가 바꿔야 합니다.")
    if not user.is_active and not changes.get("is_active") and changes:
        raise HTTPException(409, "비활성 계정입니다. 먼저 다시 활성화해 주세요.")
    if "dept_id" in changes:
        await _department(session, changes["dept_id"])
        if before["is_dept_head"] and wanted.get("is_dept_head") is not False:
            raise HTTPException(409, "부서장은 지정을 해제한 뒤에 부서를 옮길 수 있습니다.")
    if changes.get("is_admin") is False:
        await _keep_one_admin(session, user)

    for key in ("name", "dept_id", "position", "security_grade", "is_active"):
        if key in changes:
            setattr(user, key, changes[key])
    if "dept_id" in changes:  # 새 기본 부서가 추가 부서로도 남지 않게
        await session.execute(delete(UserAdditionalDept).where(
            UserAdditionalDept.user_id == user.id, UserAdditionalDept.dept_id == user.dept_id))
    if "is_admin" in changes:
        await _set_role(session, user.id, ADMIN, changes["is_admin"])
    if changes.get("is_dept_head"):
        await _appoint_head(session, user)
    elif changes.get("is_dept_head") is False:
        await session.execute(update(Dept).where(Dept.head_user_id == user.id).values(head_user_id=None))
        await _set_role(session, user.id, DEPT_HEAD, False)
    if changes.get("is_active") is False:
        await session.execute(delete(PasswordReset).where(PasswordReset.user_id == user.id))
        await session.execute(update(LoginSession).where(
            LoginSession.user_id == user.id, LoginSession.revoked_at.is_(None)).values(revoked_at=datetime.now(timezone.utc)))
    if changes:
        event = {False: "user_deactivated", True: "user_reactivated"}.get(changes.get("is_active"), "user_changed")
        _audit(session, actor, user, event, {"changes": {key: [before[key], value] for key, value in changes.items()}})
    await session.flush()
    result = await _user_out(session, user)
    await session.commit()
    return result


def _audit(session: Database, actor: User, user: User, event_type: str, context: dict) -> None:
    session.add(AuditLog(event_type=event_type, user_id=actor.id, target_type="user", target_id=user.id,
                         context={"name": f"{user.name} ({user.login_id})", **context}))


async def _department(session: Database, dept_id: int) -> Dept:
    dept = await session.get(Dept, dept_id)
    if dept is None:
        raise HTTPException(422, "선택한 부서가 없습니다.")
    return dept


async def _keep_one_admin(session: Database, user: User) -> None:
    """관리자 줄을 잠그고 센다. 두 관리자가 서로를 동시에 해제해도 한 명은 남는다."""
    admins = await session.scalars(select(User.id).join(UserRole, UserRole.user_id == User.id).where(
        UserRole.role == ADMIN, User.is_active).order_by(User.id).with_for_update(of=UserRole))
    if not set(admins) - {user.id}:
        raise HTTPException(409, "마지막 관리자는 해제하거나 비활성화할 수 없습니다.")


async def _set_role(session: Database, user_id: int, role: str, on: bool) -> None:
    row = await session.get(UserRole, (role, user_id))
    if on and row is None:
        session.add(UserRole(role=role, user_id=user_id))
    elif not on and row is not None:
        await session.delete(row)
        await _set_role(session, user_id, MEMBER, True)  # 부서장·관리자에서 내려와도 직원이다. 역할이 없으면 도구를 하나도 못 쓴다


async def _appoint_head(session: Database, user: User) -> None:
    """기본 부서의 부서장으로 정한다. 전 부서장은 내려오고, 그 부서의 대기 중인 부서 공유 요청은 새 부서장에게 넘어간다."""
    dept = await session.get(Dept, user.dept_id, with_for_update=True)
    previous, dept.head_user_id = dept.head_user_id, user.id
    await session.flush()
    if previous and previous != user.id and not await session.scalar(
            select(Dept.id).where(Dept.head_user_id == previous).limit(1)):
        await _set_role(session, previous, DEPT_HEAD, False)
    await _set_role(session, user.id, DEPT_HEAD, True)
    for request in (AgentShareRequest, WorkflowShareRequest):
        await session.execute(update(request).where(
            request.status == "pending", request.requested_scope == "dept", request.requester_id != user.id,
            request.requester_id.in_(select(User.id).where(User.dept_id == dept.id)),
        ).values(approver_id=user.id).execution_options(synchronize_session=False))
