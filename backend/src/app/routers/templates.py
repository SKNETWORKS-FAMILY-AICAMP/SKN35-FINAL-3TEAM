"""추천 템플릿: 사용자는 켠 것만 보고(GET /api/templates), 관리자가 만들고 고친다(/api/admin/templates).

템플릿을 고르면 POST /api/agents 의 from_template_id 로 spec 을 복사해 개인 초안을 만든다.
"""

import logging
from datetime import datetime, timezone
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from app.routers.admin import require_admin
from app.routers.auth import CurrentUser, Database
from app.routers.runs import Live
from app.services.agent_drafts import (
    admit_draft_model, draft_from_published, draft_model, draft_model_id, new_spec, resolve_agent_refs, spec_ready, spec_ready_reasons,
)
from app.services.auth import principal_for
from app.services.live_runs import TestThread
from app.services.template_icons import ICON_KEY, icon_config, icon_inputs, pick_icon, without_icon
from core.models import load_catalog
from core.run_context import RunContext
from db.models import Agent, AgentTemplate, AgentVersion, AuditLog, Dept, User

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["templates"])
Admin = Annotated[None, Depends(require_admin)]


class TemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = None
    example: str | None = None
    spec: dict
    enabled: bool = True
    category: str | None = Field(default=None, max_length=50)
    department_id: int | None = Field(default=None, gt=0)
    display_order: int = Field(default=0, ge=0, le=10000)
    recommended: bool = False
    banner: bool = False


class PreviewIn(BaseModel):
    message: str = Field(min_length=1, max_length=8000)


def template_visible(template: AgentTemplate, user: User) -> bool:
    return template.enabled and template.department_id in (None, user.dept_id)


async def templates_out(session: Database, request: Request, templates: list[AgentTemplate]) -> list[dict]:
    execution = getattr(request.app.state, "agent_execution", None)
    tools, models = (execution.tools if execution else {}), load_catalog()
    ids = {t.updated_by for t in templates if t.updated_by}
    users = {uid: {"id": uid, "name": name, "dept_name": dept} for uid, name, dept in await session.execute(
        select(User.id, User.name, Dept.name).outerjoin(Dept, Dept.id == User.dept_id).where(User.id.in_(ids)))}
    return [{"id": t.id, "name": t.name, "description": t.description, "example": t.example, "spec": t.spec,
             "category": t.category, "department_id": t.department_id, "display_order": t.display_order,
             "recommended": t.recommended, "banner": t.banner, "usage_count": t.usage_count,
             "enabled": t.enabled, "ready": spec_ready(t.spec, tools, models),
             "ready_reasons": spec_ready_reasons(t.spec, tools, models),
             "updated_at": t.updated_at, "updated_by": users.get(t.updated_by)} for t in templates]


async def _icon(name: str, description: str | None, example: str | None, spec: dict, user: User, session: Database,
                request: Request) -> str | None:
    """템플릿 카드 아이콘을 모델에게 고르게 한다. 모델을 못 쓰면 None (화면이 도구 분류로 정한다).
    모델을 기다리는 동안 DB 연결을 돌려주려고 커밋하므로, 템플릿을 고치기 전에 부른다."""
    execution = getattr(request.app.state, "agent_execution", None)
    if execution is None:
        return None
    config, models = icon_config(), load_catalog()
    try:
        model_id = draft_model(models, config.get("model_id"), draft_model_id())
        await admit_draft_model(execution.egress, await principal_for(session, user), models, model_id)
        model = execution.resolve_model(model_id)
    except (ValueError, PermissionError, RuntimeError) as error:  # 모델 설정 없음·외부 모델 권한 없음
        log.warning("템플릿 아이콘 모델을 쓸 수 없습니다: %s", error)
        return None
    labels = [(execution.tools[tool].metadata or {}).get("display_name", tool)
              for tool in spec.get("tools") or [] if tool in execution.tools]
    await session.commit()
    async with execution.runner.measure("icon", user.login_id):
        return await pick_icon(model, name, description, example, labels, config)


def _with_icon(spec: dict, icon: str | None) -> dict:
    return {**without_icon(spec), **({ICON_KEY: icon} if icon else {})}


@router.get("/templates")
async def list_templates(user: CurrentUser, session: Database, request: Request,
                         q: Annotated[str, Query(max_length=200)] = "",
                         category: Annotated[str | None, Query(max_length=50)] = None):
    query = select(AgentTemplate).where(
        AgentTemplate.enabled, or_(AgentTemplate.department_id.is_(None), AgentTemplate.department_id == user.dept_id),
    )
    if category is not None:
        query = query.where(AgentTemplate.category == category)
    if search := q.strip():
        query = query.where(or_(AgentTemplate.name.icontains(search, autoescape=True),
                                AgentTemplate.description.icontains(search, autoescape=True)))
    rows = (await session.scalars(query.order_by(AgentTemplate.banner.desc(), AgentTemplate.recommended.desc(),
                                                AgentTemplate.display_order, AgentTemplate.id))).all()
    return await templates_out(session, request, rows)


@router.get("/templates/{template_id}")
async def get_template(template_id: int, user: CurrentUser, session: Database, request: Request):
    template = await _template(session, template_id)
    if not template_visible(template, user):
        raise HTTPException(404, "템플릿이 없습니다.")
    (result,) = await templates_out(session, request, [template])
    return result


@router.post("/templates/{template_id}/preview", status_code=202)
async def preview_template(template_id: int, body: PreviewIn, user: CurrentUser, session: Database, live: Live):
    template = await _template(session, template_id)
    if not template_visible(template, user):
        raise HTTPException(404, "템플릿이 없습니다.")
    if not spec_ready(template.spec, live.execution.tools, load_catalog()):
        raise HTTPException(409, "아직 준비 중인 템플릿입니다.")
    spec = await resolve_agent_refs(session, template.spec, user.login_id)
    graph = live.execution.build(spec)
    thread = f"preview-{uuid4()}"
    context = RunContext(await principal_for(session, user), session_id=thread, run_id=thread)
    live.start_test(thread, TestThread(user.id, template.id, context, spec), graph, body.message)
    return {"thread_id": thread}


@router.post("/agents/{agent_id}/template", status_code=201)
async def submit_agent_template(agent_id: int, user: CurrentUser, session: Database, request: Request):
    agent = await session.get(Agent, agent_id)
    if agent is None or agent.owner_user_id != user.id or agent.status != "active":
        raise HTTPException(404, "템플릿으로 등록할 에이전트가 없습니다.")
    published = await session.scalar(select(AgentVersion.spec).where(AgentVersion.agent_id == agent_id)
                                     .order_by(AgentVersion.version_no.desc()).limit(1))
    if published is None:
        raise HTTPException(409, "배포한 에이전트만 템플릿으로 등록할 수 있습니다.")
    spec = draft_from_published(published)
    icon = await _icon(agent.name, agent.description, None, spec, user, session, request)
    template = AgentTemplate(name=agent.name, description=agent.description, spec=_with_icon(spec, icon),
                             enabled=False, department_id=user.dept_id, updated_by=user.id)
    session.add(template)
    await session.flush()
    await session.refresh(template)
    (result,) = await templates_out(session, request, [template])
    await session.commit()
    return result


@router.get("/admin/templates")
async def admin_templates(_admin: Admin, session: Database, request: Request):
    rows = (await session.scalars(select(AgentTemplate).order_by(AgentTemplate.display_order, AgentTemplate.id))).all()
    return await templates_out(session, request, rows)


async def _apply(template: AgentTemplate, body: TemplateIn, user: User, session: Database, request: Request) -> None:
    if body.department_id is not None and await session.get(Dept, body.department_id) is None:
        raise HTTPException(422, "공개할 부서를 찾을 수 없습니다.")
    old, spec = template.spec or {}, new_spec(body.name, without_icon(body.spec))
    icon = old.get(ICON_KEY)  # 이름·설명·예시·도구가 그대로면 이전 아이콘을 쓰고, 바뀌었거나 없으면 새로 고른다
    if icon is None or (icon_inputs(template.name, template.description, template.example, old)
                        != icon_inputs(body.name, body.description, body.example, spec)):
        icon = await _icon(body.name, body.description, body.example, spec, user, session, request)
    template.name, template.description, template.example = body.name, body.description, body.example
    template.spec, template.enabled = _with_icon(spec, icon), body.enabled
    template.updated_by, template.updated_at = user.id, datetime.now(timezone.utc)
    for key in ("category", "department_id", "display_order", "recommended", "banner"):
        if key in body.model_fields_set:
            setattr(template, key, getattr(body, key))


def _audit(session: Database, user: User, template: AgentTemplate, event_type: str) -> None:
    session.add(AuditLog(event_type=event_type, user_id=user.id, target_type="agent_template", target_id=template.id,
                         context={"name": template.name, "enabled": template.enabled,
                                  "department_id": template.department_id}))


@router.post("/admin/templates", status_code=201)
async def create_template(body: TemplateIn, _admin: Admin, user: CurrentUser, session: Database, request: Request):
    template = AgentTemplate()
    await _apply(template, body, user, session, request)
    session.add(template)
    await session.flush()
    _audit(session, user, template, "template_created")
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
    await _apply(template, body, user, session, request)
    _audit(session, user, template, "template_changed")
    (out,) = await templates_out(session, request, [template])
    await session.commit()
    return out


@router.delete("/admin/templates/{template_id}", status_code=204)
async def delete_template(template_id: int, _admin: Admin, user: CurrentUser, session: Database):
    template = await _template(session, template_id)
    _audit(session, user, template, "template_deleted")
    await session.delete(template)
    await session.commit()
    return Response(status_code=204)
