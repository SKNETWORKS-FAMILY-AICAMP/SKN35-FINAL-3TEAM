"""Read-only administrator view of stored audit events and chat runs."""

from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import text

from db.engine import session_scope
from routers.page_permissions import admin_user

router = APIRouter(prefix="/api/admin/activity-logs", tags=["activity logs"], dependencies=[Depends(admin_user)])
KST = timezone(timedelta(hours=9))
PAGE_SIZE = 50


class ActivityLog(BaseModel):
    log_id: str
    occurred_at: datetime
    user_id: str | None
    user_name: str | None
    department: str | None
    event: str
    target: str | None
    scope: str | None
    result: str | None


class ActivityPage(BaseModel):
    items: list[ActivityLog]
    has_next: bool


LOGS_SQL = """
    WITH events AS (
        SELECT 'audit:' || a.id AS log_id, a.ts AS occurred_at, a.user_id,
               CASE WHEN jsonb_typeof(a.principal_snapshot -> 'dept_id') = 'number'
                    THEN (a.principal_snapshot ->> 'dept_id')::bigint END AS logged_dept_id,
               a.event_type AS event,
               COALESCE(CASE WHEN a.event_type IN ('agent_share', 'agent_create', 'agent_delete')
                             THEN a.arguments ->> 'agent_name' END, a.tool_name, a.target_type) AS target,
               CASE WHEN a.event_type = 'agent_share' THEN a.arguments ->> 'scope' END AS scope,
               COALESCE(CASE WHEN a.event_type IN ('agent_share', 'agent_create', 'agent_delete')
                             THEN a.arguments ->> 'outcome' END,
                        CASE WHEN a.tool_ok OR a.event_type IN ('login', 'logout') THEN 'success'
                             WHEN NOT a.tool_ok OR a.event_type = 'login_failed' THEN 'failure' END,
                        a.approval, a.decision) AS result
        FROM audit_log a
        UNION ALL
        SELECT 'chat:' || r.id, r.started_at, c.user_id, NULL::bigint, 'chat_run',
               g.name, NULL::text, r.stop_reason
        FROM agent_run r
        JOIN chat_session c ON c.id = r.session_id
        LEFT JOIN agent g ON g.id = c.agent_id
    )
    SELECT e.log_id, e.occurred_at, u.login_id AS user_id, u.name AS user_name,
           d.name AS department, e.event, e.target, e.scope, e.result
    FROM events e
    LEFT JOIN users u ON u.id = e.user_id
    LEFT JOIN dept d ON d.id = COALESCE(e.logged_dept_id, u.dept_id)
"""


@router.get("", response_model=ActivityPage)
async def list_activity(
    start: date | None = None,
    end: date | None = None,
    dept_id: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
    user_id: Annotated[str | None, Query(max_length=100)] = None,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
) -> ActivityPage:
    if start and end and start > end:
        raise HTTPException(422, "시작일은 종료일보다 늦을 수 없습니다.")
    conditions = []
    params = {"limit": PAGE_SIZE + 1, "offset": (page - 1) * PAGE_SIZE}
    if start:
        conditions.append("e.occurred_at >= :start")
        params["start"] = datetime.combine(start, time.min, KST)
    if end and end < date.max:
        conditions.append("e.occurred_at < :end")
        params["end"] = datetime.combine(end + timedelta(days=1), time.min, KST)
    if dept_id is not None:
        conditions.append("d.id = :dept_id")
        params["dept_id"] = dept_id
    if user_id:
        conditions.append("u.login_id = :login_id")
        params["login_id"] = user_id
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    query = LOGS_SQL + where + " ORDER BY e.occurred_at DESC, e.log_id DESC LIMIT :limit OFFSET :offset"
    async with session_scope() as session:
        rows = (await session.execute(text(query), params)).mappings().all()
    return ActivityPage(items=[ActivityLog.model_validate(dict(row)) for row in rows[:PAGE_SIZE]],
                        has_next=len(rows) > PAGE_SIZE)
