"""Schedule published workflows and dispatch authenticated, deduplicated events."""

import asyncio
import calendar
import logging
from datetime import datetime, time, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from agents.workflow.compiler import GraphError, load_workflow_config
from agents.workflow.nodes import error_text
from app.routers.screen_roles import check_screen
from app.services.agent_sharing import ShareError
from app.services.workflow_execution import finish_workflow_run, reopen_workflow_run
from app.settings import settings
from db.models import User, Workflow, WorkflowEvent, WorkflowRelease, WorkflowRun, WorkflowTrigger

log = logging.getLogger(__name__)


def next_schedule(configuration: dict, after: datetime) -> datetime:
    zone = settings().timezone
    local = after.astimezone(zone)
    at = time.fromisoformat(configuration["time"])
    weekdays = configuration.get("weekdays") or range(7)
    for offset in range(32):
        day = local.date() + timedelta(days=offset)
        candidate = datetime.combine(day, at, zone)
        if candidate <= local:
            continue
        if configuration.get("last_day_of_month"):
            if day.day == calendar.monthrange(day.year, day.month)[1]:
                return candidate
        elif day.weekday() in weekdays:
            return candidate
    raise ValueError("다음 예약일을 계산할 수 없습니다.")


async def enqueue(session, trigger, event_id: str, inputs: dict):
    workflow = await session.get(Workflow, trigger.workflow_id)
    owner = await session.get(User, workflow.owner_user_id)
    if owner is None or not owner.is_active:
        return None
    await check_screen(session, owner.id, "workflows", True)
    release = await session.scalar(select(WorkflowRelease).where(WorkflowRelease.workflow_id == workflow.id)
                                   .order_by(WorkflowRelease.release_no.desc()).limit(1))
    if release is None:
        return None
    inserted = await session.scalar(insert(WorkflowEvent).values(
        workflow_id=workflow.id, kind=trigger.kind, event_id=event_id,
    ).on_conflict_do_nothing().returning(WorkflowEvent.event_id))
    if inserted is None:
        return None
    run = WorkflowRun(workflow_id=workflow.id, user_id=owner.id, release_no=release.release_no,
                      trigger=trigger.kind, status="queued", inputs=inputs)
    session.add(run)
    await session.flush()
    return run.id


async def launch_queued(live):
    for _ in range(50):
        async with live.sessions() as session:
            run = await session.scalar(select(WorkflowRun).where(WorkflowRun.status == "queued")
                                       .order_by(WorkflowRun.started_at, WorkflowRun.id)
                                       .limit(1).with_for_update(skip_locked=True))
            if run is None:
                return
            run_id, inputs = run.id, run.inputs or {}
            try:
                await check_screen(session, run.user_id, "workflows", True)
            except HTTPException:
                run.status = "cancelled"
                run.finished_at = datetime.now(timezone.utc)
                await session.commit()
                continue
            run.status = "running"
            await session.commit()
        try:
            prepared = await reopen_workflow_run(run_id, live.execution, sessions=live.sessions)
            live.start_workflow(prepared, inputs)
        except Exception as error:
            log.exception("Queued workflow failed to start: %s", run_id)
            reason = str(error) if isinstance(error, (ShareError, GraphError)) else error_text(error)
            await finish_workflow_run(run_id, None, sessions=live.sessions, error=reason)


async def scheduler(live):
    interval = load_workflow_config().schedule_seconds
    while True:
        now = datetime.now(timezone.utc)
        try:
            async with live.sessions() as session:
                due = list(await session.scalars(select(WorkflowTrigger.workflow_id).where(
                    WorkflowTrigger.kind == "schedule", WorkflowTrigger.enabled, WorkflowTrigger.next_run_at <= now,
                ).order_by(WorkflowTrigger.next_run_at).limit(50)))
            for workflow_id in due:
                async with live.sessions() as session:
                    trigger = await session.scalar(select(WorkflowTrigger).where(
                        WorkflowTrigger.workflow_id == workflow_id, WorkflowTrigger.kind == "schedule",
                        WorkflowTrigger.enabled, WorkflowTrigger.next_run_at <= now,
                    ).with_for_update(skip_locked=True))
                    if trigger is None:
                        continue
                    scheduled_at = trigger.next_run_at
                    trigger.next_run_at = next_schedule(trigger.configuration, now)
                    inputs = {**trigger.configuration.get("inputs", {}), "scheduled_at": scheduled_at.isoformat()}
                    try:
                        async with session.begin_nested():
                            await enqueue(session, trigger, scheduled_at.isoformat(), inputs)
                    except (ShareError, HTTPException, ValueError, RuntimeError) as error:
                        log.warning("Reserved workflow %s failed to prepare (%s)", workflow_id, type(error).__name__)
                    await session.commit()
            await launch_queued(live)
        except Exception:
            log.exception("Workflow scheduler iteration failed")
        await asyncio.sleep(interval)
