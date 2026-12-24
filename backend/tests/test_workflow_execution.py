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
from db.models import Agent, AgentVersion, AuditLog, Dept, Notification, User, Workflow, WorkflowRelease, WorkflowRun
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
async def test_inbox_notice_is_blocked_when_document_grade_is_above_recipient(db_sessions):
    """메일과 같은 등급 기준으로 막고 감사 기록을 남긴다. 한 명만 낮아도 아무에게도 안 가고, 본인에게는 늘 간다."""
    async with db_sessions() as session:
        dept = Dept(name="시험부")
        session.add(dept)
        await session.flush()
        people = [User(login_id=f"t-{name}", name="시험", dept_id=dept.id, security_grade=grade)
                  for name, grade in (("me", 2), ("low", 1), ("same", 2))]
        session.add_all(people)
        await session.commit()
        me, low, same = people
    resolver = _Resolver(None, me, None, None, None, db_sessions)

    ids = [user.id for user in people]

    async def send(*to, **envelope) -> list[int] | str:
        """새로 알림을 받은 사람. 막혔으면 이유."""
        async with db_sessions() as session:
            before = await session.scalar(select(func.max(Notification.id))) or 0
        reason = None
        try:
            await resolver._notify([u.id for u in to], "보고", "본문", None, {"label": None, "sources": [], **envelope})
        except StepError as error:
            reason = str(error)
        async with db_sessions() as session:
            got = (await session.scalars(select(Notification.user_id).where(
                Notification.id > before, Notification.user_id.in_(ids)).order_by(Notification.user_id))).all()
        assert not (reason and got)  # 막혔으면 아무에게도 가지 않는다
        return reason or list(got)

    assert await send(low) == [low.id]  # 문서를 읽지 않은 실행
    assert await send(low, label=1, sources=["1"]) == [low.id]
    assert await send(same, label=2, sources=["1"]) == [same.id]
    assert await send(me, label=4, sources=["1"]) == [me.id]
    assert "열람 등급보다 높아" in await send(low, label=2, sources=["1"])
    assert "열람 등급보다 높아" in await send(same, low, label=2, sources=["1"])
    assert "확인할 수 없어" in await send(same, sources=["1"])

    # 승인 요청도 같은 기준. 승인자가 본인이면 이미 읽은 문서라 막지 않는다
    high = {"label": 2, "sources": ["1"]}
    await resolver._check_approver(same.id, None, high)
    await resolver._check_approver(me.id, None, high)
    with pytest.raises(StepError, match="열람 등급보다 높아"):
        await resolver._check_approver(low.id, None, high)

    async with db_sessions() as session:
        audits = (await session.scalars(select(AuditLog).where(AuditLog.user_id == me.id).order_by(AuditLog.id))).all()
    assert [(a.tool_name, a.decision, a.executed, a.rule_id) for a in audits] == [
        (name, "deny", False, "org-recipient-grade") for name in ["notify_inbox"] * 3 + ["workflow_approval"]]
