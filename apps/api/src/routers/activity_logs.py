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


class DashboardLeader(BaseModel):
    name: str
    runs: int


class DashboardAgent(DashboardLeader):
    creator_name: str | None


class DashboardDay(BaseModel):
    day: date
    runs: int


class DashboardDepartment(BaseModel):
    dept_name: str
    runs: int
    agents: list[DashboardLeader]


class DashboardSummary(BaseModel):
    member_count: int
    active_members: int
    chat_runs: int
    approved_shares: int
    top_agent: DashboardAgent | None
    top_member: DashboardLeader | None
    daily: list[DashboardDay]
    days: int = 30
    top_agents: list[DashboardAgent] = []
    departments: list[DashboardDepartment] = []


SUMMARY_SQL = """
    WITH recent AS (
        SELECT c.user_id, c.agent_id, c.agent_removed,
               CAST(r.started_at AT TIME ZONE 'Asia/Seoul' AS date) AS day
        FROM agent_run r
        JOIN chat_session c ON c.id = r.session_id
        WHERE r.started_at >= :start AND r.started_at < :end
    ),
    agent_rank AS (
        SELECT agent_id, count(*) AS runs
        FROM recent
        WHERE NOT agent_removed
        GROUP BY agent_id
        ORDER BY runs DESC, agent_id NULLS LAST
        LIMIT 1
    ),
    member_rank AS (
        SELECT user_id, count(*) AS runs
        FROM recent
        GROUP BY user_id
        ORDER BY runs DESC, user_id
        LIMIT 1
    ),
    daily AS (
        SELECT day, count(*) AS runs FROM recent GROUP BY day
    ),
    agent_counts AS (
        SELECT agent_id, count(*) AS runs
        FROM recent
        WHERE NOT agent_removed
        GROUP BY agent_id
        ORDER BY runs DESC, agent_id NULLS LAST
        LIMIT 5
    ),
    dept_agent AS (
        SELECT u.dept_id,
               CASE WHEN r.agent_removed THEN '삭제된 에이전트'
                    ELSE COALESCE(g.name, '기본 에이전트') END AS agent_name,
               count(*) AS runs
        FROM recent r
        LEFT JOIN users u ON u.id = r.user_id
        LEFT JOIN agent g ON g.id = r.agent_id
        GROUP BY 1, 2
    ),
    dept_total AS (
        SELECT dept_id, sum(runs)::int AS runs,
               jsonb_agg(jsonb_build_object('name', agent_name, 'runs', runs)
                         ORDER BY runs DESC, agent_name) AS agents
        FROM dept_agent
        GROUP BY dept_id
    )
    SELECT (SELECT count(*) FROM users) AS member_count,
           (SELECT count(DISTINCT user_id) FROM recent) AS active_members,
           (SELECT count(*) FROM recent) AS chat_runs,
           (SELECT count(*) FROM agent_share_request
            WHERE status = 'approved' AND decided_at >= :start AND decided_at < :end) AS approved_shares,
           (SELECT jsonb_build_object('name', COALESCE(g.name, '기본 에이전트'), 'runs', a.runs,
                                      'creator_name', creator.name)
            FROM agent_rank a
            LEFT JOIN agent g ON g.id = a.agent_id
            LEFT JOIN users creator ON creator.id = g.owner_user_id) AS top_agent,
           (SELECT jsonb_build_object('name', u.name, 'runs', m.runs)
            FROM member_rank m JOIN users u ON u.id = m.user_id) AS top_member,
           (SELECT jsonb_agg(jsonb_build_object('day', days.day, 'runs', COALESCE(daily.runs, 0))
                             ORDER BY days.day)
            FROM (SELECT CAST(:first_day AS date) + i AS day
                  FROM generate_series(0, CAST(:last_offset AS int)) AS series(i)) days
            LEFT JOIN daily ON daily.day = days.day) AS daily,
           (SELECT COALESCE(jsonb_agg(jsonb_build_object('name', COALESCE(g.name, '기본 에이전트'),
                                                         'runs', a.runs, 'creator_name', creator.name)
                                      ORDER BY a.runs DESC, a.agent_id NULLS LAST), '[]'::jsonb)
            FROM agent_counts a
            LEFT JOIN agent g ON g.id = a.agent_id
            LEFT JOIN users creator ON creator.id = g.owner_user_id) AS top_agents,
           (SELECT COALESCE(jsonb_agg(jsonb_build_object('dept_name', COALESCE(d.name, '부서 없음'),
                                                         'runs', t.runs, 'agents', t.agents)
                                      ORDER BY t.runs DESC, d.name), '[]'::jsonb)
            FROM dept_total t
            LEFT JOIN dept d ON d.id = t.dept_id) AS departments
"""


@router.get("/summary", response_model=DashboardSummary)
async def activity_summary(days: Annotated[int, Query(ge=7, le=90)] = 30) -> DashboardSummary:
    today = datetime.now(KST).date()
    first_day = today - timedelta(days=days - 1)
    params = {
        "first_day": first_day,
        "last_offset": days - 1,
        "start": datetime.combine(first_day, time.min, KST),
        "end": datetime.combine(today + timedelta(days=1), time.min, KST),
    }
    async with session_scope() as session:
        row = (await session.execute(text(SUMMARY_SQL), params)).mappings().one()
    return DashboardSummary.model_validate({**row, "days": days})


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
