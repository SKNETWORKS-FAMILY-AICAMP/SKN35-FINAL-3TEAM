"""추천 템플릿: 사용자는 켠 것만 보고(GET /api/templates), 관리자가 만들고 고친다(/api/admin/templates).

템플릿을 고르면 POST /api/agents 의 from_template_id 로 spec 을 복사해 개인 초안을 만든다.
"""

from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.routers.admin import require_admin
from app.routers.auth import CurrentUser, Database
from app.services.agent_drafts import new_spec, spec_ready
from core.models import load_catalog
from db.models import AgentTemplate, Dept, User

router = APIRouter(prefix="/api", tags=["templates"])
Admin = Annotated[None, Depends(require_admin)]


class TemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = None
    example: str | None = None
    spec: dict
    enabled: bool = True


async def templates_out(session: Database, request: Request, templates: list[AgentTemplate]) -> list[dict]:
    execution = getattr(request.app.state, "agent_execution", None)
    tools, models = (execution.tools if execution else {}), load_catalog()
    ids = {t.updated_by for t in templates if t.updated_by}
    users = {uid: {"id": uid, "name": name, "dept_name": dept} for uid, name, dept in await session.execute(
        select(User.id, User.name, Dept.name).outerjoin(Dept, Dept.id == User.dept_id).where(User.id.in_(ids)))}
    return [{"id": t.id, "name": t.name, "description": t.description, "example": t.example, "spec": t.spec,
             "enabled": t.enabled, "ready": spec_ready(t.spec, tools, models),
             "updated_at": t.updated_at, "updated_by": users.get(t.updated_by)} for t in templates]


@router.get("/templates")
async def list_templates(_user: CurrentUser, session: Database, request: Request):
    rows = (await session.scalars(select(AgentTemplate).where(AgentTemplate.enabled).order_by(AgentTemplate.id))).all()
    return await templates_out(session, request, rows)


@router.get("/admin/templates")
async def admin_templates(_admin: Admin, session: Database, request: Request):
    rows = (await session.scalars(select(AgentTemplate).order_by(AgentTemplate.id))).all()
    return await templates_out(session, request, rows)


def _apply(template: AgentTemplate, body: TemplateIn, user: User) -> None:
    template.name, template.description, template.example = body.name, body.description, body.example
    template.spec, template.enabled = new_spec(body.name, body.spec), body.enabled
    template.updated_by, template.updated_at = user.id, datetime.now(timezone.utc)


@router.post("/admin/templates", status_code=201)
async def create_template(body: TemplateIn, _admin: Admin, user: CurrentUser, session: Database, request: Request):
    template = AgentTemplate()
    _apply(template, body, user)
    session.add(template)
    await session.flush()
    await session.refresh(template)
    (out,) = await templates_out(session, request, [template])
    await session.commit()
    return out


async def _template(session: Database, template_id: int) -> AgentTemplate:
    template = await session.get(AgentTemplate, template_id)
    if template is None:
        raise HTTPException(404, "템플릿이 없습니다.")
    return template


@router.put("/admin/templates/{template_id}")
async def update_template(template_id: int, body: TemplateIn, _admin: Admin, user: CurrentUser, session: Database,
                          request: Request):
    template = await _template(session, template_id)
    _apply(template, body, user)
    (out,) = await templates_out(session, request, [template])
    await session.commit()
    return out


@router.delete("/admin/templates/{template_id}", status_code=204)
async def delete_template(template_id: int, _admin: Admin, session: Database):
    await session.delete(await _template(session, template_id))
    await session.commit()
    return Response(status_code=204)
