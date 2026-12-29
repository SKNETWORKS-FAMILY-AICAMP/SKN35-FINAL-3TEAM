"""저절로 도는 워크플로: 예약 시각, 내 문서함에 올린 새 문서와 내 받은편지함에 온 새 메일. 돈 결과는 한곳에 모인다."""

import json
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import select, update

from app.services.attachments import LIBRARY_CATEGORY
from app.main import app
from app.services.documents import DocumentStore
from app.services.inbox import DbInboxStore, InboxStore
from app.services.mail_accounts import GmailAccountLink
from app.services.workflow_triggers import check_documents, check_mail, launch_queued, start_schedules
from core.tools.contracts import ToolResult
from core.tools.db_docs import SEARCH_DOC_SPEC
from core.tools.gmail import GmailTool
from core.tools.mcp_client import McpReply
from core.tools.save_document import SaveDocumentTool
from db.models import AuditLog, Doc, DocVersion, MailAccount, Notification, User, WorkflowRun, WorkflowTrigger
from permission.contracts import ToolCall
from tests.conftest import needs_db
from tests.test_live_runs import agent_node, editor_graph, events_until_finished
from tests.test_workflow_sharing_api import MATE, OWNER, publish, published_agent, running_app

BEFORE, AFTER = timedelta(minutes=-1), timedelta(minutes=1)


class Mailbox:
    """Gmail MCP 서버 흉내. threads: 스레드 id → 메일들 (오래된 순)."""

    def __init__(self) -> None:
        self.threads: dict[str, list[dict]] = {}
        self.calls: list[tuple[str, dict]] = []
        self.broken = False

    def receive(self, thread_id: str, sender: str, subject: str, body: str, *, labels=("INBOX",), by_agent=False, at=None) -> None:
        self.threads.setdefault(thread_id, []).append({
            "message_id": f"{thread_id}-{len(self.threads[thread_id])}", "thread_id": thread_id, "sender": sender, "subject": subject,
            "sent_at": (at or datetime.now(timezone.utc)).isoformat(), "labels": list(labels), "body": body, "by_agent": by_agent})

    async def call(self, name: str, arguments: dict) -> McpReply:
        self.calls.append((name, arguments))
        if self.broken:
            return McpReply(False, "Gmail 연결이 만료됐습니다. 다시 연결해 주세요.")
        if name == "search_mail":
            return McpReply(True, "", {"query": arguments["query"], "threads": [
                {"thread_id": tid, "subject": mails[0]["subject"], "sender": mails[-1]["sender"], "sent_at": mails[-1]["sent_at"],
                 "message_count": len(mails), "preview": "", "link": ""} for tid, mails in self.threads.items()]})
        mails = self.threads[arguments["thread_id"]]
        return McpReply(True, "", {"thread_id": arguments["thread_id"], "subject": mails[0]["subject"], "link": "",
                                   "messages": mails, "truncated": False})

    def tools(self) -> list[GmailTool]:
        async def linked(login_id: str):
            return GmailAccountLink(login_id, login_id) if login_id == OWNER else None

        return [GmailTool(name, self, account_resolver=linked) for name in ("search_mail", "read_mail")]


async def owned_workflow(db_sessions, client) -> str:
    agent_id = await published_agent(db_sessions)
    return await publish(client, "새로 오면 정리", editor_graph(agent_node("n1", agent_id), edges=[("start", "n1"), ("n1", "end")]))


async def due(db_sessions, workflow_id: str) -> None:
    async with db_sessions() as session:
        await session.execute(update(WorkflowTrigger).where(WorkflowTrigger.workflow_id == UUID(workflow_id)).values(
            next_run_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
        await session.commit()


async def runs_of(db_sessions, workflow_id: str) -> list[WorkflowRun]:
    async with db_sessions() as session:
        return list(await session.scalars(select(WorkflowRun).where(WorkflowRun.workflow_id == UUID(workflow_id)).order_by(WorkflowRun.started_at)))


async def connect_mail(db_sessions, login_id: str) -> None:
    async with db_sessions() as session:
        user_id = await session.scalar(select(User.id).where(User.login_id == login_id))
        if await session.get(MailAccount, user_id) is None:
            session.add(MailAccount(owner_user_id=user_id, email=f"{login_id}@example.com".lower()))
        await session.commit()


@needs_db
async def test_new_document_in_my_library_starts_the_workflow_once(db_sessions):
    async with running_app(db_sessions) as (browser, live):
        owner = await browser(OWNER)
        wid = await owned_workflow(db_sessions, owner)
        url = f"/api/workflows/{wid}/triggers/document"
        assert (await owner.put(url, json={"enabled": True, "event_inputs": {"text": "body"}})).status_code == 422  # 메일에서만 받는 값
        saved = await owner.put(url, json={"enabled": True, "file_name": "명세서", "inputs": {"month": "1월"},
                                           "event_inputs": {"doc": "file", "name": "title"}})
        assert saved.status_code == 200
        since = datetime.fromisoformat(saved.json()["configuration"]["since"])
        async with db_sessions() as session:
            people = {u.login_id: u for u in await session.scalars(select(User).where(User.login_id.in_((OWNER, MATE))))}

            async def upload(name, *, login=OWNER, at=AFTER, status="ready", category=LIBRARY_CATEGORY) -> tuple[Doc, DocVersion]:
                doc = Doc(owner_user_id=people[login].id, owner_dept_id=people[login].dept_id, title=name, category=category, scope="personal")
                session.add(doc)
                await session.flush()
                version = DocVersion(doc_id=doc.id, version=1, file_name=name, mime_type="application/pdf", storage_path=name,
                                     status=status, sha256=f"{doc.id:064d}", registered_at=since + at)
                session.add(version)
                await session.flush()
                return doc, version

            doc, _ = await upload("1월 거래명세서.pdf")
            reading, reading_version = await upload("2월 거래명세서.pdf", status="processing")
            await upload("예전 거래명세서.pdf", at=BEFORE)
            await upload("회의록.pdf")
            await upload("채팅 명세서.pdf", category="첨부")
            await upload("동료 명세서.pdf", login=MATE)
            await session.commit()
            doc_id, reading_id, version_id = doc.id, reading.id, reading_version.id

        await check_documents(live)
        assert [(r.trigger, r.status, r.inputs) for r in await runs_of(db_sessions, wid)] == [
            ("document", "queued", {"month": "1월", "doc": str(doc_id), "name": "1월 거래명세서.pdf"})]
        await due(db_sessions, wid)
        await check_documents(live)
        assert len(await runs_of(db_sessions, wid)) == 1  # 같은 문서로 두 번 돌지 않는다

        async with db_sessions() as session:  # 다 읽고 나면 돈다
            await session.execute(update(DocVersion).where(DocVersion.id == version_id).values(status="ready"))
            await session.commit()
        await due(db_sessions, wid)
        await check_documents(live)
        assert {r.inputs["doc"] for r in await runs_of(db_sessions, wid)} == {str(doc_id), str(reading_id)}

        assert (await owner.put(url, json={"enabled": False})).json()["next_run_at"] is None


@needs_db
async def test_new_mail_that_matches_starts_the_workflow_once(db_sessions):
    box = Mailbox()
    async with running_app(db_sessions, tools=box.tools()) as (browser, live):
        owner = await browser(OWNER)
        wid = await owned_workflow(db_sessions, owner)
        url = f"/api/workflows/{wid}/triggers/mail"
        asked = {"enabled": True, "sender": "Hana@", "subject": "견적", "event_inputs": {"text": "body", "who": "sender", "what": "subject"}}
        assert (await owner.put(url, json={"enabled": True, "sender": " "})).status_code == 422  # 조건이 없으면 모든 메일에 돈다
        async with db_sessions() as session:
            user_id = await session.scalar(select(User.id).where(User.login_id == OWNER))
            if (account := await session.get(MailAccount, user_id)) is not None:
                await session.delete(account)
                await session.commit()
        assert (await owner.put(url, json=asked)).json()["detail"] == "Gmail 계정을 먼저 연결해 주세요."
        await connect_mail(db_sessions, OWNER)
        saved = await owner.put(url, json=asked)
        assert saved.status_code == 200

        box.receive("t1", "hana@example.com", "1월 견적 요청", "100개 견적 부탁드립니다")
        box.receive("t2", "other@example.com", "1월 견적 요청", "보낸 사람이 다름")
        box.receive("t3", "hana@example.com", "점심", "제목이 다름")
        box.receive("t4", "hana@example.com", "견적 회신", "에이전트가 보낸 메일", by_agent=True)
        await check_mail(live)
        runs = await runs_of(db_sessions, wid)
        assert [(r.trigger, r.status, r.inputs) for r in runs] == [("mail", "queued", {
            "text": "100개 견적 부탁드립니다", "who": "hana@example.com", "what": "1월 견적 요청"})]
        since = int(datetime.fromisoformat(saved.json()["configuration"]["since"]).timestamp())
        assert box.calls[0] == ("search_mail", {"requester_id": OWNER, "query": f"in:inbox after:{since}", "max_results": 20})
        assert [a["thread_id"] for name, a in box.calls if name == "read_mail"] == ["t1", "t4"]  # 조건에 맞는 메일만 연다
        async with db_sessions() as session:  # 본문을 연 것은 감사 기록에 남는다
            assert "read_mail" in set(await session.scalars(select(AuditLog.tool_name).where(AuditLog.user_id == user_id)))

        await check_mail(live)
        assert sum(name == "search_mail" for name, _ in box.calls) == 1  # 확인 간격 전에는 다시 보지 않는다
        await due(db_sessions, wid)
        await check_mail(live)
        assert len(await runs_of(db_sessions, wid)) == 1  # 같은 메일로 두 번 돌지 않는다
        assert sum(name == "read_mail" for name, _ in box.calls) == 2  # 건너뛴 메일도 다시 열지 않는다
        box.receive("t1", "hana@example.com", "Re: 1월 견적 요청", "200개로 바꿔 주세요", at=datetime.now(timezone.utc) + AFTER)
        await due(db_sessions, wid)
        await check_mail(live)
        assert [r.inputs["text"] for r in await runs_of(db_sessions, wid)] == ["100개 견적 부탁드립니다", "200개로 바꿔 주세요"]


@needs_db
async def test_mailbox_failure_is_shown_and_checked_again_from_the_same_time(db_sessions):
    box = Mailbox()
    async with running_app(db_sessions, tools=box.tools()) as (browser, live):
        owner = await browser(OWNER)
        wid = await owned_workflow(db_sessions, owner)
        await connect_mail(db_sessions, OWNER)
        url = f"/api/workflows/{wid}/triggers"
        since = (await owner.put(f"{url}/mail", json={"enabled": True, "subject": "견적"})).json()["configuration"]["since"]
        box.broken = True
        await check_mail(live)
        [row] = (await owner.get(url)).json()
        assert "다시 연결해 주세요" in row["configuration"]["notice"] and row["configuration"]["since"] == since
        assert await runs_of(db_sessions, wid) == []
        box.broken = False
        await due(db_sessions, wid)
        await check_mail(live)
        assert (await owner.get(url)).json()[0]["configuration"]["notice"] is None


@needs_db
async def test_mail_that_cannot_be_read_is_reported_not_run(db_sessions, monkeypatch):
    box = Mailbox()
    async with running_app(db_sessions, tools=box.tools()) as (browser, live):
        owner = await browser(OWNER)
        wid = await owned_workflow(db_sessions, owner)
        await connect_mail(db_sessions, OWNER)
        assert (await owner.put(f"/api/workflows/{wid}/triggers/mail", json={
            "enabled": True, "subject": "견적", "event_inputs": {"text": "body"}})).status_code == 200
        box.receive("t1", "hana@example.com", "견적", "본문")
        call = box.call
        monkeypatch.setattr(box, "call", lambda name, a: call(name, a) if name == "search_mail" else refuse())

        async def refuse():
            return McpReply(False, "메일을 찾을 수 없습니다.")

        await check_mail(live)
        [run] = await runs_of(db_sessions, wid)
        assert run.status == "failed" and "메일을 찾을 수 없습니다." in run.error
        async with db_sessions() as session:
            [told] = await session.scalars(select(Notification).where(Notification.run_id == run.id))
        assert told.title == "‘새로 오면 정리’ 메일 자동 실행이 실패했어요" and told.payload["workflow_run_status"] == "failed"


@needs_db
async def test_run_that_could_not_deliver_its_notice_ends_as_failed(db_sessions):
    """알림이 막히면 뒤 단계는 돌지만 실행은 실패로 끝나고, 예약 실행 알림에도 어느 단계가 왜 실패했는지 나온다.
    같은 워크플로라도 보냈으면 완료다."""
    def step(node_id: str, kind: str, **data) -> dict:
        return {"id": node_id, "type": kind, "position": {"x": 0, "y": 0}, "data": {"label": f"{node_id} 단계", **data}}

    class SearchDoc:
        spec = SEARCH_DOC_SPEC

        async def run(self, call: ToolCall) -> ToolResult:
            return ToolResult(call.call_id, True, json.dumps({"matches": [{"doc_id": "999999", "preview": "내용"}]}, ensure_ascii=False))

    async with running_app(db_sessions, tools=[SearchDoc()]) as (browser, live):
        owner, mate = await browser(OWNER), await browser(MATE)
        me, other = [(await client.get("/api/auth/me")).json()["id"] for client in (owner, mate)]
        for to, status in ((other, "failed"), (me, "completed")):
            graph = editor_graph(
                step("find", "tool", tool_id="search_doc", args=[{"key": "query", "value": "규정"}]),
                step("tell", "notify", channel="inbox", to_user_ids=[to], title="찾은 내용", message="{{find.result}}"),
                step("after", "transform", assignments=[{"key": "v", "value": "뒤 단계", "type": "string"}]),
                edges=[("start", "find"), ("find", "tell"), ("tell", "after"), ("after", "end")])
            wid = await publish(owner, f"보고 {status}", graph)
            assert (await owner.put(f"/api/workflows/{wid}/triggers/schedule",
                                    json={"enabled": True, "time": "09:00", "inputs": {"month": "1월"}})).status_code == 200
            await due(db_sessions, wid)
            await start_schedules(live)
            await launch_queued(live)
            [run] = await runs_of(db_sessions, wid)
            finished = (await events_until_finished(live, str(run.id)))[-1]
            shown = (await owner.get(f"/api/workflows/{wid}/runs/{run.id}")).json()
            async with db_sessions() as session:
                [told] = await session.scalars(select(Notification).where(
                    Notification.run_id == run.id, Notification.payload["trigger"].astext == "schedule"))
            assert finished["status"] == shown["status"] == told.payload["workflow_run_status"] == status
            assert shown["outputs"]["after"] == {"v": "뒤 단계"}
            if status == "failed":
                assert "보낼 수 없습니다" in shown["error"] and finished["error"] == shown["error"]
                assert shown["stopped_at"] == "tell 단계"
                assert told.title.endswith("예약 실행이 실패했어요")
                assert "‘tell 단계’ 단계가 실패했습니다" in told.body and shown["error"] in told.body
            else:
                assert shown["error"] is None and told.title.endswith("예약 실행이 끝났어요")


@needs_db
async def test_scheduled_results_are_collected_and_stay_new_until_opened(db_sessions, tmp_path):
    """예약이 돌면 알림이 가고, 결과·만든 문서·다음 실행이 한곳에 모인다. 반려로 끝난 것도 남고, 직접 돌린 것은 끼지 않는다."""
    store = DocumentStore(tmp_path / "documents.sqlite3")

    def step(node_id: str, kind: str, **data) -> dict:
        return {"id": node_id, "type": kind, "position": {"x": 0, "y": 0}, "data": {"label": f"{node_id} 단계", **data}}

    async with running_app(db_sessions, tools=[SaveDocumentTool(store, 1000)]) as (browser, live):
        app.state.documents, app.state.inbox = store, DbInboxStore(live.sessions)
        app.state.legacy_inbox = InboxStore(tmp_path / "inbox.sqlite3")
        owner, mate = await browser(OWNER), await browser(MATE)
        url = "/api/workflows/auto-runs"
        assert (await owner.get(url)).json() == {"items": [], "total": 0, "unread": 0, "next_offset": None, "enabled": False, "next": None}

        saves = editor_graph(step("save", "tool", tool_id="save_document", args=[
            {"key": "title", "value": "{{input.month}} 점검 보고"}, {"key": "body", "value": "이상이 없습니다."}]),
            edges=[("start", "save"), ("save", "end")])
        saves["nodes"][2]["data"]["outputs"] = [{"key": "보고", "value": "{{input.month}} 끝"}]
        asks = editor_graph(step("ok", "approval", approver_user_id=None, message="", timeout_hours=None), edges=[("start", "ok"), ("ok", "end")])
        asks["edges"][1]["branch"] = "approved"
        ids = [await publish(owner, name, graph) for name, graph in (("거래처 점검", saves), ("승인 받고 끝", asks))]
        for wid, at in zip(ids, ("09:00", "09:30")):
            assert (await owner.put(f"/api/workflows/{wid}/triggers/schedule",
                                    json={"enabled": True, "time": at, "inputs": {"month": "1월"}})).status_code == 200
        assert (await owner.get(url)).json()["enabled"] is True

        async def run_now(wid: str) -> str:
            await due(db_sessions, wid)
            await start_schedules(live)
            await launch_queued(live)
            [run] = await runs_of(db_sessions, wid)
            async with db_sessions() as session:  # 시험은 트랜잭션 하나라 DB 의 now() 가 모두 같다
                await session.execute(update(WorkflowRun).where(WorkflowRun.id == run.id).values(started_at=datetime.now(timezone.utc)))
                await session.commit()
            return str(run.id)

        saved = await run_now(ids[0])
        await events_until_finished(live, saved)
        asked = await run_now(ids[1])
        [request] = [e["approval"] for e in await events_until_finished(live, asked) if e["type"] == "approval_required"]
        found = (await owner.get(url)).json()
        assert [(r["workflow_name"], r["status"], bool(r["alert_id"])) for r in found["items"]] == [
            ("승인 받고 끝", "waiting", False), ("거래처 점검", "completed", True)]  # 기다리는 동안은 결과가 아니다
        assert (found["total"], found["unread"]) == (2, 1) and found["next"]["workflow_name"] in ("거래처 점검", "승인 받고 끝")

        app.state.agent_execution = live.execution
        try:
            assert (await owner.post(f"/api/approvals/{request['id']}/decision", json={"outcome": "rejected"})).status_code == 200
        finally:
            app.state.agent_execution = None
        await events_until_finished(live, asked, runs=2)
        first = (await owner.get(url, params={"limit": 1})).json()
        assert [r["status"] for r in first["items"]] == ["rejected"] and (first["unread"], first["next_offset"]) == (2, 1)

        detail = (await owner.get(f"/api/workflows/{ids[0]}/runs/{saved}")).json()
        assert detail["workflow_name"] == "거래처 점검" and detail["result"] == {"보고": "1월 끝"}
        [document] = detail["documents"]
        assert (document["title"], document["kind"]) == ("1월 점검 보고", "document")
        assert await store.get(OWNER, document["document_id"]) is not None

        [done] = [a for a in (await owner.get("/api/inbox")).json() if a["payload"].get("workflow_run_id") == saved]
        assert done["title"] == "‘거래처 점검’ 예약 실행이 끝났어요" and done["payload"]["workflow_run_status"] == "completed"
        assert (await owner.get(f"/api/inbox/{done['alert_id']}")).status_code == 200  # 결과를 열면 본 것이 된다
        after = (await owner.get(url)).json()
        assert after["unread"] == 1 and {r["id"]: r["alert_id"] for r in after["items"]}[saved] is None

        await store.delete(OWNER, document["document_id"])
        assert not (await owner.get(f"/api/workflows/{ids[0]}/runs/{saved}")).json().get("documents")  # 문서함에서 지운 문서는 뺀다
        assert (await owner.post(f"/api/workflows/{ids[0]}/runs", json={"inputs": {"month": "2월"}})).status_code == 202
        assert (await owner.get(url)).json()["total"] == 2
        assert (await mate.get(url)).json()["total"] == 0
