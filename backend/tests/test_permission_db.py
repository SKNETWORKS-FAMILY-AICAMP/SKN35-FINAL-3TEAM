"""권한 저장소를 실제 DB 에 붙여 본다. .env 의 DATABASE_URL 이 있을 때만 돈다.

공용 DB 를 더럽히지 않도록 연결 하나에 바깥 트랜잭션을 열고, 저장소의 commit 은 savepoint 로 받은 뒤 끝에 모두 되돌린다.
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from dotenv import load_dotenv
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from agents.deep.builder import AgentSpec, build_agent
from core.middleware.stack import GuardDeps, load_middleware_config, middleware_factory
from core.run_context import RunContext
from permission.contracts import Decision, Principal
from permission.store import build_permission_stores, load_permission_config
from tests.fakes import call_tool, make_tools, scripted, test_catalog

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
pytestmark = pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="DATABASE_URL 없음 (실제 DB 시험 건너뜀)")


@pytest.fixture
async def sessions():
    from db.engine import database_url

    engine = create_async_engine(database_url())
    async with engine.connect() as conn:
        outer = await conn.begin()

        @asynccontextmanager
        async def factory():
            async with AsyncSession(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False) as s:
                yield s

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
        try:
            yield factory
        finally:
            await outer.rollback()
    await engine.dispose()


async def test_rules_audit_and_grades_from_db(sessions):
    stores = build_permission_stores(load_permission_config(), sessions)
    rules = await stores.checker.rules()
    assert [r.id for r in rules] == ["deny-send-high-label", "allow-all"]  # 꺼진 규칙은 빠지고 priority 순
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
