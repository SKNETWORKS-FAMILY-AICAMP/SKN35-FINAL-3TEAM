import asyncio
import csv
import secrets
from datetime import date, datetime, time, timedelta, timezone
from io import StringIO
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

import yaml
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError

from app.routers.auth import CurrentUser, Database
from app.services.auth import token_digest
from app.services.mcp_registry import BUILTIN, as_registered_tools, probe, profiles
from app.services.screen_access import screen_permissions
from core.tools.catalog import CONFIG
from db.models import (
    Agent, AgentShareRequest, ApprovalRequest, AuditLog, Dept, McpProbe, McpRegistration, PasswordReset,
    PolicyRule, ScreenRole, ScreenRoleAssignment, User, UserRole, WorkflowRun,
)
from permission.checker import validate_rules
from permission.contracts import ConditionOp
from permission.store import rule_from_row


async def require_admin(user: CurrentUser, session: Database, request: Request):
    if await session.get(UserRole, ("admin", user.id)) is not None:
        return
    read_only = {"/api/admin/dashboard": "dashboard", "/api/admin/audit-logs": "audit",
                 "/api/admin/policy-rules": "policy"}
    screen = read_only.get(request.scope["route"].path)
    if request.method == "GET" and screen is not None:
        if (await screen_permissions(session, user.id)).get(screen) in ("read", "write"):
            return
    raise HTTPException(403, "관리자만 사용할 수 있습니다.")


router = APIRouter(prefix="/api", tags=["admin"], dependencies=[Depends(require_admin)])


@router.get("/admin/dashboard")
async def dashboard(session: Database, days: Annotated[int, Query(ge=1, le=31)] = 7, export_csv: bool = False):
    zone = ZoneInfo("Asia/Seoul")
    end = datetime.now(zone).date()
    start = end - timedelta(days=days - 1)
    lower = datetime.combine(start, time.min, zone)
    upper = datetime.combine(end + timedelta(days=1), time.min, zone)
    decision_rows = await session.execute(
        select(AuditLog.decision, func.count()).where(
            AuditLog.ts >= lower, AuditLog.ts < upper, AuditLog.decision.is_not(None),
        ).group_by(AuditLog.decision)
    )
    run_day = func.date(func.timezone("Asia/Seoul", WorkflowRun.started_at))
    run_rows = await session.execute(
        select(run_day, WorkflowRun.status, func.count()).where(WorkflowRun.started_at >= lower,
            WorkflowRun.started_at < upper, WorkflowRun.trigger != "test").group_by(run_day, WorkflowRun.status)
    )
    daily = {start + timedelta(days=index): {} for index in range(days)}
    for day, status, count in run_rows:
        daily[day][status] = count
    previous_lower = lower - timedelta(days=days)
    agent_day = func.date(func.timezone("Asia/Seoul", AuditLog.ts))
    agent_rows = await session.execute(select(agent_day, AuditLog.tool_ok, func.count()).where(
        AuditLog.event_type == "agent_run_finished", AuditLog.ts >= previous_lower, AuditLog.ts < upper,
    ).group_by(agent_day, AuditLog.tool_ok))
    agent_daily = {day: {"completed": 0, "failed": 0} for day in daily}
    previous_agents = 0
    for day, ok, count in agent_rows:
        if day < start:
            previous_agents += count
        else:
            agent_daily[day]["completed" if ok else "failed"] += count
    previous_workflows = await session.scalar(select(func.count()).select_from(WorkflowRun).where(
        WorkflowRun.started_at >= previous_lower, WorkflowRun.started_at < lower, WorkflowRun.trigger != "test",
        WorkflowRun.status.in_(("completed", "failed")),
    ))
    successes = sum(counts.get("completed", 0) for counts in daily.values()) + sum(
        counts["completed"] for counts in agent_daily.values())
    failures = sum(counts.get("failed", 0) for counts in daily.values()) + sum(
        counts["failed"] for counts in agent_daily.values())
    if export_csv:
        output = StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(("date", "agent_completed", "agent_failed", "workflow_completed", "workflow_failed"))
        for day, counts in daily.items():
            writer.writerow((day, agent_daily[day]["completed"], agent_daily[day]["failed"],
                             counts.get("completed", 0), counts.get("failed", 0)))
        return Response("\ufeff" + output.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="usage-report.csv"'})
    pending_execution, oldest_execution = (await session.execute(
        select(func.count(), func.min(ApprovalRequest.created_at)).where(ApprovalRequest.status == "pending")
    )).one()
    pending_share, oldest_share = (await session.execute(
        select(func.count(), func.min(AgentShareRequest.requested_at)).where(AgentShareRequest.status == "pending")
    )).one()
    active_users = await session.scalar(select(func.count()).select_from(User).where(User.is_active))
    recently_signed_in = await session.scalar(select(func.count()).select_from(User).where(
        User.is_active, User.last_login_at >= lower, User.last_login_at < upper,
    ))
    return {"from": start, "to": end, "enabled_users": active_users,
            "users_signed_in_during_period": recently_signed_in,
            "policy_decisions": dict(decision_rows.all()),
            "daily_workflow_runs": [{"date": day, "by_status": counts} for day, counts in daily.items()],
            "daily_agent_runs": [{"date": day, "by_status": counts} for day, counts in agent_daily.items()],
            "executions": {"completed": successes, "failed": failures, "previous_total": previous_agents + previous_workflows,
                           "success_rate": successes / (successes + failures) if successes + failures else None},
            "pending_approvals": {"execution": pending_execution, "share": pending_share,
                                  "oldest_at": min((ts for ts in (oldest_execution, oldest_share) if ts), default=None)}}


@router.get("/admin/roles")
async def list_roles(session: Database):
    rows = await session.execute(select(UserRole.role, func.count()).select_from(UserRole)
                                 .join(User, User.id == UserRole.user_id)
                                 .where(User.is_active).group_by(UserRole.role).order_by(UserRole.role))
    builtin = dict(rows.all())
    custom = await session.execute(
        select(ScreenRole.name, func.count(User.id)).select_from(ScreenRole)
        .outerjoin(ScreenRoleAssignment, ScreenRoleAssignment.role == ScreenRole.name)
        .outerjoin(User, (User.id == ScreenRoleAssignment.user_id) & User.is_active)
        .where(ScreenRole.name.not_in(("admin", "member", "dept_head"))).group_by(ScreenRole.name)
    )
    return [{"role": role, "active_user_count": count} for role, count in sorted({**builtin, **dict(custom.all())}.items())]


@router.get("/admin/mcp-servers")
async def mcp_servers(session: Database):
    settings = yaml.safe_load((CONFIG / "tools.yaml").read_text(encoding="utf-8"))["mcp_servers"]
    configured = profiles()
    rows = list(await session.scalars(select(McpRegistration).order_by(McpRegistration.name)))
    servers = [(name, prefix, settings[name]["enabled"]) for name, prefix in BUILTIN.items()]
    servers.extend((row.name, configured.get(row.profile, ""), True) for row in rows)
    results = await asyncio.gather(*(probe(prefix, enabled=enabled) for _, prefix, enabled in servers))
    items = []
    for (name, _, _), (result, _) in zip(servers, results, strict=True):
        items.append({"id": name, **result})
        session.add(McpProbe(server_name=name, status=result["status"], latency_ms=result["latency_ms"],
                             checked_at=result["checked_at"]))
    await session.commit()
    return items


class McpRegistrationIn(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")
    profile: str = Field(min_length=1, max_length=50)


@router.get("/admin/mcp-servers/profiles")
async def mcp_profiles():
    return {"profiles": sorted(profiles())}


@router.post("/admin/mcp-servers", status_code=201)
async def register_mcp(body: McpRegistrationIn, user: CurrentUser, session: Database, request: Request):
    prefix = profiles().get(body.profile)
    if not prefix:
        raise HTTPException(422, "배포 설정에서 허용한 MCP 프로필을 선택해 주세요.")
    if body.name in BUILTIN or await session.get(McpRegistration, body.name) is not None:
        raise HTTPException(409, "이미 존재하는 MCP 서버 이름입니다.")
    execution = getattr(request.app.state, "agent_execution", None)
    if execution is None:
        raise HTTPException(503, "도구 실행 환경이 준비되지 않았습니다.")
    result, published = await probe(prefix)
    if result["status"] != "connected":
        raise HTTPException(502, "MCP 서버에 연결할 수 없습니다.")
    tools = as_registered_tools(body.name, prefix, published)
    if execution.tools.keys() & tools.keys():
        raise HTTPException(409, "기존 도구와 이름이 겹칩니다.")
    session.add(McpRegistration(name=body.name, profile=body.profile, registered_by=user.id))
    session.add(McpProbe(server_name=body.name, status=result["status"], latency_ms=result["latency_ms"],
                         checked_at=result["checked_at"]))
    session.add(AuditLog(event_type="mcp_registered", user_id=user.id, context={"name": body.name}))
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(409, "이미 존재하는 MCP 서버 이름입니다.") from error
    execution.tools.update(tools)
    return {"id": body.name, **result}


@router.get("/admin/mcp-servers/{server_id}/history")
async def mcp_history(server_id: str, session: Database, limit: Annotated[int, Query(ge=1, le=200)] = 50):
    if server_id not in BUILTIN and await session.get(McpRegistration, server_id) is None:
        raise HTTPException(404, "MCP 서버를 찾을 수 없습니다.")
    return list(await session.scalars(select(McpProbe).where(McpProbe.server_name == server_id)
                                      .order_by(McpProbe.id.desc()).limit(limit)))


@router.post("/admin/mcp-servers/{server_id}/reconnect")
async def reconnect_mcp(server_id: str, session: Database, request: Request):
    if server_id in BUILTIN:
        settings = yaml.safe_load((CONFIG / "tools.yaml").read_text(encoding="utf-8"))["mcp_servers"]
        prefix = BUILTIN[server_id]
        enabled = settings[server_id]["enabled"]
        registration = None
    else:
        registration = await session.get(McpRegistration, server_id)
        if registration is None:
            raise HTTPException(404, "MCP 서버를 찾을 수 없습니다.")
        prefix = profiles().get(registration.profile, "")
        enabled = True
    result, published = await probe(prefix, enabled=enabled)
    execution = getattr(request.app.state, "agent_execution", None)
    if registration is not None and execution is not None and result["status"] == "connected":
        for name, tool in as_registered_tools(server_id, prefix, published).items():
            execution.tools.setdefault(name, tool)
    session.add(McpProbe(server_name=server_id, status=result["status"], latency_ms=result["latency_ms"],
                         checked_at=result["checked_at"]))
    await session.commit()
    return {"id": server_id, **result}


@router.get("/users")
async def list_users(session: Database, q: str = ""):
    users = await session.execute(select(User.id, User.name, Dept.name).join(Dept, Dept.id == User.dept_id).where(
        User.is_active, or_(User.name.contains(q, autoescape=True), User.login_id.contains(q, autoescape=True)),
    ).order_by(User.id).limit(100))
    return [{"id": user_id, "name": name, "dept_name": department} for user_id, name, department in users]


@router.post("/admin/users/{user_id}/password-reset", status_code=201)
async def issue_password_reset(user_id: int, actor: CurrentUser, session: Database, response: Response):
    user = await session.get(User, user_id, with_for_update=True)
    if user is None or not user.is_active:
        raise HTTPException(404, "활성 사용자를 찾을 수 없습니다.")
    if user.id != actor.id and await session.get(UserRole, ("admin", user.id)) is not None:
        raise HTTPException(403, "다른 관리자 계정의 재설정 코드를 발급할 수 없습니다.")
    now = datetime.now(timezone.utc)
    expires = now + timedelta(minutes=15)
    token = secrets.token_urlsafe(32)
    await session.execute(delete(PasswordReset).where(PasswordReset.user_id == user_id))
    session.add(PasswordReset(token_hash=token_digest(token), user_id=user_id, expires_at=expires))
    session.add(AuditLog(event_type="password_reset_issued", user_id=actor.id, target_type="user", target_id=user_id))
    await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"token": token, "expires_at": expires}


@router.get("/admin/policy-rules")
async def policy_rules(session: Database, enabled: bool | None = None):
    query = select(PolicyRule)
    if enabled is not None:
        query = query.where(PolicyRule.enabled == enabled)
    return (await session.scalars(query.order_by(PolicyRule.priority, PolicyRule.policy_rule_id))).all()


class PolicyEnabledIn(BaseModel):
    enabled: bool


class PolicyConditionIn(BaseModel):
    attr: str = Field(min_length=1, max_length=200)
    op: ConditionOp
    value: Any = None
    value_from: str | None = Field(default=None, max_length=200)


class PolicyIn(BaseModel):
    priority: int = Field(ge=0, le=100000)
    tool: str = Field(min_length=1, max_length=100)
    decision: Literal["allow", "deny", "ask"]
    mode: Literal["enforce", "observe", "mask"] = "enforce"
    roles: list[Annotated[str, Field(min_length=1, max_length=50)]] = Field(default_factory=list, max_length=30)
    conditions: list[PolicyConditionIn] = Field(default_factory=list, max_length=30)
    reason: str | None = Field(default=None, max_length=2000)
    enabled: bool = True


class PolicyCreateIn(PolicyIn):
    policy_rule_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")


async def save_rule(rule: PolicyRule, body: PolicyIn, actor: User, session: Database):
    for key, value in body.model_dump().items():
        setattr(rule, key, value)
    try:
        validate_rules([rule_from_row(rule)])
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    session.add(rule)
    session.add(AuditLog(event_type="policy_changed", user_id=actor.id, rule_id=rule.policy_rule_id))
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(409, "정책 ID가 이미 쓰이고 있습니다.") from error
    return rule


@router.post("/admin/policy-rules", status_code=201)
async def create_policy_rule(body: PolicyCreateIn, actor: CurrentUser, session: Database):
    return await save_rule(PolicyRule(policy_rule_id=body.policy_rule_id), body, actor, session)


@router.put("/admin/policy-rules/{rule_id}")
async def update_policy_rule(rule_id: str, body: PolicyIn, actor: CurrentUser, session: Database):
    rule = await session.get(PolicyRule, rule_id, with_for_update=True)
    if rule is None:
        raise HTTPException(404, "정책 규칙을 찾을 수 없습니다.")
    return await save_rule(rule, body, actor, session)


@router.patch("/admin/policy-rules/{rule_id}")
async def set_policy_enabled(rule_id: str, body: PolicyEnabledIn, session: Database):
    rule = await session.get(PolicyRule, rule_id)
    if rule is None:
        raise HTTPException(404, "정책 규칙을 찾을 수 없습니다.")
    rule.enabled = body.enabled
    await session.commit()
    return {"policy_rule_id": rule_id, "enabled": body.enabled}


def _csv_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


@router.get("/admin/audit-logs")
async def audit_logs(
    session: Database, user_id: int | None = None, tool_name: str | None = None, decision: str | None = None,
    start: Annotated[date | None, Query(alias="from")] = None,
    end: Annotated[date | None, Query(alias="to")] = None,
    cursor: Annotated[int | None, Query(gt=0)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    q: Annotated[str, Query(max_length=200)] = "",
    event_type: Annotated[str | None, Query(max_length=30)] = None,
    tool_ok: bool | None = None,
    export_csv: bool = False,
):
    if start is not None and end is not None and start > end:
        raise HTTPException(422, "시작 날짜는 종료 날짜보다 늦을 수 없습니다.")
    zone = ZoneInfo("Asia/Seoul")
    query = (select(AuditLog, User.name, Dept.name, Agent.name)
             .outerjoin(User, User.id == AuditLog.user_id).outerjoin(Dept, Dept.id == User.dept_id)
             .outerjoin(Agent, Agent.id == AuditLog.agent_id))
    filters = {
        AuditLog.user_id: user_id, AuditLog.tool_name: tool_name, AuditLog.decision: decision,
        AuditLog.event_type: event_type, AuditLog.tool_ok: tool_ok,
    }
    query = query.where(*(column == value for column, value in filters.items() if value is not None))
    if search := q.strip():
        query = query.where(or_(*(column.icontains(search, autoescape=True)
                                  for column in (User.name, User.login_id, Agent.name, AuditLog.tool_name))))
    if start is not None:
        query = query.where(AuditLog.ts >= datetime.combine(start, time.min, zone))
    if end is not None and end < date.max:
        query = query.where(AuditLog.ts < datetime.combine(end + timedelta(days=1), time.min, zone))
    if cursor is not None:
        query = query.where(AuditLog.id < cursor)
    query = query.order_by(AuditLog.id.desc())
    if export_csv:
        if start is None or end is None or (end - start).days > 30 or cursor is not None:
            raise HTTPException(422, "CSV는 커서 없이 최대 31일의 조회 기간을 지정해 주세요.")
        rows = (await session.execute(query.limit(10001))).all()
        if len(rows) > 10000:
            raise HTTPException(422, "CSV가 10,000행을 초과합니다. 조회 기간이나 필터를 좁혀 주세요.")
        output = StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(("id", "ts", "user_id", "user_name", "department", "agent", "event_type",
                         "tool_name", "decision", "rule_id", "tool_ok"))
        for log, name, dept, agent in rows:
            writer.writerow(_csv_cell(value) for value in (
                log.id, log.ts.isoformat(), log.user_id, name, dept, agent, log.event_type,
                log.tool_name, log.decision, log.rule_id, log.tool_ok,
            ))
        return Response("\ufeff" + output.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="audit-logs.csv"'})
    rows = (await session.execute(query.limit(limit + 1))).all()
    items = [{
        "id": log.id, "event_type": log.event_type, "ts": log.ts,
        "user": {"id": log.user_id, "name": name or (log.principal_snapshot or {}).get("user_id", str(log.user_id)),
                 "dept_name": dept}, "agent_id": log.agent_id, "agent_name": agent,
        "session_id": log.session_id, "run_id": log.run_id, "tool_name": log.tool_name,
        "arguments": log.arguments, "context": log.context, "decision": log.decision, "reason": log.reason,
        "rule_id": log.rule_id, "approval": log.approval, "executed": log.executed, "tool_ok": log.tool_ok,
    } for log, name, dept, agent in rows[:limit]]
    return {"items": items, "next_cursor": str(items[-1]["id"]) if len(rows) > limit else None}
