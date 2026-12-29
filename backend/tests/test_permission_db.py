"""권한 저장소를 실제 DB 에 붙여 본다 (tests/conftest.py 의 되돌리는 트랜잭션 안에서)."""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import text

from agents.deep.builder import AgentSpec, build_agent
from core.middleware.stack import GuardDeps, load_middleware_config, middleware_factory
from core.run_context import RunContext
from permission.checker import CachedPolicyChecker
from permission.contracts import Decision, PermissionResult, Principal, ToolCall
from permission.store import build_permission_stores, load_permission_config
from tests.conftest import needs_db
from tests.fakes import call_tool, make_tools, scripted, test_catalog

pytestmark = needs_db


@pytest.fixture
async def sessions(db_sessions):
    factory = db_sessions
    async with factory() as s:
        dept = await s.scalar(text("INSERT INTO dept (name) VALUES ('시험부') RETURNING id"))
        await s.execute(text("INSERT INTO users (login_id, name, dept_id, security_grade) "
                             "VALUES ('t-alice', '시험', :d, 2)"), {"d": dept})
        user = await s.scalar(text("SELECT id FROM users WHERE login_id = 't-alice'"))
        doc = await s.scalar(text("INSERT INTO doc (owner_user_id, owner_dept_id, title, category, security_grade) "
                                  "VALUES (:u, :d, '시험 문서', '내규', 4) RETURNING id"), {"u": user, "d": dept})
        await s.execute(text("""INSERT INTO policy_rule (policy_rule_id, priority, tool, decision, roles, conditions, reason)
            VALUES ('deny-send-high-label', 10, 'send_mail', 'deny', '{}',
                    '[{"attr": "envelope.label", "op": "gt", "value_from": "principal.security_grade"}]',
                    '읽은 문서 등급이 본인 등급보다 높아 보낼 수 없습니다'),
                   ('allow-all', 20, '*', 'allow', '{}', NULL, NULL),
                   ('off', 0, '*', 'deny', '{}', NULL, '꺼진 규칙')"""))
        await s.execute(text("UPDATE policy_rule SET enabled = false WHERE policy_rule_id = 'off'"))
        await s.commit()
    factory.doc_id = str(doc)
    yield factory


async def test_rules_audit_and_grades_from_db(sessions):
    stores = build_permission_stores(load_permission_config(), sessions)
    rules = await stores.checker.rules()
    fixture_ids = {"deny-send-high-label", "allow-all", "off"}
    assert [r.id for r in rules if r.id in fixture_ids] == ["deny-send-high-label", "allow-all"]
    assert await stores.doc_grades([sessions.doc_id, "999999999", "abc"]) == {sessions.doc_id: 4}


async def test_agent_run_denies_send_after_reading_high_grade_doc(sessions):
    """DB 정책 + DB 문서 등급 + DB 감사 로그로 실제 에이전트를 돌린다."""
    stores = build_permission_stores(load_permission_config(), sessions)
    executed: list[str] = []
    tools = make_tools(executed)

    @tool
    def read_doc() -> str:
        """문서를 읽는다."""
        executed.append("read_doc")
        return f'{{"doc_id": "{sessions.doc_id}", "text": "내용"}}'

    read_doc.metadata = {"effect": "read"}
    tools["read_doc"] = read_doc
    deps = GuardDeps(checker=stores.checker, audit=stores.audit, tools=tools, doc_grades=stores.doc_grades)
    model = scripted(call_tool("read_doc", {}, "c1"), call_tool("send_mail", {"to": "x@y.z"}, "c2"),
                     AIMessage(content="끝"))
    agent = build_agent(AgentSpec(name="m", system_prompt="", tools=("read_doc", "send_mail")), tools=tools,
                        resolve_model=lambda _: model,
                        middleware=middleware_factory(load_middleware_config(), deps, test_catalog()),
                        checkpointer=InMemorySaver())
    state = await agent.ainvoke({"messages": [{"role": "user", "content": "읽고 보내"}]},
                                config={"configurable": {"thread_id": "t"}},
                                context=RunContext(principal=Principal(user_id="t-alice", attributes={"security_grade": 2}),
                                                   session_id="s"))
    assert executed == ["read_doc"] and state["doc_label"] == 4

    async with sessions() as s:
        rows = (await s.execute(text("SELECT tool_name, decision, rule_id, executed, context->'envelope'->>'label' "
                                     "FROM audit_log a JOIN users u ON u.id = a.user_id "
                                     "WHERE u.login_id = 't-alice' ORDER BY a.id"))).all()
    assert [tuple(r) for r in rows] == [
        ("read_doc", Decision.ALLOW.value, "allow-all", True, None),
        ("send_mail", Decision.DENY.value, "deny-send-high-label", False, "4"),
    ]


async def test_audit_needs_known_user(sessions):
    from permission.contracts import AuditRecord, PermissionResult, ToolCall

    stores = build_permission_stores(load_permission_config(), sessions)
    record = AuditRecord(call=ToolCall(call_id="c", tool_name="x", arguments={}, principal=Principal(user_id="nobody"),
                                       session_id="s"), result=PermissionResult(Decision.ALLOW))
    with pytest.raises(LookupError):
        await stores.audit.log(record)


async def test_escalate_rule_only_makes_decisions_stricter(sessions):
    """올리기 규칙(보낼 글의 Siren 위험 분류): 허용 → 상급자 승인, 거부는 그대로, 걸린 게 없으면 그대로."""
    async with sessions() as s:
        dept = await s.scalar(text("SELECT dept_id FROM users WHERE login_id = 't-alice'"))
        head = await s.scalar(text("INSERT INTO users (login_id, name, dept_id, security_grade) "
                                   "VALUES ('t-head', '부서장', :d, 3) RETURNING id"), {"d": dept})
        await s.execute(text("INSERT INTO user_role (user_id, role) VALUES (:u, 'dept_head')"), {"u": head})
        await s.execute(text("UPDATE dept SET head_user_id = :u WHERE id = :d"), {"u": head, "d": dept})
        await s.execute(text("""INSERT INTO policy_rule (policy_rule_id, priority, tool, decision, roles, conditions, reason, mode)
            VALUES ('t-risk', 5, '*', 'ask', '{}', '[{"attr": "content.risk", "op": "ne", "value": []}]', '위험 분류', 'escalate'),
                   ('t-review', 6, 'review', 'ask', '{}', NULL, '검토 필요', 'enforce')"""))
        await s.commit()
    checker = build_permission_stores(load_permission_config(), sessions).checker
    alice = Principal(user_id="t-alice", roles=("member",), attributes={"security_grade": 2})

    def send(tool, risk, **context):
        return ToolCall("c", tool, {}, alice, "s", context={"tool": {"effect": "send"}, "content": {"risk": risk}, **context})

    raised = await checker.check(send("notify", ["I3"]))
    assert (raised.decision, raised.rule_id, raised.approver) == (Decision.ASK, "t-risk", "t-head")
    assert (await checker.check(send("notify", []))).decision is Decision.ALLOW
    kept = await checker.check(send("review", ["I3"]))  # 원래 승인인 규칙: 그 흐름 그대로, 사유만 덧붙인다
    assert (kept.decision, kept.rule_id, kept.approver) == (Decision.ASK, "t-review", None)
    assert kept.reason.startswith("검토 필요 위험 분류")  # 공용 DB 의 org-content-risk 도 맞으면 그 사유가 뒤에 붙는다
    denied = await checker.check(send("send_mail", ["I3"], envelope={"label": 4}))
    assert (denied.decision, denied.rule_id) == (Decision.DENY, "deny-send-high-label")


async def test_internal_mail_is_denied_when_document_grade_is_above_recipient(sessions, monkeypatch):
    """읽은 문서의 등급이 받는 사람보다 높으면 막고 그 이유를 말한다. 한 명만 낮아도 막고, 등급을 모르면 막는다."""
    async with sessions() as s:
        dept = await s.scalar(text("SELECT dept_id FROM users WHERE login_id = 't-alice'"))
        for login, grade in (("t-head", 3), ("t-low", 1), ("t-same", 2)):
            user = await s.scalar(text("INSERT INTO users (login_id, name, dept_id, security_grade) "
                                       "VALUES (:l, '시험', :d, :g) RETURNING id"), {"l": login, "d": dept, "g": grade})
            await s.execute(text("INSERT INTO mail_account (owner_user_id, email) VALUES (:u, :e)"),
                            {"u": user, "e": f"{login}@example.test"})
            if login == "t-head":
                await s.execute(text("INSERT INTO user_role (user_id, role) VALUES (:u, 'dept_head')"), {"u": user})
                await s.execute(text("UPDATE dept SET head_user_id = :u WHERE id = :d"), {"u": user, "d": dept})
        await s.commit()

    async def internal_mail(self, call):
        return PermissionResult(Decision.ASK, "사내 메일", "org-internal-mail")

    monkeypatch.setattr(CachedPolicyChecker, "check", internal_mail)
    checker = build_permission_stores(load_permission_config(), sessions).checker
    alice = Principal(user_id="t-alice", roles=("member",), attributes={"security_grade": 2})

    async def send(*to, **envelope):
        return await checker.check(ToolCall("c", "send_mail", {"to": [f"{t}@example.test" for t in to]}, alice, "s",
                                            context={"tool": {"effect": "send"}, "envelope": envelope}))

    assert (await send("t-same", label=2)).approver == "t-head"
    assert (await send("t-low", label=1)).approver == "t-head"
    for to in (("t-low",), ("t-same", "t-low")):
        denied = await send(*to, label=2)
        assert (denied.decision, denied.rule_id) == (Decision.DENY, "org-recipient-grade")
        assert "받는 사람의 열람 등급보다 높아" in denied.reason and "t-low" not in denied.reason
    unknown = await send("t-same", sources=["1"])
    assert (unknown.decision, unknown.rule_id) == (Decision.DENY, "org-recipient-grade")
    assert "등급을 확인할 수 없어" in unknown.reason

    # 등급이 맞아도 받는 사람이 볼 수 없는 문서면 막는다. 확인할 함수를 넣지 않은 서버에서도 막는다
    async def unreadable(session, reader_id, doc_ids, owner_id):
        reader, owner = [await session.scalar(text("SELECT login_id FROM users WHERE id = :i"), {"i": i}) for i in (reader_id, owner_id)]
        assert owner == "t-alice"
        return set(doc_ids) if reader == "t-same" else set()

    assert (await send("t-head", label=2, sources=["1"])).rule_id == "org-recipient-access"
    checker = build_permission_stores(load_permission_config(), sessions, unreadable=unreadable).checker
    assert (await send("t-head", label=2, sources=["1"])).approver == "t-head"
    for to in (("t-same",), ("t-head", "t-same")):
        denied = await send(*to, label=2, sources=["1"])
        assert (denied.decision, denied.rule_id) == (Decision.DENY, "org-recipient-access")
