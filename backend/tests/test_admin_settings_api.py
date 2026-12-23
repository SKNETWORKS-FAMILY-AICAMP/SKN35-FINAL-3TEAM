"""관리자 설정 API: 정책 규칙 CRUD, 지식 문서 목록, MCP 서버 등록·수정, 워크플로 초안. (화면 권한은 test_screen_operations)"""

import json
from contextlib import AsyncExitStack
from hashlib import sha256
from secrets import token_urlsafe
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage
from sqlalchemy import select, update

from app.main import app
from app.services.agent_drafts import DraftError
from app.services.auth import hash_password
from app.services.mcp_servers import McpError, McpHub
from core.middleware.egress import Destination
from app.services.workflow_drafts import draft_workflow
from db.engine import get_session
from db.models import AuditLog, Doc, DocVersion, User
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
        for grade, name in ((2, title), (5, f"{title} 비밀")):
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
            assert (await admin.post("/api/admin/policy-rules", json=rule)).status_code == 201
            assert (await admin.post("/api/admin/policy-rules", json=rule)).status_code == 409
            url = f"/api/admin/policy-rules/{rule['policy_rule_id']}"
            assert (await admin.put(url, json={**rule, "mode": "observe"})).json()["mode"] == "observe"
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

    reachable.pop("https://calc.test/mcp")
    broken = await hub.refresh("calc")
    assert broken["status"] == "unreachable" and "calc__add_row" not in live
    assert [p.status for p in await hub.history("calc", 10)][:2] == ["unreachable", "connected"]
    await hub.delete("calc", admin)
    async with db_sessions() as session:  # 등록·수정·삭제가 모두 감사 로그에 남는다
        logs = [log for log in await session.scalars(select(AuditLog).where(
            AuditLog.target_type == "mcp_server", AuditLog.user_id == admin.id).order_by(AuditLog.id))
            if log.context["server_id"] == "calc"]
    assert [log.event_type for log in logs] == ["mcp_server_created", *["mcp_server_changed"] * 3, "mcp_server_deleted"]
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

    again = scripted(AIMessage(content=json.dumps(bad)), AIMessage(content=json.dumps(bad)))
    with pytest.raises(DraftError, match="초안 그래프"):
        await draft_workflow(again, "고객 심사 요약", agents, make_tools([]))
