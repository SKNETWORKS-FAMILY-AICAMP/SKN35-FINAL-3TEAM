import csv
import secrets
from datetime import date, datetime, time, timedelta, timezone
from io import StringIO
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select, union_all
from sqlalchemy.exc import IntegrityError

from agents.deep.subagents import load_subagents
from app.routers.auth import CurrentUser, Database
from app.services.auth import token_digest
from app.services.mcp_servers import McpHub, profiles
from app.services.screen_access import screen_permissions
from app.settings import settings
from db.models import (
    MAX_GRADE, Agent, AgentShareRequest, AgentVersion, ApprovalRequest, AuditLog, Dept, PasswordReset, PolicyRule, ScreenRole,
    ScreenRoleAssignment, User, UserAdditionalDept, UserRole, WorkflowRun, WorkflowShareRequest,
)
from permission.checker import validate_rules
from permission.contracts import ADMIN, BUILTIN_ROLES, ConditionOp
from permission.store import rule_from_row


async def require_admin(user: CurrentUser, session: Database, request: Request):
    if await session.get(UserRole, (ADMIN, user.id)) is not None:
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
    zone = settings().timezone
    end = datetime.now(zone).date()
    start = end - timedelta(days=days - 1)
    lower = datetime.combine(start, time.min, zone)
    upper = datetime.combine(end + timedelta(days=1), time.min, zone)
    decision_rows = await session.execute(
        select(AuditLog.decision, func.count()).where(
            AuditLog.ts >= lower, AuditLog.ts < upper, AuditLog.decision.is_not(None),
        ).group_by(AuditLog.decision)
    )
    run_day = func.date(func.timezone(zone.key, WorkflowRun.started_at))
    workflow_finished = WorkflowRun.status.in_(("completed", "failed"))  # 실행 횟수는 끝난 것만 센다 (멈춘 것·아직 도는 것 제외)
    run_rows = await session.execute(
        select(run_day, WorkflowRun.status, func.count()).where(WorkflowRun.started_at >= lower,
            WorkflowRun.started_at < upper, WorkflowRun.trigger != "test").group_by(run_day, WorkflowRun.status)
    )
    daily = {start + timedelta(days=index): {} for index in range(days)}
    for day, status, count in run_rows:
        daily[day][status] = count
    previous_lower = lower - timedelta(days=days)
    agent_day = func.date(func.timezone(zone.key, AuditLog.ts))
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
        workflow_finished,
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
    pending_execution = await session.scalar(
        select(func.count()).select_from(ApprovalRequest).where(ApprovalRequest.status == "pending"))
    waiting = union_all(*(select(request.requested_at).where(request.status == "pending", request.requested_scope == "company")
                          for request in (AgentShareRequest, WorkflowShareRequest))).subquery()
    pending_share, oldest_share = (await session.execute(
        select(func.count(), func.min(waiting.c.requested_at)).select_from(waiting))).one()
    active_users = await session.scalar(select(func.count()).select_from(User).where(User.is_active))
    recently_signed_in = await session.scalar(select(func.count()).select_from(User).where(
        User.is_active, User.last_login_at >= lower, User.last_login_at < upper,
    ))
    in_period = (AuditLog.ts >= lower, AuditLog.ts < upper)
    # 사람·날짜별 실행: 이 기간 에이전트 실행 + 워크플로 실행(시험 제외)
    agent_user_day = select(AuditLog.user_id, agent_day, func.count()).where(
        AuditLog.event_type == "agent_run_finished", AuditLog.user_id.is_not(None), *in_period,
    ).group_by(AuditLog.user_id, agent_day)
    workflow_user_day = select(WorkflowRun.user_id, run_day, func.count().filter(workflow_finished)).where(
        WorkflowRun.started_at >= lower, WorkflowRun.started_at < upper, WorkflowRun.trigger != "test",
    ).group_by(WorkflowRun.user_id, run_day)
    runs_by_user: dict[int, int] = {}
    users_by_day: dict[date, set[int]] = {day: set() for day in daily}
    for query in (agent_user_day, workflow_user_day):
        for user_id, day, count in await session.execute(query):
            runs_by_user[user_id] = runs_by_user.get(user_id, 0) + count
            users_by_day[day].add(user_id)
    # 부서별 사용: 활성 구성원 중 이 기간에 한 번이라도 쓴 사람 (쓴 사람이 없는 부서도 보인다)
    by_dept: dict[str | None, dict] = {}
    for user_id, dept_name in await session.execute(
        select(User.id, Dept.name).outerjoin(Dept, Dept.id == User.dept_id).where(User.is_active)
    ):
        row = by_dept.setdefault(dept_name, {"members": 0, "users": 0, "runs": 0})
        row["members"] += 1
        if user_id in runs_by_user:
            row["users"] += 1
            row["runs"] += runs_by_user[user_id]
    dept_usage = sorted(({"dept_name": name, **row} for name, row in by_dept.items()),
                        key=lambda row: (-row["runs"], -row["members"], row["dept_name"] or ""))
    # 서브에이전트: 켜진 게시 에이전트의 최신 버전에 넣은 수(구성) + 이 기간 실행에서 실제로 맡긴 횟수(실행 기록 context)
    labels = {key: entry.label for key, entry in load_subagents().items()}
    subagents: dict[str, dict] = {}
    published = with_subagents = 0
    latest_specs = (select(AgentVersion.spec).join(Agent, Agent.id == AgentVersion.agent_id).where(Agent.status == "active")
                    .distinct(AgentVersion.agent_id).order_by(AgentVersion.agent_id, AgentVersion.version_no.desc()))
    for spec in await session.scalars(latest_specs):
        names = {str(item.get("name")) for item in (spec or {}).get("subagents") or [] if isinstance(item, dict) and item.get("name")}
        published += 1
        with_subagents += bool(names)
        for name in names:
            subagents.setdefault(name, {"agents": 0, "uses": 0})["agents"] += 1
    runs_with_subagents = 0
    for context in await session.scalars(select(AuditLog.context).where(
        AuditLog.event_type == "agent_run_finished", AuditLog.context.is_not(None), *in_period,
    )):
        used = [str(name) for name in (context or {}).get("subagents") or []]
        runs_with_subagents += bool(used)
        for name in used:
            subagents.setdefault(name, {"agents": 0, "uses": 0})["uses"] += 1
    subagent_usage = {
        "published_agents": published, "agents_with_subagents": with_subagents,
        "agent_runs": sum(counts["completed"] + counts["failed"] for counts in agent_daily.values()), "runs_with_subagents": runs_with_subagents,
        "items": sorted(({"name": name, "label": labels.get(name, name), **row} for name, row in subagents.items()),
                        key=lambda row: (-row["uses"], -row["agents"], row["label"])),
    }
    return {"from": start, "to": end, "enabled_users": active_users,
            "users_signed_in_during_period": recently_signed_in,
            "policy_decisions": dict(decision_rows.all()),
            "daily_workflow_runs": [{"date": day, "by_status": counts} for day, counts in daily.items()],
            "daily_agent_runs": [{"date": day, "by_status": counts} for day, counts in agent_daily.items()],
            "executions": {"completed": successes, "failed": failures, "previous_total": previous_agents + previous_workflows,
                           "success_rate": successes / (successes + failures) if successes + failures else None},
            "pending_approvals": {"execution": pending_execution, "share": pending_share,
                                  "share_oldest_at": oldest_share},
            "dept_usage": dept_usage,
            "subagent_usage": subagent_usage,
            "daily_users": [{"date": day, "users": len(users)} for day, users in users_by_day.items()]}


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
        .where(ScreenRole.name.not_in(BUILTIN_ROLES)).group_by(ScreenRole.name)
    )
    return [{"role": role, "active_user_count": count} for role, count in sorted({**builtin, **dict(custom.all())}.items())]


async def issue_reset_code(session: Database, user_id: int) -> tuple[str, datetime]:
    """비밀번호를 정하는 일회용 코드. 해시만 저장하고, 전에 준 코드는 못 쓰게 한다."""
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + settings().auth.password_reset
    await session.execute(delete(PasswordReset).where(PasswordReset.user_id == user_id))
    session.add(PasswordReset(token_hash=token_digest(token), user_id=user_id, expires_at=expires))
    return token, expires


@router.post("/admin/users/{user_id}/password-reset", status_code=201)
async def issue_password_reset(user_id: int, actor: CurrentUser, session: Database, response: Response):
    user = await session.get(User, user_id, with_for_update=True)
    if user is None or not user.is_active:
        raise HTTPException(404, "활성 사용자를 찾을 수 없습니다.")
    # 첫 비밀번호를 아직 안 정한 계정은 가로챌 것이 없으므로 관리자여도 코드를 다시 준다
    if user.id != actor.id and user.password_hash and await session.get(UserRole, (ADMIN, user.id)) is not None:
        raise HTTPException(403, "다른 관리자 계정의 재설정 코드를 발급할 수 없습니다.")
    token, expires = await issue_reset_code(session, user_id)
    session.add(AuditLog(event_type="password_reset_issued", user_id=actor.id, target_type="user", target_id=user_id))
    await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"token": token, "expires_at": expires}


@router.get("/admin/users/{user_id}/departments")
async def user_departments(user_id: int, session: Database):
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(404, "사용자를 찾을 수 없습니다.")
    additional = (await session.execute(select(UserAdditionalDept.dept_id, UserAdditionalDept.security_grade).where(
        UserAdditionalDept.user_id == user_id))).all()
    rows = (await session.execute(select(Dept.id, Dept.name).order_by(Dept.name))).all()
    return {"primary_department_id": user.dept_id, "primary_security_grade": user.security_grade,
            "department_ids": [user.dept_id, *(dept_id for dept_id, _ in additional)],
            "department_grades": {dept_id: grade for dept_id, grade in additional},
            "departments": [{"id": row.id, "name": row.name} for row in rows]}


class UserDepartmentsIn(BaseModel):
    department_ids: list[int] = Field(max_length=100)
    department_grades: dict[int, int] = Field(default_factory=dict)


@router.put("/admin/users/{user_id}/departments")
async def set_user_departments(user_id: int, body: UserDepartmentsIn, actor: CurrentUser, session: Database):
    user = await session.get(User, user_id, with_for_update=True)
    if user is None or not user.is_active:
        raise HTTPException(404, "활성 사용자를 찾을 수 없습니다.")
    wanted = set(body.department_ids) - {user.dept_id}
    if len(wanted) != len(body.department_ids) - (1 if user.dept_id in body.department_ids else 0):
        raise HTTPException(422, "부서를 중복해서 선택할 수 없습니다.")
    known = set((await session.scalars(select(Dept.id).where(Dept.id.in_(wanted)))).all()) if wanted else set()
    if known != wanted:
        raise HTTPException(422, "선택한 부서가 없습니다.")
    if set(body.department_grades) != wanted or any(type(grade) is not int or not 1 <= grade <= MAX_GRADE
                                                   for grade in body.department_grades.values()):
        raise HTTPException(422, f"추가 부서마다 1~{MAX_GRADE} 등급을 지정해 주세요.")
    current = (await session.scalars(select(UserAdditionalDept).where(UserAdditionalDept.user_id == user.id))).all()
    current_by_dept = {row.dept_id: row for row in current}
    for dept_id, row in current_by_dept.items():
        if dept_id not in wanted:
            await session.delete(row)
    for dept_id in sorted(wanted):
        if dept_id in current_by_dept:
            current_by_dept[dept_id].security_grade = body.department_grades[dept_id]
        else:
            session.add(UserAdditionalDept(user_id=user.id, dept_id=dept_id,
                                           security_grade=body.department_grades[dept_id]))
    session.add(AuditLog(event_type="user_departments_changed", user_id=actor.id, target_type="user",
                         target_id=user.id, context={"department_ids": sorted({user.dept_id, *wanted})}))
    await session.commit()
    return {"primary_department_id": user.dept_id, "department_ids": [user.dept_id, *sorted(wanted)],
            "department_grades": body.department_grades}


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
    mode: Literal["enforce", "observe", "mask", "escalate"] = "enforce"
    roles: list[Annotated[str, Field(min_length=1, max_length=50)]] = Field(default_factory=list, max_length=30)
    conditions: list[PolicyConditionIn] = Field(default_factory=list, max_length=30)
    reason: str | None = Field(default=None, max_length=2000)
    enabled: bool = True


class PolicyCreateIn(PolicyIn):
    policy_rule_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")


async def save_rule(rule: PolicyRule, body: PolicyIn, actor: User, session: Database, request: Request):
    if unknown := set(body.roles) - BUILTIN_ROLES:  # 권한 검사가 보는 역할은 기본 역할뿐이다. 다른 이름을 적으면 아무에게도 맞지 않는 규칙이 된다
        raise HTTPException(422, f"정책에 쓸 수 없는 역할입니다: {', '.join(sorted(unknown))}")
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
    _rules_changed(request)
    return rule


@router.post("/admin/policy-rules", status_code=201)
async def create_policy_rule(body: PolicyCreateIn, actor: CurrentUser, session: Database, request: Request):
    if await session.get(PolicyRule, body.policy_rule_id) is not None:
        raise HTTPException(409, "정책 ID가 이미 쓰이고 있습니다.")
    return await save_rule(PolicyRule(policy_rule_id=body.policy_rule_id), body, actor, session, request)


@router.put("/admin/policy-rules/{rule_id}")
async def update_policy_rule(rule_id: str, body: PolicyIn, actor: CurrentUser, session: Database, request: Request):
    rule = await session.get(PolicyRule, rule_id, with_for_update=True)
    if rule is None:
        raise HTTPException(404, "정책 규칙을 찾을 수 없습니다.")
    return await save_rule(rule, body, actor, session, request)


@router.patch("/admin/policy-rules/{rule_id}")
async def set_policy_enabled(rule_id: str, body: PolicyEnabledIn, actor: CurrentUser, session: Database,
                             request: Request):
    rule = await session.get(PolicyRule, rule_id)
    if rule is None:
        raise HTTPException(404, "정책 규칙을 찾을 수 없습니다.")
    rule.enabled = body.enabled
    session.add(AuditLog(event_type="policy_changed", user_id=actor.id, rule_id=rule_id))
    await session.commit()
    _rules_changed(request)
    return {"policy_rule_id": rule_id, "enabled": body.enabled}


def _actor(context: dict | None) -> dict | None:
    """감사 기록의 실행 주체 (메인·서브에이전트·참조 에이전트). core/middleware/permission.py 가 context.actor 에 남긴다."""
    return (context or {}).get("actor")


def _actor_text(context: dict | None) -> str | None:
    actor = _actor(context)
    if not actor:
        return None
    text = f"{actor.get('kind')}:{actor.get('name')}"
    if actor.get("agent_id") is not None:
        text += f" (#{actor['agent_id']} v{actor.get('version_no')})"
    if inner := actor.get("in"):
        text += f" < {inner.get('name')}"
    return text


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
    zone = settings().timezone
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
        limits = settings()
        if start is None or end is None or (end - start).days >= limits.audit_csv_max_days or cursor is not None:
            raise HTTPException(422, f"CSV는 커서 없이 최대 {limits.audit_csv_max_days}일의 조회 기간을 지정해 주세요.")
        rows = (await session.execute(query.limit(limits.audit_csv_max_rows + 1))).all()
        if len(rows) > limits.audit_csv_max_rows:
            raise HTTPException(422, f"CSV가 {limits.audit_csv_max_rows:,}행을 초과합니다. 조회 기간이나 필터를 좁혀 주세요.")
        output = StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(("id", "ts", "user_id", "user_name", "department", "agent", "event_type",
                         "actor", "tool_name", "decision", "rule_id", "tool_ok", "approval", "reason"))
        for log, name, dept, agent in rows:
            writer.writerow(_csv_cell(value) for value in (
                log.id, log.ts.isoformat(), log.user_id, name, dept, agent, log.event_type,
                _actor_text(log.context), log.tool_name, log.decision, log.rule_id, log.tool_ok, log.approval, log.reason,
            ))
        return Response("\ufeff" + output.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="audit-logs.csv"'})
    rows = (await session.execute(query.limit(limit + 1))).all()
    items = [{
        "id": log.id, "event_type": log.event_type, "ts": log.ts,
        "user": {"id": log.user_id, "name": name or (log.principal_snapshot or {}).get("user_id", str(log.user_id)),
                 "dept_name": dept}, "agent_id": log.agent_id, "agent_name": agent, "actor": _actor(log.context),
        "session_id": log.session_id, "run_id": log.run_id, "tool_name": log.tool_name,
        "arguments": log.arguments, "context": log.context, "decision": log.decision, "reason": log.reason,
        "rule_id": log.rule_id, "approval": log.approval, "executed": log.executed, "tool_ok": log.tool_ok,
    } for log, name, dept, agent in rows[:limit]]
    return {"items": items, "next_cursor": str(items[-1]["id"]) if len(rows) > limit else None}


def _rules_changed(request: Request) -> None:
    """권한 검사기 캐시를 비워 바로 반영한다 (없으면 policy_cache_seconds 뒤에 반영)."""
    checker = getattr(request.app.state, "policy_checker", None)
    if checker is not None and hasattr(checker, "invalidate"):
        checker.invalidate()


@router.delete("/admin/policy-rules/{rule_id}", status_code=204)
async def delete_policy_rule(rule_id: str, actor: CurrentUser, session: Database, request: Request):
    row = await session.get(PolicyRule, rule_id)
    if row is None:
        raise HTTPException(404, "정책 규칙을 찾을 수 없습니다.")
    await session.delete(row)
    session.add(AuditLog(event_type="policy_changed", user_id=actor.id, rule_id=rule_id))
    await session.commit()
    _rules_changed(request)




# ── MCP 서버 ──

class McpToolIn(BaseModel):
    id: str
    effect: Literal["read", "write", "send"] | None = None
    enabled: bool | None = None
    display_name: str | None = Field(default=None, max_length=100)  # 직원에게 보일 이름. 빈 글이면 서버가 준 이름으로
    summary: str | None = Field(default=None, max_length=200)  # 직원에게 보일 한 줄 설명. 빈 글이면 서버가 준 설명으로


class McpServerIn(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    label: str = Field(min_length=1, max_length=100)
    profile: str | None = Field(default=None, max_length=50)  # 범용 서버: ARGUS_MCP_PROFILES 의 이름 (기본 서버는 비운다)
    enabled: bool = True
    external: bool | None = None  # 반출 검사: 회사 밖 서버인지 (새 서버는 비우면 외부)
    max_doc_grade: int | None = Field(default=None, ge=1, le=MAX_GRADE)  # 보낼 수 있는 최고 문서 등급. null 로 보내면 문서를 못 보냄
    tools: list[McpToolIn] | None = None

    def changes(self) -> dict:
        """보낸 값만. max_doc_grade 는 null 도 '상한 없음(문서 못 보냄)' 으로 바꾸는 값이다."""
        out = self.model_dump(exclude_none=True)
        if "max_doc_grade" in self.model_fields_set:
            out["max_doc_grade"] = self.max_doc_grade
        return out


def _hub(request: Request) -> McpHub:
    hub = getattr(request.app.state, "mcp_hub", None)
    if hub is None:
        raise HTTPException(503, "툴 실행 환경이 준비되지 않았습니다.")
    return hub


@router.get("/admin/mcp-servers")
async def mcp_servers(request: Request):
    return await _hub(request).list()


@router.get("/admin/mcp-servers/profiles")
async def mcp_profiles():
    return {"profiles": sorted(profiles())}


@router.post("/admin/mcp-servers", status_code=201)
async def create_mcp_server(body: McpServerIn, request: Request, user: CurrentUser):
    return await _hub(request).create(body.changes(), user)


@router.put("/admin/mcp-servers/{server_id}")
async def update_mcp_server(server_id: str, body: McpServerIn, request: Request, user: CurrentUser):
    return await _hub(request).update(server_id, body.changes(), user)


@router.delete("/admin/mcp-servers/{server_id}", status_code=204)
async def delete_mcp_server(server_id: str, request: Request, user: CurrentUser):
    await _hub(request).delete(server_id, user)


@router.post("/admin/mcp-servers/{server_id}/reconnect")
async def reconnect_mcp_server(server_id: str, request: Request):
    return await _hub(request).refresh(server_id)


@router.get("/admin/mcp-servers/{server_id}/history")
async def mcp_history(server_id: str, request: Request, limit: Annotated[int, Query(ge=1, le=200)] = 50):
    return await _hub(request).history(server_id, limit)
