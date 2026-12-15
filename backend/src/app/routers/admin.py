from datetime import date, datetime, time, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from app.routers.auth import CurrentUser, Database
from app.services import page_permissions
from app.services.mcp_servers import McpHub
from db.models import Agent, AuditLog, Dept, PolicyRule, User, UserRole
from permission.checker import validate_rules
from permission.store import rule_from_row


async def require_admin(user: CurrentUser, session: Database):
    if await session.get(UserRole, ("admin", user.id)) is None:
        raise HTTPException(403, "관리자만 사용할 수 있습니다.")


router = APIRouter(prefix="/api", tags=["admin"], dependencies=[Depends(require_admin)])


@router.get("/users")
async def list_users(session: Database, q: str = ""):
    users = await session.execute(select(User.id, User.name, Dept.name).join(Dept, Dept.id == User.dept_id).where(
        User.is_active, or_(User.name.contains(q, autoescape=True), User.login_id.contains(q, autoescape=True)),
    ).order_by(User.id).limit(100))
    return [{"id": user_id, "name": name, "dept_name": department} for user_id, name, department in users]


@router.get("/admin/policy-rules")
async def policy_rules(session: Database):
    return (await session.scalars(select(PolicyRule).order_by(PolicyRule.priority, PolicyRule.policy_rule_id))).all()


class ConditionIn(BaseModel):
    attr: str = Field(min_length=1, max_length=100)
    op: str
    value: str | int | float | bool | list | None = None
    value_from: str | None = Field(default=None, max_length=100)


class PolicyRuleIn(BaseModel):
    policy_rule_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
    priority: int = Field(ge=0, le=100000)
    tool: str = Field(min_length=1, max_length=100)
    decision: Literal["allow", "deny", "ask"]
    roles: list[str] = Field(default_factory=list)
    conditions: list[ConditionIn] | None = None
    reason: str | None = Field(default=None, max_length=2000)
    enabled: bool = True


def _apply_rule(row: PolicyRule, body: PolicyRuleIn) -> None:
    row.priority, row.tool, row.decision = body.priority, body.tool, body.decision
    row.roles = list(dict.fromkeys(r.strip() for r in body.roles if r.strip()))
    row.conditions = [c.model_dump(exclude_none=True) for c in body.conditions] if body.conditions else None
    row.reason, row.enabled = (body.reason or "").strip() or None, body.enabled
    try:
        validate_rules([rule_from_row(row)])  # 권한 검사기가 읽을 때와 같은 검사 (연산자·경로·이유)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


def _rules_changed(request: Request) -> None:
    """권한 검사기 캐시를 비워 바로 반영한다 (없으면 policy_cache_seconds 뒤에 반영)."""
    checker = getattr(request.app.state, "policy_checker", None)
    if checker is not None and hasattr(checker, "invalidate"):
        checker.invalidate()


@router.post("/admin/policy-rules", status_code=201)
async def create_policy_rule(body: PolicyRuleIn, session: Database, request: Request):
    if await session.get(PolicyRule, body.policy_rule_id) is not None:
        raise HTTPException(409, "같은 id 의 규칙이 있습니다.")
    row = PolicyRule(policy_rule_id=body.policy_rule_id)
    _apply_rule(row, body)
    session.add(row)
    await session.commit()
    _rules_changed(request)
    return row


@router.put("/admin/policy-rules/{rule_id}")
async def update_policy_rule(rule_id: str, body: PolicyRuleIn, session: Database, request: Request):
    row = await session.get(PolicyRule, rule_id)
    if row is None:
        raise HTTPException(404, "규칙이 없습니다.")
    if body.policy_rule_id != rule_id:
        raise HTTPException(422, "규칙 id 는 바꿀 수 없습니다.")
    _apply_rule(row, body)
    await session.commit()
    _rules_changed(request)
    return row


@router.delete("/admin/policy-rules/{rule_id}", status_code=204)
async def delete_policy_rule(rule_id: str, session: Database, request: Request):
    row = await session.get(PolicyRule, rule_id)
    if row is None:
        raise HTTPException(404, "규칙이 없습니다.")
    await session.delete(row)
    await session.commit()
    _rules_changed(request)


# ── 화면 권한 ──

class PagePermissionIn(BaseModel):
    grades: list[int]


@router.get("/admin/page-permissions")
async def page_permission_table(session: Database):
    return await page_permissions.table(session)


@router.put("/admin/page-permissions/{key}")
async def set_page_permission(key: str, body: PagePermissionIn, session: Database, user: CurrentUser):
    try:
        return await page_permissions.set_grades(session, key, body.grades, user)
    except KeyError as error:
        raise HTTPException(404, "없는 권한 항목입니다.") from error


@router.get("/admin/audit-logs")
async def audit_logs(
    session: Database, user_id: int | None = None, tool_name: str | None = None, decision: str | None = None,
    start: Annotated[date | None, Query(alias="from")] = None,
    end: Annotated[date | None, Query(alias="to")] = None,
    cursor: Annotated[int | None, Query(gt=0)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    zone = ZoneInfo("Asia/Seoul")
    query = (select(AuditLog, User.name, Dept.name, Agent.name)
             .outerjoin(User, User.id == AuditLog.user_id).outerjoin(Dept, Dept.id == User.dept_id)
             .outerjoin(Agent, Agent.id == AuditLog.agent_id))
    filters = {
        AuditLog.user_id: user_id, AuditLog.tool_name: tool_name, AuditLog.decision: decision,
    }
    query = query.where(*(column == value for column, value in filters.items() if value is not None))
    if start is not None:
        query = query.where(AuditLog.ts >= datetime.combine(start, time.min, zone))
    if end is not None and end < date.max:
        query = query.where(AuditLog.ts < datetime.combine(end + timedelta(days=1), time.min, zone))
    if cursor is not None:
        query = query.where(AuditLog.id < cursor)
    rows = (await session.execute(query.order_by(AuditLog.id.desc()).limit(limit + 1))).all()
    items = [{
        "id": log.id, "event_type": log.event_type, "ts": log.ts,
        "user": {"id": log.user_id, "name": name or (log.principal_snapshot or {}).get("user_id", str(log.user_id)),
                 "dept_name": dept}, "agent_id": log.agent_id, "agent_name": agent,
        "session_id": log.session_id, "run_id": log.run_id, "tool_name": log.tool_name,
        "arguments": log.arguments, "context": log.context, "decision": log.decision, "reason": log.reason,
        "rule_id": log.rule_id, "approval": log.approval, "executed": log.executed, "tool_ok": log.tool_ok,
    } for log, name, dept, agent in rows[:limit]]
    return {"items": items, "next_cursor": str(items[-1]["id"]) if len(rows) > limit else None}


# ── MCP 서버 ──

class McpToolIn(BaseModel):
    id: str
    effect: Literal["read", "write", "send"] | None = None
    enabled: bool | None = None


class McpServerIn(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    label: str = Field(min_length=1, max_length=100)
    url: str = Field(default="", max_length=500)
    token_env: str | None = Field(default=None, pattern=r"^[A-Z][A-Z0-9_]{0,99}$")
    enabled: bool = True
    tools: list[McpToolIn] | None = None


def _hub(request: Request) -> McpHub:
    hub = getattr(request.app.state, "mcp_hub", None)
    if hub is None:
        raise HTTPException(503, "툴 실행 환경이 준비되지 않았습니다.")
    return hub


@router.get("/admin/mcp-servers")
async def mcp_servers(request: Request):
    return await _hub(request).list()


@router.post("/admin/mcp-servers", status_code=201)
async def create_mcp_server(body: McpServerIn, request: Request, user: CurrentUser):
    return await _hub(request).create(body.model_dump(exclude_none=True), user)


@router.put("/admin/mcp-servers/{server_id}")
async def update_mcp_server(server_id: str, body: McpServerIn, request: Request, user: CurrentUser):
    return await _hub(request).update(server_id, body.model_dump(exclude_none=True), user)


@router.delete("/admin/mcp-servers/{server_id}", status_code=204)
async def delete_mcp_server(server_id: str, request: Request):
    await _hub(request).delete(server_id)


@router.post("/admin/mcp-servers/{server_id}/refresh")
async def refresh_mcp_server(server_id: str, request: Request):
    return await _hub(request).refresh(server_id)
