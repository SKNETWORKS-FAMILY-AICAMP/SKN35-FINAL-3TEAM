"""저절로 도는 워크플로: 예약 시각, 내 문서함에 올린 새 문서, 받은편지함에 온 새 메일.

셋 다 scheduler 가 되풀이해 확인한다. 게시한 버전을 만든 사람 권한으로 돌리고, 같은 문서·메일로 두 번 돌지 않는다 (workflow_event).
- 문서·메일은 트리거를 저장한 뒤(configuration.since)에 들어온 것만 본다.
- 메일은 본문을 읽기 전에 제목·보낸 사람으로 거르고, 읽을 때는 에이전트가 읽을 때와 같은 권한 확인·기록·지시문 거르기를 지난다.
"""

import asyncio
import calendar
import logging
from datetime import datetime, time, timedelta, timezone

from fastapi import HTTPException
from langgraph.runtime import Runtime
from sqlalchemy import String, cast, exists, select
from sqlalchemy.dialects.postgresql import insert

from agents.workflow.compiler import GraphError, load_workflow_config
from agents.workflow.nodes import call_tool, error_text
from app.routers.screen_roles import check_screen
from app.services.agent_sharing import ShareError
from app.services.attachments import LIBRARY_CATEGORY
from app.services.auth import principal_for
from app.services.doc_intake import PERSONAL
from app.services.workflow_execution import finish_workflow_run, reopen_workflow_run
from app.settings import settings
from core.run_context import RunContext
from db.models import Doc, DocVersion, User, Workflow, WorkflowEvent, WorkflowRelease, WorkflowRun, WorkflowTrigger

log = logging.getLogger(__name__)

EVENT_VALUES = {"mail": frozenset({"sender", "subject", "body"}), "document": frozenset({"file", "title"})}  # 실행 입력에 넣을 수 있는 값
SEARCH_LIMIT = 20  # 메일함 검색 도구가 한 번에 주는 최대 수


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


def _inputs(configuration: dict, received: dict) -> dict:
    """직접 적은 값에, 받은 것에서 넣기로 한 값을 덮어쓴다."""
    return {**configuration.get("inputs", {}), **{key: received[name] for key, name in configuration.get("event_inputs", {}).items()}}


async def _start(live, trigger_key, event_id: str, inputs: dict, error: str | None = None) -> None:
    """이벤트 하나로 실행을 줄 세운다. error 가 있으면 돌리지 않고 실패로 남겨 만든 사람에게 알린다."""
    async with live.sessions() as session:
        trigger = await session.get(WorkflowTrigger, trigger_key)
        if trigger is None or not trigger.enabled:
            return
        try:
            async with session.begin_nested():
                run_id = await enqueue(session, trigger, event_id, inputs)
        except HTTPException:  # 만든 사람에게 워크플로 화면 권한이 없다
            return
        if run_id is not None and error is not None:
            (await session.get(WorkflowRun, run_id)).status = "running"  # launch_queued 가 집어 가지 않게
        await session.commit()
    if run_id is not None and error is not None:
        await finish_workflow_run(run_id, None, sessions=live.sessions, error=error)


async def _claim(live, kind: str, every: float) -> list[tuple]:
    """확인할 때가 된 트리거를 맡고 다음 확인 시각을 적는다 (서버가 여럿이어도 한 곳만 본다). → [(워크플로 id, 설정)]"""
    now = datetime.now(timezone.utc)
    claimed = []
    async with live.sessions() as session:
        released = exists().where(WorkflowRelease.workflow_id == WorkflowTrigger.workflow_id)
        for trigger, ready in (await session.execute(
                select(WorkflowTrigger, released).where(
                    WorkflowTrigger.kind == kind, WorkflowTrigger.enabled, WorkflowTrigger.next_run_at <= now,
                ).order_by(WorkflowTrigger.next_run_at).limit(50).with_for_update(skip_locked=True))).all():
            trigger.next_run_at = now + timedelta(seconds=every)
            if ready:
                claimed.append((trigger.workflow_id, trigger.configuration))
            else:  # 게시 전에 들어온 것으로는 돌지 않는다
                trigger.configuration = {**trigger.configuration, "since": now.isoformat()}
        await session.commit()
    return claimed


async def check_documents(live) -> None:
    """내 문서함에 새로 올려 다 읽은 문서마다 실행한다."""
    for workflow_id, configuration in await _claim(live, "document", load_workflow_config().schedule_seconds):
        async with live.sessions() as session:
            done = exists().where(WorkflowEvent.workflow_id == workflow_id, WorkflowEvent.kind == "document",
                                  WorkflowEvent.event_id == cast(DocVersion.id, String))
            new = (await session.execute(
                select(DocVersion.id, Doc.id, DocVersion.file_name).join(Doc, Doc.id == DocVersion.doc_id)
                .join(Workflow, Workflow.owner_user_id == Doc.owner_user_id)
                .where(Workflow.id == workflow_id, Doc.scope == PERSONAL, Doc.category == LIBRARY_CATEGORY,
                       Doc.deleted_at.is_(None), DocVersion.is_current, DocVersion.status == "ready",
                       DocVersion.registered_at > datetime.fromisoformat(configuration["since"]),
                       DocVersion.file_name.icontains(configuration.get("file_name", "").strip(), autoescape=True), ~done)
                .order_by(DocVersion.id).limit(50))).all()
        for version_id, doc_id, name in new:
            await _start(live, (workflow_id, "document"), str(version_id),
                         _inputs(configuration, {"file": str(doc_id), "title": name}))


async def _mail_context(live, workflow_id) -> Runtime[RunContext]:
    async with live.sessions() as session:
        owner = await session.scalar(select(User).join(Workflow, Workflow.owner_user_id == User.id).where(Workflow.id == workflow_id))
        return Runtime(context=RunContext(await principal_for(session, owner), session_id=f"trigger-{workflow_id}"))


async def _check_mailbox(live, workflow_id, configuration: dict) -> str | None:
    """새 메일마다 실행한다. → 만든 사람에게 보일 안내 (없으면 None)."""
    tools = live.execution.tools
    if not {"search_mail", "read_mail"} <= set(tools):
        return "지금은 메일 도구가 꺼져 있어요."
    runtime = await _mail_context(live, workflow_id)
    after = int(datetime.fromisoformat(configuration["since"]).timestamp())
    # 제목·보낸 사람만 받아 거른다. 확인할 때마다 감사 기록이 쌓이지 않게 가드 없이 부르고, 본문을 읽을 때 가드를 건다
    found, _ = await call_tool(tools["search_mail"], {"query": f"in:inbox after:{after}", "max_results": SEARCH_LIMIT},
                               "trigger-search", list, {}, runtime)
    sender, subject = (configuration.get(key, "").strip().lower() for key in ("sender", "subject"))
    for thread in found["threads"]:
        if sender not in thread["sender"].lower() or subject not in thread["subject"].lower():
            continue
        event_id, received, error = f"{thread['thread_id']}@{thread['sent_at']}", {}, None
        async with live.sessions() as session:
            if await session.get(WorkflowEvent, (workflow_id, "mail", event_id)):
                continue
        try:
            mail, _ = await call_tool(tools["read_mail"], {"thread_id": thread["thread_id"]}, "trigger-read",
                                      live.execution.tool_middleware, {}, runtime)
            arrived = [m for m in mail["messages"] if "INBOX" in m["labels"]]
            if not arrived or arrived[-1]["by_agent"]:  # 에이전트가 보낸 메일로 돌면 자기가 보낸 메일에 다시 도는 일이 끝나지 않는다
                async with live.sessions() as session:  # 확인할 때마다 다시 열지 않게 본 메일로 적어 둔다
                    await session.execute(insert(WorkflowEvent).values(
                        workflow_id=workflow_id, kind="mail", event_id=event_id).on_conflict_do_nothing())
                    await session.commit()
                continue
            received = {"sender": arrived[-1]["sender"], "subject": mail["subject"], "body": arrived[-1]["body"]}
            event_id = f"{thread['thread_id']}@{arrived[-1]['sent_at']}"
        except Exception as reason:
            log.warning("Mail trigger could not read a mail (%s)", type(reason).__name__)
            error = error_text(reason)
        await _start(live, (workflow_id, "mail"), event_id,
                     configuration.get("inputs", {}) if error else _inputs(configuration, received), error)
    if len(found["threads"]) >= SEARCH_LIMIT:
        return f"새 메일이 한꺼번에 많이 와서 최근 {SEARCH_LIMIT}건만 확인했어요."
    return None


async def check_mail(live) -> None:
    config = load_workflow_config()
    for workflow_id, configuration in await _claim(live, "mail", config.mail_seconds):
        started, since = datetime.now(timezone.utc), datetime.fromisoformat(configuration["since"])
        try:
            notice = await _check_mailbox(live, workflow_id, configuration)
            since = max(since, started - timedelta(seconds=config.mail_overlap_seconds))
        except Exception as reason:  # 메일함에 못 붙으면 다음에 같은 때부터 다시 본다
            log.warning("Mail trigger %s could not check the mailbox (%s)", workflow_id, type(reason).__name__)
            notice = error_text(reason)
        async with live.sessions() as session:
            trigger = await session.get(WorkflowTrigger, (workflow_id, "mail"), with_for_update=True)
            if trigger is not None and trigger.configuration == configuration:  # 그사이 설정을 바꿨으면 새 설정을 둔다
                trigger.configuration = {**configuration, "since": since.isoformat(), "checked_at": started.isoformat(), "notice": notice}
                await session.commit()


async def start_schedules(live) -> None:
    """예약 시각이 된 워크플로를 줄 세우고 다음 시각을 적는다."""
    now = datetime.now(timezone.utc)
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


async def scheduler(live):
    interval = load_workflow_config().schedule_seconds
    while True:
        for step in (start_schedules, check_documents, launch_queued, check_mail, launch_queued):  # 메일 서버가 느려도 예약·문서는 먼저 시작한다
            try:
                await step(live)
            except Exception:  # 하나가 실패해도 나머지는 돈다
                log.exception("Workflow scheduler step failed: %s", step.__name__)
        await asyncio.sleep(interval)
