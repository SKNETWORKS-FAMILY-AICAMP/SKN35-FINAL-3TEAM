"""관리자 설정 API: 정책 규칙 CRUD, 지식 문서 목록, MCP 서버 등록·수정, 워크플로 초안. (화면 권한은 test_screen_operations)"""

import json
import re
from contextlib import AsyncExitStack
from hashlib import sha256
from secrets import token_urlsafe
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage
from sqlalchemy import select, update

from app.main import app
from app.routers.admin import dashboard
from app.services.agent_drafts import DraftError
from app.services.auth import hash_password
from app.services.mcp_servers import McpError, McpHub
from core.config import load_yaml
from core.middleware.egress import Destination
from app.services.workflow_drafts import draft_workflow
from db.engine import get_session
from db.models import AuditLog, Doc, DocVersion, User, Workflow, WorkflowRun
from db.seed_org import seed_org
from tests.conftest import needs_db
from tests.fakes import make_tools, scripted


@needs_db
async def test_policy_rules_and_knowledge_documents(db_sessions):
    password = token_urlsafe(24)
    async with db_sessions() as session:
        await seed_org(session)
        await session.execute(update(User).where(User.login_id.in_(("G1002", "G1003", "admin"))).values(
            password_hash=hash_password(password), failed_login_count=0, locked_until=None))
        g2 = await session.scalar(select(User).where(User.login_id == "G1002"))
        title = f"시험 문서 {token_urlsafe(6)}"
        for grade, name in ((2, title), (3, f"{title} 비밀")):
            doc = Doc(owner_user_id=g2.id, owner_dept_id=g2.dept_id, title=name, category="내규", security_grade=grade)
            session.add(doc)
            await session.flush()
            session.add(DocVersion(doc_id=doc.id, version=1, file_name="a.pdf", mime_type="application/pdf",
                                   storage_path="x/a.pdf", status="ready", sha256=sha256(name.encode()).hexdigest()))
        await session.commit()

    async def test_session():
        async with db_sessions() as session:
            yield session

    app.dependency_overrides[get_session] = test_session
    try:
        async with AsyncExitStack() as stack:
            clients = {}
            for login_id in ("G1002", "G1003", "admin"):
                client = await stack.enter_async_context(AsyncClient(transport=ASGITransport(app=app), base_url="https://test"))
                assert (await client.post("/api/auth/login", json={"login_id": login_id, "password": password})).status_code == 200
                clients[login_id] = client
            grade2, grade1, admin = clients["G1002"], clients["G1003"], clients["admin"]

            # 정책 규칙: 검사기와 같은 검사를 지나야 저장된다
            rule = {"policy_rule_id": f"t-{token_urlsafe(4)}", "priority": 9000, "tool": "send_mail",
                    "decision": "deny", "roles": [], "reason": "시험", "enabled": True,
                    "conditions": [{"attr": "principal.security_grade", "op": "lt", "value": 3}]}
            assert (await admin.post("/api/admin/policy-rules", json={**rule, "reason": None})).status_code == 422
            bad_op = {**rule, "conditions": [{"attr": "principal.security_grade", "op": "near", "value": 3}]}
            assert (await admin.post("/api/admin/policy-rules", json=bad_op)).status_code == 422
            no_role = await admin.post("/api/admin/policy-rules", json={**rule, "roles": ["member", "부서장"]})  # 화면 이름은 역할이 아니다
            assert no_role.status_code == 422 and "부서장" in no_role.json()["detail"] and "member" not in no_role.json()["detail"]
            assert (await admin.post("/api/admin/policy-rules", json=rule)).status_code == 201
            assert (await admin.post("/api/admin/policy-rules", json=rule)).status_code == 409
            url = f"/api/admin/policy-rules/{rule['policy_rule_id']}"
            assert (await admin.put(url, json={**rule, "mode": "observe"})).json()["mode"] == "observe"
            assert (await admin.put(url, json={**rule, "roles": ["member", "dept_head"]})).json()["roles"] == ["member", "dept_head"]
            assert (await admin.patch(url, json={"enabled": False})).json()["enabled"] is False
            assert (await grade1.patch(url, json={"enabled": True})).status_code == 403
            assert (await admin.delete(url)).status_code == 204
            assert (await admin.delete(url)).status_code == 404

            # 문서: 내 등급 안의 사용 중인 문서만
            listed = (await grade2.get("/api/knowledge/documents", params={"q": title})).json()
            assert [d["title"] for d in listed] == [title]
            assert listed[0]["scope"] in {"company", "dept", "personal"}  # 내 문서함이 부서·전사로 나눈다
    finally:
        app.dependency_overrides.pop(get_session, None)


def _listed(*names: str):
    return [SimpleNamespace(name=n, description=f"{n} 설명", input_schema={"type": "object", "properties": {}},
                            title=None, annotations=None) for n in names]


@needs_db
async def test_dashboard_totals_agree(db_sessions):
    """기간 합계와 부서별 실행 수의 합이 같다. 취소됐거나 아직 안 끝난 워크플로는 어느 쪽에도 세지 않는다."""
    async with db_sessions() as session:
        await seed_org(session)
        owner = await session.scalar(select(User).where(User.login_id == "G1002"))
        workflow = Workflow(owner_user_id=owner.id, name="집계 시험", draft_graph={})
        session.add(workflow)
        await session.flush()

        async def totals():
            result = await dashboard(session, 7)
            return (result["executions"]["completed"] + result["executions"]["failed"],
                    sum(row["runs"] for row in result["dept_usage"]))

        before = await totals()
        session.add_all([WorkflowRun(workflow_id=workflow.id, release_no=1, user_id=owner.id, trigger="manual", status=status)
                         for status in ("completed", "failed", "cancelled", "waiting", "running")])
        await session.flush()
        after = await totals()
        assert [b - a for a, b in zip(before, after)] == [2, 2]


@needs_db
async def test_mcp_hub_registers_edits_and_removes_tools(db_sessions, monkeypatch):
    monkeypatch.setenv("ARGUS_MCP_PROFILES", json.dumps({"calc": "T_CALC_MCP"}))
    monkeypatch.setenv("T_CALC_MCP_URL", "https://calc.test/mcp")
    live = make_tools([])
    reachable = {"https://calc.test/mcp": _listed("get_rate", "add_row")}

    async def lister(server):
        if server.url not in reachable:
            raise ConnectionError("refused")
        return reachable[server.url]

    wrapped = []
    hub = McpHub(live, sessions=db_sessions, lister=lister, wrap=lambda t: wrapped.append(t.spec.name) or t)
    await hub.start()
    before = {s["id"] for s in await hub.list()}  # 공용 DB 에 이미 있는 서버
    builtin = {s["id"]: s for s in await hub.list() if s["builtin"]}
    assert set(builtin) == {"gmail", "drive", "market"}
    # 기본 서버의 반출 설정은 tools.yaml 값 그대로, 화면에서 바꿀 수 없다
    assert {sid: (s["external"], s["max_doc_grade"]) for sid, s in builtin.items()} == {
        sid: (cfg["external"], cfg["max_doc_grade"]) for sid, cfg in hub.builtin.items()}
    for server in builtin.values():  # 설정이 빈 서버: 설정 파일·환경변수 이름은 화면에 보이지 않는다
        assert server["status"] == "unconfigured" and not re.search(r"yaml|_URL|환경변수", server["error"])
    with pytest.raises(McpError) as error:
        await hub.delete("gmail", SimpleNamespace(id=None))
    assert error.value.status == 409

    async with db_sessions() as session:
        await seed_org(session)
        admin = await session.scalar(select(User).where(User.login_id == "admin"))
        await session.commit()
    with pytest.raises(McpError):
        await hub.create({"id": "Bad-Id", "label": "x", "profile": "calc"}, admin)
    with pytest.raises(McpError):  # 운영자가 허용하지 않은 프로필
        await hub.create({"id": "calc", "label": "x", "profile": "other"}, admin)
    made = await hub.create({"id": "calc", "label": "계산", "profile": "calc"}, admin)
    assert made["status"] == "connected" and made["latency_ms"] is not None
    assert {t["id"]: t["effect"] for t in made["tools"]} == {"calc__get_rate": "read", "calc__add_row": "write"}
    assert {"calc__get_rate", "calc__add_row"} <= set(live) and "calc__get_rate" in wrapped
    assert hub.owners()["calc__add_row"] == "calc"
    assert made["external"] is True and made["max_doc_grade"] is None  # 모르는 서버는 외부, 문서 못 보냄
    assert hub.destinations["calc__add_row"] == Destination("calc", True, None)
    with pytest.raises(McpError):
        await hub.update("gmail", {"id": "gmail", "label": "Gmail", "external": not builtin["gmail"]["external"]}, admin)
    graded = await hub.update("calc", {"id": "calc", "label": "계산", "max_doc_grade": 2}, admin)
    assert graded["max_doc_grade"] == 2 and hub.destinations["calc__get_rate"] == Destination("calc", True, 2)
    kept = await hub.update("calc", {"id": "calc", "label": "계산"}, admin)  # 보내지 않은 값은 그대로
    assert kept["max_doc_grade"] == 2

    edited = await hub.update("calc", {"id": "calc", "label": "계산기", "tools": [
        {"id": "calc__add_row", "effect": "send"}, {"id": "calc__get_rate", "enabled": False}]}, admin)
    assert {t["id"]: (t["effect"], t["enabled"]) for t in edited["tools"]} == {
        "calc__get_rate": ("read", False), "calc__add_row": ("send", True)}
    assert "calc__get_rate" not in live and live["calc__add_row"].metadata["effect"] == "send"

    # 직원에게 보일 이름·한 줄 설명: 모델이 읽는 설명은 그대로이고, 비우면 서버가 준 이름으로 돌아간다. 기본 서버는 못 바꾼다
    named = await hub.update("calc", {"id": "calc", "label": "계산기", "tools": [
        {"id": "calc__add_row", "display_name": "줄 더하기", "summary": "표에 한 줄을 넣어요."}]}, admin)
    row = next(t for t in named["tools"] if t["id"] == "calc__add_row")
    assert (row["display_name"], row["summary"], row["effect"]) == ("줄 더하기", "표에 한 줄을 넣어요.", "send")
    shown = live["calc__add_row"]
    assert (shown.metadata["display_name"], shown.metadata["summary"]) == ("줄 더하기", "표에 한 줄을 넣어요.")
    assert shown.description == "add_row 설명"
    reset = await hub.update("calc", {"id": "calc", "label": "계산기", "tools": [
        {"id": "calc__add_row", "display_name": "", "summary": " "}]}, admin)
    row = next(t for t in reset["tools"] if t["id"] == "calc__add_row")
    assert (row["display_name"], row["summary"]) == ("calc: add_row", None) and "summary" not in live["calc__add_row"].metadata
    with pytest.raises(McpError):
        await hub.update("gmail", {"id": "gmail", "label": "Gmail", "tools": [{"id": "send_mail", "display_name": "x"}]}, admin)

    reachable.pop("https://calc.test/mcp")
    broken = await hub.refresh("calc")
    assert broken["status"] == "unreachable" and "calc__add_row" not in live
    assert [p.status for p in await hub.history("calc", 10)][:2] == ["unreachable", "connected"]
    await hub.delete("calc", admin)
    async with db_sessions() as session:  # 등록·수정·삭제가 모두 감사 로그에 남는다
        logs = [log for log in await session.scalars(select(AuditLog).where(
            AuditLog.target_type == "mcp_server", AuditLog.user_id == admin.id).order_by(AuditLog.id))
            if log.context["server_id"] == "calc"]
    assert [log.event_type for log in logs] == ["mcp_server_created", *["mcp_server_changed"] * 5, "mcp_server_deleted"]
    assert logs[1].context["changes"] == {"max_doc_grade": [None, 2]} and logs[2].context["changes"] == {}
    assert logs[3].context["changes"]["tool:calc__add_row"] == [None, {"effect": "send"}]
    assert {s["id"] for s in await hub.list()} == before
    assert not any(name.startswith("calc__") for name in hub.destinations)
    assert not any(name.startswith("calc__") for name in live)


async def test_workflow_draft_retries_until_graph_is_valid():
    agents = [{"id": 7, "name": "심사 요약", "description": "", "latest_version_no": 2}]
    bad = {"graph": {"nodes": [{"id": "start", "type": "start", "data": {}},
                               {"id": "n1", "type": "agent", "data": {"agent_id": 99, "version_no": 1, "task": "x"}}],
                     "edges": [{"source": "start", "target": "n1"}]}}
    good = {"graph": {"inputs": [{"key": "customer", "type": "string", "description": "고객"}],
                      "nodes": [{"id": "start", "type": "start", "data": {}},
                                {"id": "n1", "type": "agent", "data": {"agent_id": 7, "version_no": 2,
                                                                      "task": "{{input.customer}} 심사 요약"}},
                                {"id": "n2", "type": "end", "data": {}}],
                      "edges": [{"source": "start", "target": "n1"}, {"source": "n1", "target": "n2"}]},
            "summary": "심사 요약 한 단계"}
    model = scripted(AIMessage(content=json.dumps(bad)), AIMessage(content=json.dumps(good, ensure_ascii=False)))
    graph, summary = await draft_workflow(model, "고객 심사 요약", agents, make_tools([]))
    assert summary == "심사 요약 한 단계"
    assert [n["id"] for n in graph["nodes"]] == ["start", "n1", "n2"] and graph["edges"][0]["id"] == "e1"

    again = scripted(*[AIMessage(content=json.dumps(bad))] * load_yaml("workflow_draft.yaml")["max_attempts"])
    with pytest.raises(DraftError, match="초안을 만들지 못했어요"):
        await draft_workflow(again, "고객 심사 요약", agents, make_tools([]))


async def test_workflow_draft_tidies_shape_mistakes_but_not_meaning():
    """버전을 'v2' 로, 넘길 값을 {이름: 값} 으로, 숫자를 그대로 적은 정도는 다시 시키지 않고 고쳐 받는다."""
    agents = [{"id": 7, "name": "심사 요약", "description": "", "latest_version_no": 2}]
    tools = make_tools([])
    graph = {"nodes": [
        {"id": "start", "type": "start", "data": None},
        {"id": "n1", "type": "agent", "data": {"agent_id": "7", "version_no": "v1", "task": "요약", "outputs": None}},
        {"id": "n2", "type": "tool", "data": {"tool_id": "search_doc", "args": {"query": 3, "made_up": "x"}}},
        {"id": "n3", "type": "notify", "data": {"title": "끝", "channel": None, "message": "{{n2.result}}"}},
        {"id": "n4", "type": "end", "data": {"outputs": [{"key": "ok", "value": True}]}}],
        "edges": [{"source": a, "target": b} for a, b in (("start", "n1"), ("n1", "n2"), ("n2", "n3"), ("n3", "n4"))]}
    made, _ = await draft_workflow(scripted(AIMessage(content=json.dumps({"graph": graph}))), "요약", agents, tools)
    data = {n["id"]: n["data"] for n in made["nodes"]}
    assert (data["n1"]["agent_id"], data["n1"]["version_no"]) == (7, 2)
    assert data["n2"]["args"] == [{"key": "query", "value": "3"}] and data["n3"]["channel"] == "inbox"
    assert data["n4"]["outputs"] == [{"key": "ok", "value": "true"}]


async def test_workflow_draft_sends_back_graphs_that_run_differently_from_the_request():
    """요약에는 나뉜다고 적고 실제로는 모두 도는 연결, 조회만 하고 쓰지 않는 결과는 이유를 알려 주고 다시 시킨다."""
    agents = [{"id": 7, "name": "메모 요약", "description": "", "latest_version_no": 1}]
    memo = {"id": "n1", "type": "agent", "data": {"label": "메모 요약", "agent_id": 7, "version_no": 1, "task": "요약",
                                                  "outputs": [{"key": "grade", "type": "string"}]}}
    rest = [{"id": "start", "type": "start", "data": {}}, {"id": "ap", "type": "approval", "data": {}},
            {"id": "no", "type": "notify", "data": {"title": "알림"}}, {"id": "end", "type": "end", "data": {}}]

    def answer(nodes, *edges):
        links = [dict(zip(("source", "target", "branch"), edge)) for edge in edges]
        return AIMessage(content=json.dumps({"graph": {"nodes": [*rest, *nodes], "edges": links}}))

    tail = (("ap", "end", "approved"), ("no", "end"))
    skips = answer([memo], ("start", "n1"), ("n1", "ap", "gt"), ("n1", "no", "default"), *tail)
    switch = {"id": "sw", "type": "switch", "data": {"cases": [{"id": "bc", "attr": "n1.grade", "op": "in", "value": ["B", "C"]}]}}
    good = answer([memo, switch], ("start", "n1", "approved"), ("n1", "sw"), ("sw", "ap", "bc"), ("sw", "no", "default"), *tail)
    made, _ = await draft_workflow(scripted(skips, good), "B나 C면 승인", agents, make_tools([]))
    assert next(n for n in made["nodes"] if n["id"] == "sw")["data"]["cases"][0]["value"] == "B, C"
    assert "branch" not in made["edges"][0]  # 갈 곳이 하나면 갈래 이름만 지운다

    # 조건을 적어 놓고 나누지 않은 답도 다시 시킨다
    flat = json.loads(answer([memo], ("start", "n1"), ("n1", "ap"), ("ap", "no", "rejected"), *tail).content)
    forgot = AIMessage(content=json.dumps({"conditions": ["B나 C면 승인"], **flat}))
    made, _ = await draft_workflow(scripted(forgot, good), "B나 C면 승인", agents, make_tools([]))
    assert any(n["type"] == "switch" for n in made["nodes"])

    # 필요하다고 적은 툴을 아무 칸도 쓰지 않으면 다시 시킨다. 고른 에이전트가 가진 툴이면 괜찮다
    needs = AIMessage(content=json.dumps({"needs": ["search_doc", "없는툴"], **json.loads(good.content)}))
    with pytest.raises(DraftError) as failed:
        await draft_workflow(scripted(*[needs] * load_yaml("workflow_draft.yaml")["max_attempts"]), "찾기", agents, make_tools([]))
    assert "needs" in str(failed.value.__cause__)  # 이유는 모델과 서버 기록에만 남긴다
    holder = [{**agents[0], "published_spec": {"tools": ["search_doc"]}}]
    assert (await draft_workflow(scripted(needs), "찾기", holder, make_tools([])))[0]["nodes"]

    find = {"id": "n1", "type": "tool", "data": {"tool_id": "search_doc", "args": {"query": "여비"}}}
    unused = answer([find], ("start", "n1"), ("n1", "ap"), ("ap", "no", "approved"), ("no", "end"))
    with pytest.raises(DraftError) as failed:
        await draft_workflow(scripted(*[unused] * load_yaml("workflow_draft.yaml")["max_attempts"]), "여비 찾기", agents, make_tools([]))
    assert "{{n1.result}}" in str(failed.value.__cause__)


async def test_workflow_draft_prompt_example_passes_the_same_check():
    """안내문의 예시가 게시 검사를 통과해야 한다. 툴은 넘길 값 이름까지 적는다."""
    seen = []

    class Model:
        def bind(self, **_):
            return self

        async def ainvoke(self, messages):
            seen.append(messages[0].content)
            return AIMessage(content=seen[0].split("바꿔 쓴다):", 1)[1])

    graph, _ = await draft_workflow(Model(), "점검", [{"id": 1, "name": "점검", "latest_version_no": 1}], make_tools([]))
    assert [n["type"] for n in graph["nodes"]] == ["start", "agent", "switch", "notify", "end"]
    assert "agent_id 1, version_no 1" in seen[0] and "query(필수)" in seen[0]
