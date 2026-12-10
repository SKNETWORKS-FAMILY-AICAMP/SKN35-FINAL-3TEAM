"""커스텀 에이전트: 조회·관리 권한 표, API, 채팅 연결."""

from __future__ import annotations

import json

import httpx
import pytest

from contracts.permission import Decision, PolicyRule, Principal, ToolCall
from main import create_app
from permission import create_checker
from permission.approval import FutureApprovalHandler
from permission.audit import JsonlAuditLogger
from services import agents as rules
from services.agents import Agent
from services.container import AppServices
from services.users import UserDirectory
from tests.fakes import ScriptedLLM
from tools.arithmetic import arithmetic_tools
from tools.registry import SimpleToolRegistry

KIM = Principal("kim", ("member",), {"dept_id": 10})  # 만든 사람
CHOI = Principal("choi", ("member",), {"dept_id": 10})  # 같은 부서 동료
LEE = Principal("lee", ("dept_head",), {"dept_id": 10})  # kim 의 부서장
HAN = Principal("han", ("dept_head",), {"dept_id": 20})  # 다른 부서 부서장
PARK = Principal("park", ("member",), {"dept_id": 20})  # 다른 부서
ADMIN = Principal("admin", ("admin",), {"dept_id": 1})
USERS = {p.user_id: p for p in (KIM, CHOI, LEE, HAN, PARK, ADMIN)}


def agent(scope="personal", status="active", disabled_by=None) -> Agent:
    return Agent("a1", "kim", 10, "계산", "p", scope=scope, status=status, disabled_by=disabled_by)


# ── 권한 표 ─────────────────────────────────────────────────

@pytest.mark.parametrize("who, scope, view, edit, disable", [
    (KIM, "personal", True, True, True),     # 주인: 다 함
    (CHOI, "personal", False, False, False),  # 동료: 개인 에이전트는 못 봄
    (CHOI, "dept", True, False, False),       # 부서 공유면 봄, 관리는 못 함
    (PARK, "dept", False, False, False),      # 다른 부서는 부서 공유를 못 봄
    (PARK, "company", True, False, False),    # 전사 공유는 다 봄
    (LEE, "personal", False, False, True),    # 부서장: 부서원 개인 것은 목록엔 없고 부서 에이전트 관리에서 비활성화만
    (KIM, "dept", True, False, False),        # 주인도 부서 공유되면 관리는 부서장에게 넘어감 (12/09)
    (LEE, "dept", True, True, True),          # 부서장: 부서 공유된 것은 수정·삭제·비활성화 다 함
    (LEE, "company", True, False, False),     # 전사 공유는 admin 이 관리
    (KIM, "company", True, False, False),
    (ADMIN, "company", True, True, True),
    (HAN, "personal", False, False, False),   # 다른 부서 부서장은 못 봄
    (ADMIN, "personal", True, True, True),    # admin: 전부
])
def test_permission_table(who, scope, view, edit, disable):
    a = agent(scope)
    assert (rules.can_view(who, a), rules.can_edit(who, a), rules.can_disable(who, a)) == (view, edit, disable)


def test_disabled_agent_is_hidden_from_shared_users_and_unusable():
    a = agent("company", status="disabled", disabled_by="lee")
    assert not rules.can_view(PARK, a)
    assert rules.can_view(KIM, a) and not rules.can_use(KIM, a)


def test_owner_cannot_reenable_what_dept_head_disabled():
    assert not rules.can_enable(KIM, agent(status="disabled", disabled_by="lee"))
    assert rules.can_enable(KIM, agent(status="disabled", disabled_by="kim"))
    assert rules.can_enable(LEE, agent("dept", status="disabled", disabled_by="lee"))
    assert rules.can_enable(LEE, agent(status="disabled", disabled_by="lee"))  # 개인 것도 부서 에이전트 관리에서 다시 켠다
    assert rules.can_manage_dept(LEE, agent()) and not rules.can_manage_dept(HAN, agent())
    assert not rules.can_manage_dept(KIM, agent())  # 내 것은 관리 목록에 넣지 않는다
    assert not rules.can_manage_dept(LEE, agent("dept")) and not rules.can_manage_dept(LEE, agent("company"))  # 공유된 것은 목록에 있다


# ── API ────────────────────────────────────────────────────

def h(p: Principal) -> dict[str, str]:
    return {"X-User-Id": p.user_id}


def make(script=(), tmp_path=None):
    svc = AppServices(
        llm=ScriptedLLM(list(script)),
        tools=SimpleToolRegistry(arithmetic_tools()),
        checker=create_checker(rules=[PolicyRule("all", "*", Decision.ALLOW)], default=Decision.DENY),
        approvals=FutureApprovalHandler(5),
        audit=JsonlAuditLogger(tmp_path / "audit.jsonl"),
        users=UserDirectory(USERS),
    )
    app = create_app(build=lambda: svc)
    app.state.services = svc
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test"), svc


BODY = {"name": "계산 도우미", "system_prompt": "계산은 툴로 한다.", "tools": ["add"]}


async def test_create_and_list(tmp_path):
    client, _ = make(tmp_path=tmp_path)
    r = await client.post("/api/agents", json=BODY, headers=h(KIM))
    assert r.status_code == 201
    a = r.json()
    assert (a["owner_user_id"], a["scope"], a["status"], a["tools"]) == ("kim", "personal", "active", ["add"])

    assert [x["agent_id"] for x in (await client.get("/api/agents?mine=true", headers=h(KIM))).json()] == [a["agent_id"]]
    assert (await client.get("/api/agents", headers=h(CHOI))).json() == []
    assert (await client.get("/api/agents", headers=h(LEE))).json() == []  # 부서장도 부서원 개인 에이전트는 안 보임
    assert len((await client.get("/api/agents", headers=h(ADMIN))).json()) == 1


async def test_tools_must_be_registered(tmp_path):
    client, _ = make(tmp_path=tmp_path)
    r = await client.post("/api/agents", json={**BODY, "tools": ["add", "rm_rf"]}, headers=h(KIM))
    assert r.status_code == 422 and "rm_rf" in r.json()["detail"]
    r = await client.post("/api/agents", json={**BODY, "tools": ["add", "add"]}, headers=h(KIM))
    assert r.status_code == 422
    tools = (await client.get("/api/tools", headers=h(KIM))).json()
    assert {t["name"]: t["display_name"] for t in tools}["add"] == "합계 계산"


async def test_update_rules(tmp_path):
    client, _ = make(tmp_path=tmp_path)
    aid = (await client.post("/api/agents", json=BODY, headers=h(KIM))).json()["agent_id"]
    url = f"/api/agents/{aid}"

    r = await client.patch(url, json={"name": "새 이름", "tools": ["add", "multiply"]}, headers=h(KIM))
    assert r.status_code == 200 and r.json()["name"] == "새 이름" and r.json()["tools"] == ["add", "multiply"]
    assert (await client.patch(url, json={"scope": "company"}, headers=h(KIM))).json()["scope"] == "personal"
    assert (await client.patch(url, json={"name": "x"}, headers=h(LEE))).status_code == 403  # 부서장은 수정 불가
    assert (await client.patch(url, json={"name": "x"}, headers=h(PARK))).status_code == 404  # 안 보이면 404
    assert (await client.patch(url, json={"name": "y"}, headers=h(ADMIN))).status_code == 200
    assert (await client.delete(url, headers=h(LEE))).status_code == 403
    assert (await client.delete(url, headers=h(KIM))).status_code == 204
    assert (await client.get(url, headers=h(KIM))).status_code == 404


async def test_dept_head_disables_and_owner_cannot_reenable(tmp_path):
    client, svc = make(tmp_path=tmp_path)
    aid = (await client.post("/api/agents", json=BODY, headers=h(KIM))).json()["agent_id"]
    ids = lambda r: [item["agent_id"] for item in r.json()]
    # 개인 것은 부서장 목록에 섞이지 않고, 부서 에이전트 관리에만 나온다
    assert aid not in ids(await client.get("/api/agents", headers=h(LEE)))
    dept = await client.get("/api/agents/dept", headers=h(LEE))
    assert ids(dept) == [aid] and dept.json()[0]["can_disable"] and not dept.json()[0]["can_edit"]
    assert (await client.get("/api/agents/dept", headers=h(HAN))).json() == []
    assert (await client.get("/api/agents/dept", headers=h(KIM))).status_code == 403  # 부서장만
    assert (await client.get(f"/api/agents/{aid}", headers=h(LEE))).status_code == 403  # 상세 열람·채팅은 안 됨
    await svc.agents.update(await svc.agents.get(aid), scope="dept")  # 부서 공유가 되면 목록에도 나온다
    assert aid in ids(await client.get("/api/agents", headers=h(LEE)))
    assert ids(await client.get("/api/agents/dept", headers=h(LEE))) == []  # 부서 에이전트 관리에서는 빠진다
    assert (await client.post(f"/api/agents/{aid}/disable", headers=h(HAN))).status_code == 404
    r = await client.post(f"/api/agents/{aid}/disable", headers=h(LEE))
    assert r.json()["status"] == "disabled"
    assert (await client.post(f"/api/agents/{aid}/enable", headers=h(KIM))).status_code == 403
    assert (await client.post(f"/api/agents/{aid}/enable", headers=h(LEE))).json()["status"] == "active"


# ── 채팅 연결 ───────────────────────────────────────────────

def call(cid, name, **args):
    return {"tool_calls": [{"id": cid, "name": name, "arguments": args}]}


async def test_chat_uses_agent_prompt_and_only_its_tools(tmp_path):
    client, svc = make([call("c1", "add", a=1, b=2), {"content": "3"}, {"content": "끝"}], tmp_path)
    aid = (await client.post("/api/agents", json=BODY, headers=h(KIM))).json()["agent_id"]

    r = await client.post("/api/chat/messages", json={"content": "1+2", "agent_id": aid}, headers=h(KIM))
    assert r.status_code == 200 and r.json()["message"] == "3"
    messages, tools = svc.llm.calls[0]
    assert [t.name for t in tools] == ["add"]
    assert messages[0].role == "system" and "계산은 툴로 한다." in messages[0].content
    rows = (tmp_path / "audit.jsonl").read_text()
    assert f'"agent_id": "{aid}"' in rows

    # 프롬프트를 고치면 이어지는 대화에도 바로 반영된다
    await client.patch(f"/api/agents/{aid}", json={"system_prompt": "바뀐 역할"}, headers=h(KIM))
    sid = r.json()["session_id"]
    await client.post("/api/chat/messages", json={"content": "또", "session_id": sid}, headers=h(KIM))
    sent = svc.llm.calls[-1][0]
    assert "바뀐 역할" in sent[0].content and [m.role for m in sent].count("system") == 1


async def test_chat_rejects_hidden_or_disabled_agent(tmp_path):
    client, _ = make([{"content": "ok"}], tmp_path)
    aid = (await client.post("/api/agents", json=BODY, headers=h(KIM))).json()["agent_id"]
    r = await client.post("/api/chat/messages", json={"content": "x", "agent_id": aid}, headers=h(PARK))
    assert r.status_code == 404

    sid = (await client.post("/api/chat/messages", json={"content": "x", "agent_id": aid}, headers=h(KIM))).json()["session_id"]
    await client.post(f"/api/agents/{aid}/disable", headers=h(ADMIN))
    r = await client.post("/api/chat/messages", json={"content": "y", "session_id": sid}, headers=h(KIM))
    assert r.status_code == 409


# ── 문서 고정 (2026-12-03 문서 중심 권한) ─────────────────────

PIN_DOCS = [
    {"doc_id": "1", "title": "가상 여신규정", "domain": "여신", "security_grade": 1},
    {"doc_id": "2", "title": "가상 여신 심사 지침", "domain": "여신", "scope": "job", "security_grade": 3},
    {"doc_id": "3", "title": "가상 부서 메모", "scope": "dept", "owner_dept_id": 10, "security_grade": 2},
]
G_KIM = Principal("kim", ("member",), {"dept_id": 10, "security_grade": 3, "job": "여신"})
G_PARK = Principal("park", ("member",), {"dept_id": 20, "security_grade": 2, "job": "수신"})
G_ADMIN = Principal("admin", ("admin",), {"dept_id": 1, "security_grade": 5})


def make_with_docs(tmp_path, script=()):
    from knowledge.catalog import MemoryDocCatalog

    client, svc = make(script, tmp_path)
    svc.users = UserDirectory({**USERS, "kim": G_KIM, "park": G_PARK, "admin": G_ADMIN})
    svc.doc_catalog = MemoryDocCatalog(PIN_DOCS)
    return client, svc


async def test_pinnable_docs_are_what_i_can_read(tmp_path):
    client, svc = make_with_docs(tmp_path)
    ids = lambda r: sorted(d["doc_id"] for d in r.json())  # noqa: E731
    assert ids(await client.get("/api/agent-docs", headers=h(G_KIM))) == ["1", "2", "3"]
    assert ids(await client.get("/api/agent-docs", headers=h(G_PARK))) == ["1"]  # 직무·부서·등급이 안 맞음
    svc.doc_catalog = None  # 문서 DB 를 안 쓰면 고를 문서가 없다
    assert (await client.get("/api/agent-docs", headers=h(G_KIM))).json() == []


async def test_pin_only_readable_docs_and_required_grade_is_computed(tmp_path):
    client, svc = make_with_docs(tmp_path)
    r = await client.post("/api/agents", json={**BODY, "doc_ids": ["1", "2", "3"]}, headers=h(G_KIM))
    assert r.status_code == 201
    a = r.json()
    assert (a["required_grade"], a["hidden_doc_count"]) == (3, 0)
    assert sorted(d["doc_id"] for d in a["docs"]) == ["1", "2", "3"]

    for bad in (["2"], ["9"], ["1", "1"]):  # 못 보는 문서, 없는 문서, 같은 문서 두 번
        assert (await client.post("/api/agents", json={**BODY, "doc_ids": bad}, headers=h(G_PARK))).status_code == 422
    assert (await client.post("/api/agents", json={**BODY, "doc_ids": ["1"]}, headers=h(G_PARK))).status_code == 201

    svc.doc_catalog = None
    r = await client.post("/api/agents", json={**BODY, "doc_ids": ["1"]}, headers=h(G_KIM))
    assert r.status_code == 422 and "DOC_STORE" in r.json()["detail"]


async def test_shared_agent_hides_unreadable_pins_but_stays_usable(tmp_path):
    client, svc = make_with_docs(tmp_path, [{"content": "ok"}])
    aid = (await client.post("/api/agents", json={**BODY, "doc_ids": ["1", "2", "3"]}, headers=h(G_KIM))).json()["agent_id"]
    await svc.agents.update(await svc.agents.get(aid), scope="company")

    seen = await client.get(f"/api/agents/{aid}", headers=h(G_PARK))
    assert seen.status_code == 200
    body = seen.json()
    assert [d["doc_id"] for d in body["docs"]] == ["1"] and body["hidden_doc_count"] == 2
    assert body["required_grade"] == 3
    assert "심사 지침" not in seen.text and "부서 메모" not in seen.text  # 못 보는 문서 제목은 알려 주지 않는다
    # 못 보는 고정 문서가 있어도 쓸 수는 있다 (검색에서만 빠진다)
    message = {"content": "계산해 줘", "agent_id": aid}
    assert (await client.post("/api/chat/messages", json=message, headers=h(G_PARK))).status_code == 200
    assert await svc.pinned_doc_ids(aid) == [1, 2, 3]  # 검색 도구는 이 목록 ∩ 볼 수 있는 문서 안에서만 찾는다

    # 복사본에는 복사하는 사람이 볼 수 있는 문서만 남는다
    copied = (await client.post(f"/api/agents/{aid}/copy", json={}, headers=h(G_PARK))).json()
    assert [d["doc_id"] for d in copied["docs"]] == ["1"]
    assert (copied["hidden_doc_count"], copied["required_grade"]) == (0, 1)

    admin_rows = (await client.get("/api/admin/agents", headers=h(G_ADMIN))).json()
    assert {r["agent_id"]: (r["required_grade"], r["doc_count"]) for r in admin_rows}[aid] == (3, 3)
    # 필요 등급은 관리자가 따로 정하지 않는다
    assert (await client.patch(f"/api/admin/agents/{aid}/grade", json={"min_grade": 1}, headers=h(G_ADMIN))).status_code in (404, 405)


async def test_owner_changes_or_clears_pins(tmp_path):
    client, svc = make_with_docs(tmp_path)
    aid = (await client.post("/api/agents", json={**BODY, "doc_ids": ["1", "2"]}, headers=h(G_KIM))).json()["agent_id"]
    url = f"/api/agents/{aid}"
    r = await client.patch(url, json={"name": "이름만"}, headers=h(G_KIM))  # doc_ids 를 안 보내면 그대로
    assert sorted(d["doc_id"] for d in r.json()["docs"]) == ["1", "2"]
    r = await client.patch(url, json={"doc_ids": ["3"]}, headers=h(G_KIM))
    assert [d["doc_id"] for d in r.json()["docs"]] == ["3"] and r.json()["required_grade"] == 2
    r = await client.patch(url, json={"doc_ids": []}, headers=h(G_KIM))
    assert (r.json()["docs"], r.json()["required_grade"]) == ([], 1)
    assert await svc.pinned_doc_ids(aid) is None  # 고정을 풀면 볼 수 있는 문서 전체
    assert await svc.pinned_doc_ids(None) is None and await svc.pinned_doc_ids("없음") is None


async def test_copy_own_and_shared_agents_creates_independent_private_versions(tmp_path):
    client, svc = make(tmp_path=tmp_path)
    original = (await client.post("/api/agents", json=BODY, headers=h(KIM))).json()
    aid = original["agent_id"]
    endpoint = f"/api/agents/{aid}/copy"
    own = await client.post(endpoint, json={"name": "새 수정본"}, headers=h(KIM))
    assert own.status_code == 201
    assert own.json()["agent_id"] != aid and own.json()["name"] == "새 수정본"
    assert (await client.post(endpoint, json={}, headers=h(PARK))).status_code == 404
    assert (await client.post(endpoint, json={}, headers=h(LEE))).status_code == 404

    await svc.agents.update(await svc.agents.get(aid), scope="company")
    shared = await client.post(endpoint, json={}, headers=h(PARK))
    assert shared.status_code == 201
    duplicate = shared.json()
    assert duplicate["name"] == original["name"] + " (복사본)"
    assert duplicate["agent_id"] not in (aid, own.json()["agent_id"])
    assert duplicate["owner_user_id"] == PARK.user_id and duplicate["scope"] == "personal"
    assert duplicate["system_prompt"] == original["system_prompt"] and duplicate["tools"] == original["tools"]
    assert duplicate["can_edit"] and duplicate["can_request_share"]
    copy_url = f"/api/agents/{duplicate['agent_id']}"
    assert (await client.get(copy_url, headers=h(CHOI))).status_code == 404
    assert (await client.patch(copy_url, json={"system_prompt": "사본 역할"}, headers=h(PARK))).status_code == 200
    assert (await svc.agents.get(aid)).system_prompt == original["system_prompt"]
    assert (await client.delete(copy_url, headers=h(PARK))).status_code == 204
    assert await svc.agents.get(aid) is not None
    assert (await client.post(f"/api/agents/{aid}/disable", headers=h(ADMIN))).status_code == 200
    assert (await client.post(endpoint, json={}, headers=h(KIM))).status_code == 404


# ── 공유 요청 ───────────────────────────────────────────────

def test_superior_is_dept_head_then_admin():
    users = UserDirectory(USERS)
    assert users.superior_of(KIM).user_id == "lee"
    assert users.superior_of(PARK).user_id == "han"
    assert users.superior_of(LEE).user_id == "admin"
    assert users.superior_of(ADMIN) is None
    lonely = Principal("solo", ("member",), {"dept_id": 99})  # 부서장 없는 부서
    assert users.superior_of(lonely).user_id == "admin"


async def _new_agent(client, who=KIM):
    return (await client.post("/api/agents", json=BODY, headers=h(who))).json()["agent_id"]


async def test_share_to_dept_needs_dept_head_approval(tmp_path):
    client, _ = make(tmp_path=tmp_path)
    aid = await _new_agent(client)

    r = await client.post(f"/api/agents/{aid}/share-requests", json={"scope": "dept", "comment": "팀 공용"}, headers=h(KIM))
    assert r.status_code == 201
    req = r.json()
    assert (req["approver_id"], req["status"], req["can_decide"]) == ("lee", "pending", False)

    # 승인 전에는 동료에게 안 보인다, 중복 요청은 막힌다
    assert (await client.get("/api/agents", headers=h(CHOI))).json() == []
    again = await client.post(f"/api/agents/{aid}/share-requests", json={"scope": "company"}, headers=h(KIM))
    assert again.status_code == 409
    agent = (await client.get(f"/api/agents/{aid}", headers=h(KIM))).json()
    assert agent["pending_share_scope"] == "dept" and agent["can_request_share"] is False

    # 받은 사람만 inbox 에 보이고 결정할 수 있다
    rid = req["request_id"]
    assert [x["request_id"] for x in (await client.get("/api/share-requests?box=inbox", headers=h(LEE))).json()] == [rid]
    assert (await client.get("/api/share-requests?box=inbox", headers=h(KIM))).json() == []
    assert (await client.get("/api/share-requests?surface=shares&box=received", headers=h(KIM))).json() == []
    assert (await client.get("/api/share-requests?surface=shares&box=outbox", headers=h(LEE))).json() == []
    assert [x["request_id"] for x in
            (await client.get("/api/share-requests?surface=shares&box=outbox", headers=h(KIM))).json()] == [rid]
    assert (await client.post(f"/api/share-requests/{rid}/approve", headers=h(CHOI))).status_code == 404
    assert (await client.post(f"/api/share-requests/{rid}/approve", headers=h(HAN))).status_code == 404
    assert (await client.post(f"/api/share-requests/{rid}/approve", headers=h(KIM))).status_code == 403  # 셀프 승인 불가

    done = await client.post(f"/api/share-requests/{rid}/approve?surface=shares", json={"comment": "좋아요"}, headers=h(LEE))
    assert done.json()["status"] == "approved" and done.json()["decided_by"] == "lee"
    assert (await client.post(f"/api/share-requests/{rid}/approve", headers=h(LEE))).status_code == 409

    # 같은 부서 동료는 보고 쓸 수 있고, 다른 부서는 못 본다
    assert [a["scope"] for a in (await client.get("/api/agents", headers=h(CHOI))).json()] == ["dept"]
    assert (await client.get("/api/agents", headers=h(PARK))).json() == []
    assert [x["status"] for x in (await client.get("/api/share-requests?box=outbox", headers=h(KIM))).json()] == ["approved"]
    assert [x["status"] for x in
            (await client.get("/api/share-requests?surface=shares&box=received", headers=h(LEE))).json()] == ["approved"]


async def test_reject_keeps_personal_and_admin_can_decide(tmp_path):
    client, _ = make(tmp_path=tmp_path)
    aid = await _new_agent(client)
    rid = (await client.post(f"/api/agents/{aid}/share-requests", json={"scope": "company"}, headers=h(KIM))).json()["request_id"]
    r = await client.post(f"/api/share-requests/{rid}/reject", json={"comment": "전사는 과함"}, headers=h(ADMIN))
    assert r.json()["status"] == "rejected" and r.json()["decision_comment"] == "전사는 과함"
    assert (await client.get(f"/api/agents/{aid}", headers=h(KIM))).json()["scope"] == "personal"


async def test_admin_share_queue_tracks_decisions_and_agent_activation(tmp_path):
    client, _ = make(tmp_path=tmp_path)
    aid = await _new_agent(client)
    endpoint = "/api/admin/share-requests"
    request = await client.post(f"/api/agents/{aid}/share-requests", json={"scope": "company"}, headers=h(KIM))
    rid = request.json()["request_id"]
    assert (await client.get(endpoint, headers=h(LEE))).status_code == 403
    pending = (await client.get(endpoint, headers=h(ADMIN))).json()
    assert pending[0]["request_id"] == rid and pending[0]["can_decide"]
    approve = f"/api/share-requests/{rid}/approve"
    assert (await client.post(f"/api/agents/{aid}/disable", headers=h(ADMIN))).status_code == 200
    assert (await client.post(approve, headers=h(ADMIN))).status_code == 409
    assert (await client.post(f"/api/agents/{aid}/enable", headers=h(ADMIN))).status_code == 200
    assert (await client.post(approve, headers=h(ADMIN), json={"comment": "공유 승인"})).status_code == 200
    history = (await client.get(endpoint, headers=h(ADMIN))).json()
    assert history[0]["status"] == "approved" and history[0]["decided_by"] == ADMIN.user_id
    assert history[0]["decision_comment"] == "공유 승인" and history[0]["decided_at"]
    assert not history[0]["can_decide"]


async def test_admin_tool_settings_filter_catalog_and_deny_execution(tmp_path):
    client, svc = make(tmp_path=tmp_path)
    endpoint = "/api/admin/tools/add"
    settings = {"enabled": True}
    assert (await client.put(endpoint, headers=h(KIM), json=settings)).status_code == 403
    enabled = (await client.put(endpoint, headers=h(ADMIN), json=settings)).json()
    assert enabled["enabled"] and "min_grade" not in enabled
    names = {tool["name"] for tool in (await client.get("/api/tools", headers=h(KIM))).json()}
    assert "add" in names and "multiply" in names
    call = ToolCall("test", "add", {"a": 1, "b": 2}, KIM, "test")
    assert (await svc.checker.check(call)).decision is Decision.ALLOW
    assert (await client.put(endpoint, headers=h(ADMIN), json={**settings, "enabled": False})).status_code == 200
    assert (await svc.checker.check(call)).decision is Decision.DENY
    assert await (await svc.available_tools()).get("add") is None
    assert (await client.post("/api/agents", headers=h(KIM), json=BODY)).status_code == 403
    admin_items = (await client.get("/api/admin/tools", headers=h(ADMIN))).json()
    assert next(tool for tool in admin_items if tool["name"] == "add")["enabled"] is False


async def test_dept_head_request_goes_to_admin_and_admin_applies_directly(tmp_path):
    client, _ = make(tmp_path=tmp_path)
    lee_agent = await _new_agent(client, LEE)
    r = (await client.post(f"/api/agents/{lee_agent}/share-requests", json={"scope": "company"}, headers=h(LEE))).json()
    assert r["approver_id"] == "admin" and r["status"] == "pending"

    admin_agent = await _new_agent(client, ADMIN)
    r = (await client.post(f"/api/agents/{admin_agent}/share-requests", json={"scope": "company"}, headers=h(ADMIN))).json()
    assert r["status"] == "approved"
    assert any(a["agent_id"] == admin_agent for a in (await client.get("/api/agents", headers=h(PARK))).json())


async def test_share_request_rules(tmp_path):
    client, _ = make(tmp_path=tmp_path)
    aid = await _new_agent(client)
    url = f"/api/agents/{aid}/share-requests"
    assert (await client.post(url, json={"scope": "dept"}, headers=h(LEE))).status_code == 403  # 주인만 요청
    assert (await client.post(url, json={"scope": "dept"}, headers=h(ADMIN))).status_code == 403
    assert (await client.post(url, json={"scope": "personal"}, headers=h(KIM))).status_code == 422
    await client.post(f"/api/agents/{aid}/disable", headers=h(KIM))
    assert (await client.post(url, json={"scope": "dept"}, headers=h(KIM))).status_code == 409


async def test_unshare_and_delete_cancel_pending(tmp_path):
    client, _ = make(tmp_path=tmp_path)
    aid = await _new_agent(client)
    rid = (await client.post(f"/api/agents/{aid}/share-requests", json={"scope": "dept"}, headers=h(KIM))).json()["request_id"]
    await client.post(f"/api/share-requests/{rid}/approve", headers=h(LEE))
    # 부서 공유 뒤에는 부서장이 관리한다: 전사 공유 요청·공유 해제 모두 부서장 (주인은 못 함)
    assert (await client.post(f"/api/agents/{aid}/share-requests", json={"scope": "company"}, headers=h(KIM))).status_code == 403
    rid2 = (await client.post(f"/api/agents/{aid}/share-requests", json={"scope": "company"}, headers=h(LEE))).json()["request_id"]

    assert (await client.post(f"/api/agents/{aid}/unshare", headers=h(CHOI))).status_code == 403
    assert (await client.post(f"/api/agents/{aid}/unshare", headers=h(KIM))).status_code == 403
    r = await client.post(f"/api/agents/{aid}/unshare", headers=h(LEE))
    assert r.json()["scope"] == "personal" and r.json()["pending_share_scope"] is None
    assert (await client.get("/api/agents", headers=h(CHOI))).json() == []
    pending = [x for x in (await client.get("/api/share-requests", headers=h(ADMIN))).json() if x["request_id"] == rid2]
    assert pending[0]["status"] == "rejected"

    rid3 = (await client.post(f"/api/agents/{aid}/share-requests", json={"scope": "dept"}, headers=h(KIM))).json()["request_id"]
    await client.delete(f"/api/agents/{aid}", headers=h(KIM))
    gone = [x for x in (await client.get("/api/share-requests", headers=h(LEE))).json() if x["request_id"] == rid3]
    assert gone[0]["status"] == "rejected" and gone[0]["agent_name"] == "(삭제된 에이전트)"


async def test_shared_or_pending_agent_cannot_be_edited(tmp_path):
    client, _ = make(tmp_path=tmp_path)
    aid = await _new_agent(client)
    url = f"/api/agents/{aid}"
    rid = (await client.post(f"{url}/share-requests", json={"scope": "dept"}, headers=h(KIM))).json()["request_id"]

    # 승인 대기 중: 수정 불가
    r = await client.patch(url, json={"system_prompt": "몰래 바꿈"}, headers=h(KIM))
    assert r.status_code == 409 and "승인 대기" in r.json()["detail"]
    assert (await client.get(url, headers=h(KIM))).json()["can_edit"] is False

    # 부서 공유 중: 관리 권한이 부서장에게 넘어간다 (12/09). 주인은 쓰기·복사만
    await client.post(f"/api/share-requests/{rid}/approve", headers=h(LEE))
    assert (await client.patch(url, json={"name": "새 이름"}, headers=h(KIM))).status_code == 403
    a = (await client.get(url, headers=h(KIM))).json()
    assert (a["can_edit"], a["can_delete"], a["can_disable"], a["can_unshare"], a["can_copy"]) == (False, False, False, False, True)
    head = (await client.get(url, headers=h(LEE))).json()
    assert (head["can_edit"], head["can_delete"], head["can_disable"], head["can_unshare"]) == (True, True, True, True)
    r = await client.patch(url, json={"name": "부서장이 고침"}, headers=h(LEE))
    assert r.status_code == 200 and r.json()["name"] == "부서장이 고침"
    assert (await client.patch(url, json={"name": "관리자도 고침"}, headers=h(ADMIN))).status_code == 200

    # 주인이 복사하면 복사본은 주인 개인 것이라 바로 고칠 수 있다
    copy = (await client.post(f"{url}/copy", json={}, headers=h(KIM))).json()
    r = await client.patch(f"/api/agents/{copy['agent_id']}", json={"system_prompt": "내 방식"}, headers=h(KIM))
    assert r.status_code == 200 and r.json()["can_edit"] is True

    # 부서장이 공유를 해제하면 만든 사람에게 돌아간다
    await client.post(f"{url}/unshare", headers=h(LEE))
    r = await client.patch(url, json={"system_prompt": "고친 역할"}, headers=h(KIM))
    assert r.status_code == 200 and r.json()["can_edit"] is True
    assert (await client.patch(url, json={"name": "x"}, headers=h(LEE))).status_code in (403, 404)


# ── 자연어 초안 ─────────────────────────────────────────────

async def test_draft_uses_llm_json_and_drops_unknown_tools(tmp_path):
    reply = '```json\n{"name": "덧셈봇", "description": "더해 준다", "system_prompt": "덧셈만 한다.", "tools": ["add", "send_rocket", "add"]}\n```'
    client, svc = make([{"content": reply}], tmp_path)
    r = await client.post("/api/agents/draft", json={"description": "숫자 더해 주는 에이전트"}, headers=h(KIM))
    d = r.json()
    assert r.status_code == 200
    assert (d["name"], d["tools"], d["dropped_tools"], d["source"]) == ("덧셈봇", ["add"], ["send_rocket"], "llm")
    messages, tools = svc.llm.calls[0]
    assert tools == [] and "add (합계 계산, 조회)" in messages[0].content
    assert (await client.get("/api/agents", headers=h(KIM))).json() == []  # 저장하지 않는다


async def test_draft_retries_once_then_falls_back(tmp_path):
    client, svc = make([{"content": "음... 이렇게 하면 될 것 같아요"}, {"content": '{"name": "곱셈봇", "system_prompt": "곱한다", "tools": ["multiply"]}'}], tmp_path)
    d = (await client.post("/api/agents/draft", json={"description": "곱해 주는 에이전트"}, headers=h(KIM))).json()
    assert d["name"] == "곱셈봇" and d["source"] == "llm" and len(svc.llm.calls) == 2

    client, _ = make([{"content": "몰라요"}, {"content": "{깨진"}], tmp_path)
    d = (await client.post("/api/agents/draft", json={"description": "합계 계산 해주는 에이전트 만들어 줘"}, headers=h(KIM))).json()
    assert d["source"] == "fallback" and d["name"] == "합계 계산 해주는" and d["tools"] == ["add"]


async def test_draft_llm_outage_is_502(tmp_path):
    from openai import APIConnectionError

    class Down:
        async def chat(self, messages, tools):
            raise APIConnectionError(request=httpx.Request("POST", "http://llm"))

    client, svc = make(tmp_path=tmp_path)
    svc.llm = Down()
    r = await client.post("/api/agents/draft", json={"description": "아무거나"}, headers=h(KIM))
    assert r.status_code == 502


def test_draft_instruction_keeps_tool_names_out_of_prompt():
    from services.agent_draft import SYSTEM

    assert "툴 이름(영문 name)" in SYSTEM and "쉬운 말" in SYSTEM


def test_base_prompt_hides_internals_and_comes_first(tmp_path):
    from services.chat import system_prompt
    from services.container import DEFAULT_SYSTEM_PROMPT

    assert "chunk_id" in DEFAULT_SYSTEM_PROMPT and "근거:" in DEFAULT_SYSTEM_PROMPT
    _, svc = make(tmp_path=tmp_path)
    text = system_prompt(svc, Agent("a", "kim", 10, "규정봇", "get_doc_chunk 툴을 쓰세요"))
    assert text.index("위 규칙을 따른다") < text.index("규정봇")


async def test_draft_replaces_tool_names_and_returns_missing(tmp_path):
    reply = json.dumps({
        "name": "곱셈봇", "description": "곱한다",
        "system_prompt": "숫자를 받으면 `multiply` 툴로 곱하고, add 로 더한다. chunk_id 는 쓰지 않는다.",
        "tools": ["multiply"], "missing": ["만기 대출 조회", "만기 대출 조회", " "],
    }, ensure_ascii=False)
    client, _ = make([{"content": reply}], tmp_path)
    d = (await client.post("/api/agents/draft", json={"description": "곱셈 에이전트"}, headers=h(KIM))).json()
    assert "multiply" not in d["system_prompt"] and "'곱셈 계산' 툴로" in d["system_prompt"]
    assert "'합계 계산' 로" in d["system_prompt"] and "문단 번호" in d["system_prompt"]
    assert d["missing"] == ["만기 대출 조회"]


def test_draft_instruction_forbids_lookalike_tools():
    from services.agent_draft import SYSTEM

    assert "정확히 같을 때만" in SYSTEM and '"missing"' in SYSTEM


async def test_draft_only_suggests_write_and_send_tools():
    from contracts.harness import ToolSpec
    from services.agent_draft import draft_agent

    specs = [
        ToolSpec("lookup", "조회", display_name="심사 건 조회", effect="read"),
        ToolSpec("register", "등록", display_name="심사 요청 등록", effect="write"),
        ToolSpec("mail", "발송", display_name="메일 발송", effect="send"),
        ToolSpec("legacy", "effect 를 안 정한 툴"),  # 기본값 write: 모르는 툴은 추천만
    ]
    llm = ScriptedLLM([{"content": json.dumps(
        {"name": "봇", "system_prompt": "돕는다", "tools": ["lookup", "register", "mail", "legacy"]})}])
    d = await draft_agent(llm, "심사 건 보고 등록하고 메일도 보내는 에이전트", specs)
    assert d.tools == ["lookup"] and d.suggested_tools == ["register", "mail", "legacy"]
    assert d.team_suggested is True  # 발송 툴이 있으면 결재선 팀으로 만들기를 권한다
    assert "register (심사 요청 등록, 등록·변경)" in llm.calls[0][0][0].content


async def test_tools_api_exposes_effect_and_domain(tmp_path):
    client, _ = make(tmp_path=tmp_path)
    tools = {t["name"]: t for t in (await client.get("/api/tools", headers=h(KIM))).json()}
    assert (tools["add"]["effect"], tools["add"]["domain"]) == ("read", "계산")


async def test_draft_uses_draft_llm_and_falls_back_when_model_missing(tmp_path):
    from openai import NotFoundError

    from services.container import FallbackLLM

    reply = {"content": json.dumps({"name": "큰모델봇", "system_prompt": "돕는다", "tools": []})}
    client, svc = make([{"content": "chat 모델은 초안에 안 쓴다"}], tmp_path)
    svc.draft_llm = ScriptedLLM([reply])
    d = (await client.post("/api/agents/draft", json={"description": "아무거나"}, headers=h(KIM))).json()
    assert d["name"] == "큰모델봇" and svc.llm.calls == []

    class Missing:
        model = "qwen3:14b"
        calls = 0

        async def chat(self, messages, tools):
            Missing.calls += 1
            raise NotFoundError("model not found", response=httpx.Response(404, request=httpx.Request("POST", "http://x")), body=None)

    fallback = ScriptedLLM([reply, reply])
    llm = FallbackLLM(Missing(), fallback)
    await llm.chat([], [])
    await llm.chat([], [])
    assert Missing.calls == 1 and len(fallback.calls) == 2  # 한 번 없으면 다시 시도하지 않는다


def test_draft_llm_from_env(monkeypatch):
    from services.container import FallbackLLM, draft_llm_from_env

    chat = object()
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.setenv("DRAFT_LLM_MODEL", "")
    assert draft_llm_from_env(chat) is chat  # 비우면 채팅 모델
    monkeypatch.setenv("DRAFT_LLM_MODEL", "qwen3:14b")
    llm = draft_llm_from_env(chat)
    assert isinstance(llm, FallbackLLM) and llm.primary.model == "qwen3:14b" and llm.fallback is chat
    monkeypatch.setenv("LLM_PROVIDER", "local_math")
    assert draft_llm_from_env(chat) is chat
