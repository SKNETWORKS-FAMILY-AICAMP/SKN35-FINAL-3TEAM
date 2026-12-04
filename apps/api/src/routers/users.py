"""현재 사용자, 개발용 계정 및 관리자 구성원 목록 API."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from contracts.permission import Principal
from routers.deps import current_user, get_services
from routers.page_permissions import admin_user
from services.container import AppServices

router = APIRouter(tags=["users"])


class UserOut(BaseModel):
    user_id: str
    roles: list[str]
    attributes: dict[str, Any]


class MemberOut(BaseModel):
    user_id: str
    name: str
    position: str | None
    dept_id: int
    dept_name: str
    dept_ids: list[int]
    dept_names: list[str]
    security_grade: int


class DepartmentOut(BaseModel):
    dept_id: int
    dept_name: str


class MemberUpdate(BaseModel):
    dept_id: int | None = Field(default=None, strict=True, ge=1, le=2**63 - 1)
    dept_ids: list[Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]] | None = Field(default=None, min_length=1)
    position: str | None = Field(default=None, max_length=50)
    security_grade: int | None = Field(default=None, strict=True, ge=1, le=5)


@router.get("/api/admin/members", response_model=list[MemberOut])
async def list_members(user: Principal = Depends(current_user), svc: AppServices = Depends(get_services)):
    if "admin" not in user.roles:
        raise HTTPException(403, "관리자만 구성원 목록을 볼 수 있습니다.")
    if svc.auth is None:
        raise HTTPException(503, "구성원 목록을 조회하려면 로그인 모드로 실행해야 합니다.")
    return await svc.auth.users.list_members()


@router.get("/api/admin/departments", response_model=list[DepartmentOut], dependencies=[Depends(admin_user)])
async def list_departments(svc: AppServices = Depends(get_services)):
    return await svc.auth.users.list_departments()


@router.patch("/api/admin/members/{user_id}", response_model=MemberOut, dependencies=[Depends(admin_user)])
async def update_member(user_id: str, body: MemberUpdate, svc: AppServices = Depends(get_services)):
    if svc.auth is None:
        raise HTTPException(503, "구성원 정보를 변경하려면 로그인 모드로 실행해야 합니다.")
    changes = body.model_dump(exclude_unset=True)
    if (not changes or any(key in changes and changes[key] is None for key in ("dept_id", "dept_ids", "security_grade"))
            or ("dept_id" in changes and "dept_ids" in changes)):
        raise HTTPException(422, "변경할 구성원 정보를 올바르게 입력해 주세요.")
    try:
        member = await svc.auth.users.update_member(
            user_id, body.dept_id, (body.position or "").strip() or None, body.security_grade,
            change_position="position" in changes, dept_ids=body.dept_ids)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    if member is None:
        raise HTTPException(404, "구성원을 찾을 수 없습니다.")
    return member


def to_out(p: Principal) -> UserOut:
    # user_pk(users.id)는 서버 안에서만 쓰는 값이라 화면에 내보내지 않는다
    return UserOut(user_id=p.user_id, roles=list(p.roles),
                   attributes={k: v for k, v in p.attributes.items() if k != "user_pk"})


@router.get("/api/dev/users", response_model=list[UserOut])
async def list_dev_users(svc: AppServices = Depends(get_services)) -> list[UserOut]:
    """화면의 사용자 선택용 (개발 전용, 인증 없음). 로그인 모드(AUTH_MODE=session)에서는 막는다."""
    if svc.auth is not None:
        raise HTTPException(404, "로그인 모드에서는 사용자 목록을 열 수 없습니다.")
    return [to_out(svc.users.get(uid)) for uid in svc.users.ids()]


@router.get("/api/me", response_model=UserOut)
async def me(user: Principal = Depends(current_user)) -> UserOut:
    return to_out(user)
