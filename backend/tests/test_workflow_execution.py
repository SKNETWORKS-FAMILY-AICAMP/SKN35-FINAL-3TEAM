from dataclasses import replace

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import func, select

from agents.workflow.nodes import StepError
from app.services.agent_execution import AgentExecution
from app.services.runs import DbApprovalStore, Runner
from app.services.workflow_execution import _Resolver, run_workflow
from core.middleware.stack import GuardDeps, load_middleware_config, middleware_factory
from core.models import ModelCatalog, load_catalog
from core.tools.registry import tool_registry
from db.models import (
    Agent, AgentVersion, AuditLog, Dept, Doc, DocVersion, Notification, User, UserAdditionalDept, Workflow, WorkflowRelease, WorkflowRun,
)
from db.seed_org import seed_org
from db.seed_department_policy import seed_department_policy
from permission.store import build_permission_stores, load_permission_config
from tests.conftest import needs_db
from tests.fakes import CaseLookupTool, ScriptedChatModel, call_tool


class WorkflowModel(ScriptedChatModel):
    expected_input: str
    tool_status: str | None = None

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        assert next(msg.text for msg in messages if isinstance(msg, HumanMessage)) == self.expected_input
        results = [msg for msg in messages if isinstance(msg, ToolMessage)]
        if results and self.tool_status:
            assert results[-1].status == self.tool_status
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


@needs_db
async def test_published_workflow_passes_results_and_uses_callers_department(db_sessions, tmp_path):
    login_ids = ("G1002", "H1002")
    async with db_sessions() as session:
        await seed_org(session)
        await seed_department_policy(session)
        users = [await session.scalar(select(User).where(User.login_id == login)) for login in login_ids]
        agents = [Agent(owner_user_id=users[0].id, name=node, scope="company", draft_spec={}) for node in "ABC"]
        session.add_all(agents)
        await session.flush()
        for agent, node in zip(agents, "ABC", strict=True):
            session.add(AgentVersion(agent_id=agent.id, version_no=1, spec={
                "name": node, "model_id": node, "system_prompt": f"Execute step {node}",
                "tools": ["lookup_case"] if node == "B" else [],
            }))
        # A newer publication must not replace the version pinned in the release.
        session.add(AgentVersion(agent_id=agents[1].id, version_no=2, spec={"name": "unusable"}))
        tasks = {"A": "{{input.request}}", "B": "{{A.reply}}", "C": "{{B.reply}}"}
        graph = {
            "inputs": [{"key": "request", "type": "string", "description": ""}],
            "nodes": [{"id": "S", "type": "start", "data": {"label": "시작"}},
                      *({"id": node, "type": "agent", "data": {"label": node, "agent_id": agent.id, "version_no": 1,
                                                                "task": tasks[node], "outputs": []}}
                        for agent, node in zip(agents, "ABC", strict=True))],
            "edges": [{"source": "S", "target": "A"}, {"source": "A", "target": "B"}, {"source": "B", "target": "C"}],
        }
        workflows = [Workflow(owner_user_id=user.id, name="A to C", draft_graph={}) for user in users]
        session.add_all(workflows)
        await session.flush()
        session.add_all([WorkflowRelease(workflow_id=workflow.id, release_no=1, graph=graph) for workflow in workflows])
        await session.commit()

    tools = tool_registry([CaseLookupTool()])
    model = load_catalog().get(None)
    catalog = ModelCatalog(default="A", models={node: replace(model, id=node) for node in "ABC"})
    stores = build_permission_stores(load_permission_config(), db_sessions)
    guards = GuardDeps(checker=stores.checker, audit=stores.audit, tools=tools, doc_grades=stores.doc_grades)
    factory = middleware_factory(load_middleware_config(), guards, catalog)
    saver = InMemorySaver()

    for index, (user, workflow) in enumerate(zip(users, workflows, strict=True)):
        report_input = "verified review" if index == 0 else "review access denied"
        models = {
            "A": WorkflowModel(expected_input="request", messages=iter(["analyzed request"])),
            "B": WorkflowModel(expected_input="analyzed request", messages=iter([
                call_tool("lookup_case", {"case_id": "WF-REVIEW"}, "review"), report_input,
            ]), tool_status="success" if index == 0 else "error"),
            "C": WorkflowModel(expected_input=report_input, messages=iter([f"report: {report_input}"])),
        }
        execution = AgentExecution(tools, models.__getitem__, factory, saver, Runner(DbApprovalStore(db_sessions)))
        run_id, outcome = await run_workflow(workflow.id, 1, user.login_id, {"request": "request"}, execution,
                                             sessions=db_sessions, models=catalog)
        assert outcome.status == "completed"
        assert {k: v["reply"] for k, v in outcome.state["values"].items() if k != "S"} == {
            "A": "analyzed request", "B": report_input, "C": f"report: {report_input}"}
        async with db_sessions() as session:
            run = await session.get(WorkflowRun, run_id)
            audit = (await session.scalars(select(AuditLog).where(AuditLog.run_id == run_id))).one()
            assert (run.user_id, run.status, run.output["reply"]) == (user.id, "completed", f"report: {report_input}")
            assert audit.user_id == user.id and audit.agent_id == agents[1].id
            assert audit.principal_snapshot["dept_id"] == user.dept_id
            assert (audit.decision, audit.executed) == (("allow", True) if index == 0 else ("deny", False))


@needs_db
async def test_notice_and_approval_reach_only_people_who_can_read_the_documents(db_sessions):
    """등급이 낮거나, 다른 부서 문서이거나, 지운 문서면 막고 감사 기록을 남긴다. 한 명만 볼 수 없어도 아무에게도 안 간다.
    볼 수 있는 사람과 본인에게는 그대로 가고, 본인이 올린 첨부는 등급만 본다."""
    async with db_sessions() as session:
        dept, other_dept = Dept(name="시험부"), Dept(name="다른 부")
        session.add_all([dept, other_dept])
        await session.flush()
        people = [User(login_id=f"t-{name}", name="시험", dept_id=at.id, security_grade=grade) for name, at, grade in (
            ("me", dept, 2), ("low", dept, 1), ("same", dept, 2), ("other", other_dept, 2), ("joined", other_dept, 2))]
        session.add_all(people)
        await session.flush()
        me, low, same, other, joined = people
        session.add(UserAdditionalDept(user_id=joined.id, dept_id=dept.id, security_grade=2))
        docs = {name: Doc(title=name, category="기타", scope=scope, security_grade=grade, owner_user_id=me.id,
                          owner_dept_id=dept.id, status="deleted" if name == "gone" else "active")
                for name, scope, grade in (("open", "company", 1), ("dept", "dept", 2), ("gone", "company", 1), ("mine", "personal", 2))}
        session.add_all(docs.values())
        await session.flush()
        session.add_all([DocVersion(doc_id=doc.id, version=1, file_name="a.txt", mime_type="text/plain", storage_path="t/none",
                                    sha256=f"{doc.id:064d}", status="ready") for doc in docs.values()])
        await session.commit()
    resolver = _Resolver(None, me, None, None, None, db_sessions)
    ids = [user.id for user in people]

    def read(*names: str) -> dict:
        return {"label": max((docs[name].security_grade for name in names), default=None),
                "sources": [str(docs[name].id) for name in names]}

    async def send(*to, envelope: dict) -> list[int] | str:
        """새로 알림을 받은 사람. 막혔으면 이유."""
        async with db_sessions() as session:
            before = await session.scalar(select(func.max(Notification.id))) or 0
        reason = None
        try:
            await resolver._notify([u.id for u in to], "보고", "본문", None, envelope)
        except StepError as error:
            reason = str(error)
        async with db_sessions() as session:
            got = (await session.scalars(select(Notification.user_id).where(
                Notification.id > before, Notification.user_id.in_(ids)).order_by(Notification.user_id))).all()
        assert not (reason and got)  # 막혔으면 아무에게도 가지 않는다
        return reason or list(got)

    assert await send(other, envelope=read()) == [other.id]  # 문서를 읽지 않은 실행
    assert await send(low, other, envelope=read("open")) == [low.id, other.id]
    assert await send(same, joined, envelope=read("open", "dept")) == [same.id, joined.id]  # 추가 부서도 그 부서 문서를 본다
    assert await send(me, envelope=read("dept", "gone")) == [me.id]
    assert await send(other, envelope=read("mine")) == [other.id]
    grade, access = "열람 등급보다 높아", "볼 수 없는 문서"
    for to, names, why in (((low,), ("dept",), grade), ((same, low), ("dept",), grade), ((low,), ("mine",), grade),
                           ((other,), ("open", "dept"), access), ((same, other), ("dept",), access), ((same,), ("gone",), access)):
        assert why in await send(*to, envelope=read(*names))
    assert "확인할 수 없어" in await send(same, envelope={"label": None, "sources": ["1"]})

    # 승인 요청도 같은 기준. 승인자가 본인이면 이미 읽은 문서라 막지 않는다
    await resolver._check_approver(same.id, None, read("dept"))
    await resolver._check_approver(me.id, None, read("dept"))
    for user, why in ((low, grade), (other, access)):
        with pytest.raises(StepError, match=why):
            await resolver._check_approver(user.id, None, read("dept"))

    async with db_sessions() as session:
        audits = (await session.scalars(select(AuditLog).where(AuditLog.user_id == me.id).order_by(AuditLog.id))).all()
    blocked = [a for a in audits if a.event_type == "tool_call"]
    assert [(a.tool_name, a.decision, a.executed) for a in blocked] == [
        (name, "deny", False) for name in ["notify_inbox"] * 7 + ["workflow_approval"] * 2]
    assert {a.rule_id for a in blocked} == {"org-recipient-grade", "org-recipient-access"}
    sent = [a for a in audits if a.event_type == "delivery_sent"]  # 나에게 보낸 것은 남기지 않는다
    assert [(a.tool_name, a.context["to_user_ids"]) for a in sent] == [
        ("notify_inbox", [other.id]), ("notify_inbox", [low.id, other.id]), ("notify_inbox", [same.id, joined.id]),
        ("notify_inbox", [other.id]), ("workflow_approval", [same.id])]
    assert sent[2].context["envelope"] == read("open", "dept") and "본문" not in str(sent[2].context)
