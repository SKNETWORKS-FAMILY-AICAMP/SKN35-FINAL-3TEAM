"""화면·기능 권한: 항목은 설정(config/page_permissions.yaml), 부여는 DB(page_permission).

현업 RBAC 방식과 같다 — 권한 키는 코드가 확인하므로 코드 쪽에 두고, 누구에게 줄지는 관리자가 DB 에서 바꾼다.
화면은 메뉴를 숨기는 데 쓰고, API 는 require_page 로 같은 키를 다시 검사한다 (주소로 바로 불러도 막힌다).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml
from fastapi import Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.routers.auth import CurrentUser, Database
from db.models import PagePermission, User

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[3] / "config" / "page_permissions.yaml"


@dataclass(frozen=True)
class PermissionItem:
    key: str
    label: str
    grades: tuple[int, ...]  # 기본 허용 등급

    @property
    def page(self) -> str:
        return self.key.split(".")[0]


@dataclass(frozen=True)
class PermissionCatalog:
    grades: tuple[int, ...]
    items: tuple[PermissionItem, ...]

    def get(self, key: str) -> PermissionItem | None:
        return next((item for item in self.items if item.key == key), None)


@lru_cache
def load_catalog(path: str | None = None) -> PermissionCatalog:
    raw = yaml.safe_load(Path(path or os.environ.get("PAGE_PERMISSIONS_CONFIG") or DEFAULT_CONFIG_PATH)
                         .read_text(encoding="utf-8"))
    items = tuple(PermissionItem(i["key"], i["label"], tuple(i["grades"])) for i in raw["items"])
    keys = [item.key for item in items]
    if len(keys) != len(set(keys)):
        raise ValueError("page_permissions.yaml 에 같은 키가 둘 있습니다")
    if missing := {item.page for item in items} - set(keys):
        raise ValueError(f"page_permissions.yaml 에 화면 항목이 없습니다: {', '.join(sorted(missing))}")
    return PermissionCatalog(tuple(raw["grades"]), items)


async def granted(session: AsyncSession) -> dict[str, tuple[int, ...]]:
    """키 → 지금 허용 등급 (DB 에 바꾼 값이 있으면 그것, 없으면 설정 기본값)."""
    catalog = load_catalog()
    saved = dict((await session.execute(select(PagePermission.key, PagePermission.grades))).all())
    return {item.key: tuple(saved.get(item.key, item.grades)) for item in catalog.items}


def allowed(grants: Mapping[str, tuple[int, ...]], key: str, grade: int) -> bool:
    """기능은 그 화면도 허용돼야 한다."""
    page = key.split(".")[0]
    return grade in grants.get(key, ()) and grade in grants.get(page, ())


async def my_permissions(session: AsyncSession, user: User) -> dict[str, bool]:
    grants = await granted(session)
    return {key: allowed(grants, key, user.security_grade) for key in grants}


async def table(session: AsyncSession) -> dict:
    """관리 표: 화면 보기가 먼저, 그 화면의 기능이 뒤에 (설정 순서)."""
    catalog, grants = load_catalog(), await granted(session)
    return {"grades": list(catalog.grades), "items": [
        {"key": item.key, "page": item.page, "label": item.label, "grades": list(grants[item.key])}
        for item in catalog.items]}


async def set_grades(session: AsyncSession, key: str, grades: list[int], admin: User) -> dict:
    catalog = load_catalog()
    item = catalog.get(key)
    if item is None:
        raise KeyError(key)
    clean = sorted({g for g in grades if g in catalog.grades})
    row = await session.get(PagePermission, key)
    if row is None:
        session.add(PagePermission(key=key, grades=clean, updated_by=admin.id))
    else:
        row.grades, row.updated_by = clean, admin.id
    await session.commit()
    return {"key": key, "page": item.page, "label": item.label, "grades": clean}


def require_page(key: str):
    """API 에 거는 검사: Depends(require_page('workflows.run'))."""
    if load_catalog().get(key) is None:
        raise ValueError(f"page_permissions.yaml 에 없는 권한 키입니다: {key}")

    async def check(user: CurrentUser, session: Database) -> None:
        if not allowed(await granted(session), key, user.security_grade):
            raise HTTPException(403, "이 기능을 쓸 권한이 없습니다. 관리자에게 화면 권한을 요청해 주세요.")

    return Depends(check)
