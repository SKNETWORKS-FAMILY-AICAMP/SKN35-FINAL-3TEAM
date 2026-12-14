from datetime import date, datetime, time, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_, select

from app.routers.auth import CurrentUser, Database
from db.models import Agent, AuditLog, Dept, PolicyRule, User, UserRole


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
