"""워크플로 게시·되돌리기·실행 기록 — 실제 DB, 마이그레이션 0021 필요. DB 가 없으면 건너뜀.

바깥 트랜잭션 하나 안에서 commit 을 savepoint 로 돌리고 끝에 되돌린다 (DB 에 테스트 데이터가 남지 않는다).
"""

from __future__ import annotations

import json
import uuid
from contextlib import asynccontextmanager

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from contracts.permission import Principal
from tests.db.test_db_stores import _url
from tests.fakes import FakeRegistry, MemoryAudit, ScriptedChecker, ScriptedLLM


def node(nid, kind, **data):
    return {"id": nid, "position": {"x": 0, "y": 0}, "data": {"kind": kind, "name": data.pop("name", kind), **data}}


def edge(source, target, handle="out"):
    return {"source": source, "target": target, "sourceHandle": handle, "targetHandle": "in"}


def graph(prompt):
    return {"nodes": [node("1", "start"), node("3", "llm", prompt=prompt), node("2", "end")],
            "edges": [edge("1", "3"), edge("3", "2")]}


@pytest_asyncio.fixture
async def env(monkeypatch):
    url = _url()
    if not url:
        pytest.skip("DATABASE_URL 없음")
    engine = create_async_engine(url)
    try:
        async with engine.connect() as c:
            if not await c.scalar(text("SELECT to_regclass('workflow_run') IS NOT NULL")):
                pytest.skip("마이그레이션 0021 전 DB")
            await c.rollback()
            tx = await c.begin()

            @asynccontextmanager
            async def sessions():
                async with AsyncSession(bind=c, expire_on_commit=False,
                                        join_transaction_mode="create_savepoint") as s:
                    yield s

            tag = uuid.uuid4().hex[:6]
            dept = await c.scalar(text("INSERT INTO dept (name) VALUES (:n) RETURNING id"), {"n": f"부서-{tag}"})
            uid = await c.scalar(text("INSERT INTO users (login_id, name, dept_id, security_grade) "
                                      "VALUES (:l, :l, :d, 3) RETURNING id"), {"l": f"wf-{tag}", "d": dept})
            user = Principal(f"wf-{tag}", ("member",), {"dept_id": dept, "security_grade": 3, "user_pk": uid})

            import db.engine
            from routers import page_permissions, workflows
            monkeypatch.setattr(db.engine, "session_scope", sessions)
            monkeypatch.setattr(workflows, "session_scope", sessions)

            async def all_rules(_user):
                return {}
            monkeypatch.setattr(page_permissions, "load_rules", all_rules)
            monkeypatch.setattr(page_permissions, "can_access", lambda *_: True)
            yield {"user": user, "uid": uid, "conn": c}
            await tx.rollback()
    except (OSError, DBAPIError) as e:
        pytest.skip(f"DB 에 붙을 수 없음: {type(e).__name__}")
    finally:
        await engine.dispose()


def client_for(user, script):
    from fastapi import FastAPI

    from permission.approval import FutureApprovalHandler
    from routers import workflows
    from routers.deps import current_user, get_services
    from services.agents import InMemoryAgentStore
    from services.container import AppServices

    svc = AppServices(llm=ScriptedLLM(script), tools=FakeRegistry([]), checker=ScriptedChecker({}),
                      approvals=FutureApprovalHandler(5.0), audit=MemoryAudit(), users=None)
    svc.agents = InMemoryAgentStore()
    app = FastAPI()
    app.include_router(workflows.router)
    app.dependency_overrides[current_user] = lambda: user
    app.dependency_overrides[get_services] = lambda: svc
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test"), svc


async def test_publish_restore_and_chat_reads_published(env):
    from services.workflow_runs import load_release

    client, _ = client_for(env["user"], [])
    async with client:
        made = (await client.post("/api/workflows", json={"name": "보고서", "graph": graph("v1")})).json()
        wid = made["id"]
        assert made["published_release_no"] is None and await load_release(wid) is None  # 게시 전엔 채팅이 못 쓴다

        first = (await client.post(f"/api/workflows/{wid}/publish", json={"note": "첫 게시"})).json()
        assert first["release"]["release_no"] == 1 and first["agent"]["workflow_id"] == wid

        saved = (await client.put(f"/api/workflows/{wid}", json={
            "name": "보고서", "graph": graph("v2"), "version": made["version"]})).json()
        assert saved["published_release_no"] == 1 and saved["unpublished_changes"] is True
        assert (await load_release(wid))[1]["nodes"][1]["data"]["prompt"] == "v1"  # 저장만으로는 채팅이 안 바뀐다

        await client.post(f"/api/workflows/{wid}/publish")
        assert (await load_release(wid))[0] == 2
        listed = (await client.get("/api/workflows")).json()
        assert next(w for w in listed if w["id"] == wid)["unpublished_changes"] is False

        restored = (await client.post(f"/api/workflows/{wid}/releases/1/restore")).json()
        assert restored["graph"]["nodes"][1]["data"]["prompt"] == "v1" and restored["unpublished_changes"] is True
        assert [r["release_no"] for r in (await client.get(f"/api/workflows/{wid}/releases")).json()] == [2, 1]
        assert (await client.post(f"/api/workflows/{wid}/releases/9/restore")).status_code == 404


async def test_test_run_is_recorded_for_the_runner_only(env):
    client, _ = client_for(env["user"], [{"content": "결과 문장"}])
    async with client:
        wid = (await client.post("/api/workflows", json={"name": "기록", "graph": graph("{{input}} 요약")})).json()["id"]
        response = await client.post("/api/workflows/run", json={
            "graph": graph("{{input}} 요약"), "input": "긴 글", "workflow_id": wid})
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        assert events[-1]["status"] == "completed"

        runs = (await client.get(f"/api/workflows/{wid}/runs")).json()
        assert len(runs) == 1 and runs[0]["trigger"] == "test" and runs[0]["status"] == "completed"
        assert runs[0]["id"] == events[0]["run_id"] and runs[0]["llm_calls"] == 1
        detail = (await client.get(f"/api/workflows/{wid}/runs/{runs[0]['id']}")).json()
        assert detail["output"] == "결과 문장" and [s["node_id"] for s in detail["steps"]] == ["1", "3", "2"]
        assert {s["status"] for s in detail["steps"]} == {"done"}

    other = Principal("other", ("member",), {"user_pk": env["uid"] + 10_000_000})
    client, _ = client_for(other, [])
    async with client:  # 남의 워크플로 기록은 못 본다
        assert (await client.get(f"/api/workflows/{wid}/runs")).status_code == 404
