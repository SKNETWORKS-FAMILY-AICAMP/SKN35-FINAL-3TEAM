import json
from secrets import token_urlsafe

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select, update

from app.main import app
from app.services.agent_drafts import DraftAnswerError, DraftError, draft_edit, draft_from_published, draft_model, spec_ready
from app.services.agent_execution import AgentExecution
from app.services.auth import hash_password
from app.services.live_runs import LiveRuns
from app.services.runs import DbApprovalStore, Runner
from db.engine import get_session
from db.models import Agent, AgentTemplate, AgentVersion, Doc, DocVersion, User
from db.seed_org import seed_org
from tests.conftest import needs_db
from core.models import ModelCatalog, ModelSpec
from tests.fakes import ScriptedChatModel, make_tools, scripted, test_catalog

SPEC = {"name": "x", "system_prompt": "", "model_id": None, "tools": [], "subagents": [], "middleware": []}


async def test_draft_edit_keeps_only_known_ids():
    tools = make_tools([])
    answer = ('설정입니다:\n{"system_prompt": "문서를 찾아 답하세요.", "model_id": "없는모델", '
              '"tools": ["search_doc", "지어낸_도구", "search_doc"], "subagents": ["없는"], "summary": "문서 검색을 넣었어요."}')
    spec, summary = await draft_edit(scripted(AIMessage(content=answer)), {**SPEC, "model_id": "fake"},
                                     "내규 찾아 주는 에이전트", tools, test_catalog())
    assert (spec["system_prompt"], spec["tools"], spec["subagents"], spec["model_id"]) == \
           ("문서를 찾아 답하세요.", ["search_doc"], [], "fake")
    assert summary == "문서 검색을 넣었어요." and spec["middleware"] == []


async def test_draft_edit_keeps_published_agents_the_person_picked():
    ref = {"agent_id": 3, "version_no": 2, "name": "표 도우미"}
    answer = json.dumps({"subagents": ["calculator", {"agent_id": 9, "version_no": 1}, "없는것"], "summary": "s"})
    edited, _ = await draft_edit(scripted(AIMessage(content=answer)), {**SPEC, "subagents": [ref]}, "계산도",
                                 dict.fromkeys(("calculate", "today"), make_tools([])["search_doc"]), test_catalog())
    assert edited["subagents"] == ["calculator", ref]


async def test_draft_edit_always_adds_the_send_tools_it_says_it_needs():
    """보내는 일을 맡는다고(sends) 하고 tools 에는 빠뜨려도 발송 도구가 들어간다. 발송 도구가 아닌 것은 sends 로 넣지 못한다."""
    async def tools_after(answer, before=()):
        edited, _ = await draft_edit(scripted(AIMessage(content=json.dumps({"summary": "s", **answer}))),
                                     {**SPEC, "tools": list(before)}, "x", make_tools([]), test_catalog())
        return edited["tools"]

    assert await tools_after({"sends": ["send_mail"], "tools": ["search_doc"]}) == ["search_doc", "send_mail"]
    assert await tools_after({"sends": ["send_mail"]}, before=["search_doc"]) == ["search_doc", "send_mail"]
    assert await tools_after({"sends": ["search_doc", "없는것", 3], "tools": []}) == []
    assert await tools_after({"sends": [], "tools": ["search_doc"]}, before=["send_mail"]) == ["search_doc"]
    assert await tools_after({"sends": []}, before=["send_mail"]) == ["send_mail"]


async def test_draft_edit_rejects_non_json_answer():
    model = scripted(AIMessage(content="잘 모르겠어요"), AIMessage(content="여전히 모르겠어요"))
    with pytest.raises(DraftAnswerError):
        await draft_edit(model, SPEC, "아무거나", make_tools([]), test_catalog())
    assert issubclass(DraftAnswerError, DraftError)


async def test_draft_edit_keeps_what_the_answer_leaves_out():
    """프롬프트만 고친 답이면 도구·서브에이전트·미들웨어·지식은 그대로 둔다."""
    spec = {**SPEC, "system_prompt": "원래", "tools": ["search_doc"], "middleware": [{"key": "todo_list", "params": {}}],
            "knowledge": [3]}
    edited, _ = await draft_edit(scripted(AIMessage(content='{"system_prompt": "표로 답하세요.", "summary": "ok"}')),
                                 spec, "표로", make_tools([]), test_catalog())
    assert edited == {**spec, "system_prompt": "표로 답하세요."}


async def test_draft_edit_reads_json_after_think_block_and_retries_bad_answers():
    answer = '<think>{생각}</think>\n```json\n{"tools": ["search_doc"], "summary": "s"}\n```'
    edited, _ = await draft_edit(scripted(AIMessage(content=answer)), SPEC, "x", make_tools([]), test_catalog())
    assert edited["tools"] == ["search_doc"]
    model = scripted(AIMessage(content="잠시만요"), AIMessage(content='{"tools": ["send_mail"], "summary": "s"}'))
    edited, _ = await draft_edit(model, SPEC, "x", make_tools([]), test_catalog())
    assert edited["tools"] == ["send_mail"]  # 처음 답은 JSON 이 아니어서 다시 시켰다


async def test_draft_edit_edits_middleware_and_knowledge_within_choices():
    documents = [{"id": 1, "title": "내규", "category": "내규", "security_grade": 2},
                 {"id": 2, "title": "비밀", "category": "내규", "security_grade": 3}]
    answer = json.dumps({"middleware": [{"key": "tool_call_limit", "params": {"run_limit": 3, "몰래": 1}},
                                        {"key": "없는것"}, "todo_list"],
                         "knowledge": [1, 2, 99, "x"], "summary": "s"})
    edited, _ = await draft_edit(scripted(AIMessage(content=answer)), {**SPEC, "knowledge": [7]}, "x",
                                 make_tools([]), test_catalog(), documents)
    assert edited["middleware"] == [{"key": "tool_call_limit", "params": {"run_limit": 3}},
                                    {"key": "todo_list", "params": {}}]
    assert edited["knowledge"] == [1, 2]  # 후보에 없는 99·이미 고정했던 7 도 답에서 빠졌으니 뺀다
    cleared, _ = await draft_edit(scripted(AIMessage(content='{"knowledge": [], "summary": "s"}')),
                                  {**SPEC, "knowledge": [1]}, "x", make_tools([]), test_catalog(), documents)
    assert "knowledge" not in cleared


def test_draft_model_prefers_request_then_config_and_needs_settings(monkeypatch):
    ready = ModelSpec(id="main", label="사내", model_env="T_DRAFT_MODEL", api_key_env="T_DRAFT_KEY")
    models = ModelCatalog(default="main", models={"main": ready})
    monkeypatch.setenv(ready.model_env, "m")
    monkeypatch.setenv(ready.api_key_env, "k")
    assert draft_model(models, None, None) == models.default
    assert draft_model(models, ready.id, "다른것") == ready.id
    with pytest.raises(ValueError):
        draft_model(models, "없는모델", None)
    monkeypatch.delenv(ready.api_key_env)
    with pytest.raises(ValueError, match="쓸 수 없어요"):
        draft_model(models, ready.id, None)


def test_published_spec_becomes_draft_with_subagent_ids():
    published = {**SPEC, "subagents": [{"name": "doc-researcher", "description": "d", "system_prompt": "p"},
                                       {"name": "사라진", "description": "d", "system_prompt": "p"}]}
    assert draft_from_published(published)["subagents"] == ["doc-researcher"]


def test_spec_ready_needs_every_tool_and_model():
    tools, models = make_tools([]), test_catalog()
    assert spec_ready({**SPEC, "tools": ["search_doc"]}, tools, models)
    assert not spec_ready({**SPEC, "tools": ["없는_도구"]}, tools, models)
    assert not spec_ready({**SPEC, "model_id": "없는모델"}, tools, models)


def test_spec_ready_reasons_identifies_missing_tool_and_model():
    from app.services.agent_drafts import spec_ready_reasons
    tools, models = make_tools([]), test_catalog()
    assert "등록되지 않은 모델: 없는모델" in spec_ready_reasons({**SPEC, "model_id": "없는모델"}, tools, models)
    assert "등록되지 않은 도구: 없는_도구" in spec_ready_reasons({**SPEC, "tools": ["없는_도구"]}, tools, models)


@needs_db
async def test_draft_edit_can_pick_a_document_late_in_the_list(db_sessions):
    """문서가 많아도 이름이 뒤에 오는 문서까지 후보로 보낸다 (문서 목록 화면과 같은 한도)."""
    password = token_urlsafe(24)
    async with db_sessions() as session:
        await seed_org(session)
        await session.execute(update(User).where(User.login_id == "G1002").values(
            password_hash=hash_password(password), failed_login_count=0, locked_until=None))
        owner = await session.scalar(select(User).where(User.login_id == "G1002"))
        docs = [Doc(title=title, category="내규", scope="company", owner_dept_id=owner.dept_id, owner_user_id=owner.id,
                    security_grade=1) for title in (*(f"가 시험 {n:03d}" for n in range(60)), "힣 시험 규정")]
        session.add_all(docs)
        await session.flush()
        session.add_all(DocVersion(doc_id=doc.id, version=1, is_current=True, status="ready", file_name="a.txt",
                                   mime_type="text/plain", storage_path="test/none", sha256=f"{doc.id:064d}") for doc in docs)
        last = docs[-1].id
        await session.commit()

    async def test_session():
        async with db_sessions() as session:
            yield session

    answer = json.dumps({"system_prompt": "규정을 찾아 답하세요.", "knowledge": [last], "summary": "연결했어요."})
    execution = AgentExecution(make_tools([]), lambda _: scripted(AIMessage(content=answer)), lambda *a, **k: [],
                               InMemorySaver(), Runner(DbApprovalStore(db_sessions)))
    app.dependency_overrides[get_session] = test_session
    app.state.agent_execution = execution
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
            assert (await client.post("/api/auth/login", json={"login_id": "G1002", "password": password})).status_code == 200
            edited = await client.post("/api/agents/draft-edit", json={"spec": SPEC, "instruction": "힣 시험 규정을 보고 답하는 에이전트"})
            assert edited.status_code == 200 and edited.json()["spec"]["knowledge"] == [last]
    finally:
        app.dependency_overrides.pop(get_session)
        app.state.agent_execution = None


@needs_db
async def test_drafts_do_not_hold_a_db_connection_while_the_model_answers(db_sessions):
    """에이전트·워크플로 초안과 템플릿 아이콘: 모델을 기다리는 동안 연결을 쥐면 초안 15개로 다른 요청이 모두 멈춘다."""
    password = token_urlsafe(24)
    async with db_sessions() as session:
        await seed_org(session)
        await session.execute(update(User).where(User.login_id == "admin").values(
            password_hash=hash_password(password), failed_login_count=0, locked_until=None, is_active=True))
        await session.commit()
    current, held = [], []

    async def test_session():
        async with db_sessions() as session:
            current[:] = [session]
            yield session

    def answers():
        flow = {"inputs": [], "nodes": [{"id": "s", "type": "start", "data": {}}, {"id": "e", "type": "end", "data": {}}],
                "edges": [{"source": "s", "target": "e"}]}
        while True:
            held.append(current[0].in_transaction())
            yield AIMessage(content=json.dumps({"system_prompt": "규정을 찾아 답하세요.", "graph": flow, "summary": "요약"}))

    execution = AgentExecution(make_tools([]), lambda _: ScriptedChatModel(messages=answers()), lambda *a, **k: [],
                               InMemorySaver(), Runner(DbApprovalStore(db_sessions)))
    app.dependency_overrides[get_session] = test_session
    app.state.agent_execution, app.state.live_runs = execution, LiveRuns(execution)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
            assert (await client.post("/api/auth/login", json={"login_id": "admin", "password": password})).status_code == 200
            for path, body in (("/api/agents/draft-edit", {"spec": SPEC, "instruction": "규정 도우미"}),
                               ("/api/workflows/draft-from-text", {"prompt": "아무것도 안 하는 워크플로"}),
                               ("/api/admin/templates", {"name": "연결 시험", "description": "설명", "spec": SPEC, "enabled": False})):
                held.clear()
                response = await client.post(path, json=body)
                assert response.status_code < 300 and held and not any(held), (path, response.text, held)
    finally:
        app.dependency_overrides.pop(get_session)
        app.state.agent_execution = app.state.live_runs = None


@needs_db
async def test_create_from_template_copy_and_description(db_sessions):
    password = token_urlsafe(24)
    async with db_sessions() as session:
        await session.run_sync(lambda s: AgentTemplate.__table__.create(s.connection(), checkfirst=True))  # 되돌리는 트랜잭션 안
        await seed_org(session)
        await session.execute(update(User).where(User.login_id.in_(("admin", "G1002", "G1003"))).values(
            password_hash=hash_password(password), failed_login_count=0, locked_until=None))
        owner = await session.scalar(select(User).where(User.login_id == "G1003"))
        shared = Agent(owner_user_id=owner.id, name="부서 공유", scope="company", draft_spec={})
        hidden = Agent(owner_user_id=owner.id, name="개인", draft_spec={})
        session.add_all([shared, hidden])
        await session.flush()
        session.add_all([AgentVersion(agent_id=shared.id, version_no=1, spec={
            **SPEC, "name": "부서 공유", "system_prompt": "공유된 지시문", "tools": ["search_doc"],
            "subagents": [{"name": "doc-researcher", "description": "d", "system_prompt": "p"}]}),
            AgentVersion(agent_id=hidden.id, version_no=1, spec=SPEC)])
        await session.commit()

    async def test_session():
        async with db_sessions() as session:
            yield session

    tools = make_tools([])
    answer = '{"system_prompt": "메일을 정리하세요.", "tools": ["send_mail"], "summary": "메일 발송을 넣었어요."}'
    execution = AgentExecution(tools, lambda _: scripted(AIMessage(content=answer)), lambda *a, **k: [], InMemorySaver(),
                               Runner(DbApprovalStore(db_sessions)))
    app.dependency_overrides[get_session] = test_session
    app.state.agent_execution, app.state.live_runs = execution, LiveRuns(execution)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as admin, \
                AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
            assert (await admin.post("/api/auth/login", json={"login_id": "admin", "password": password})).status_code == 200
            assert (await client.post("/api/auth/login", json={"login_id": "G1002", "password": password})).status_code == 200

            body = {"name": "문서 도우미", "description": "내규 찾기", "example": "연체 규정 찾아줘",
                    "spec": {**SPEC, "system_prompt": "내규를 찾아 답하세요.", "tools": ["search_doc"]}, "enabled": True}
            assert (await client.post("/api/admin/templates", json=body)).status_code == 403
            ready = (await admin.post("/api/admin/templates", json=body)).json()
            broken = (await admin.post("/api/admin/templates", json={**body, "name": "준비 중",
                                                                     "spec": {**SPEC, "tools": ["없는_도구"]}})).json()
            off = (await admin.post("/api/admin/templates", json={**body, "name": "꺼짐", "enabled": False})).json()
            assert (ready["ready"], broken["ready"], ready["spec"]["name"]) == (True, False, "문서 도우미")
            listed = {t["id"]: t for t in (await client.get("/api/templates")).json()}
            assert ready["id"] in listed and broken["id"] in listed and off["id"] not in listed

            made = await client.post("/api/agents", json={"name": "내 문서 도우미", "from_template_id": ready["id"]})
            assert made.status_code == 201
            detail = (await client.get(f"/api/agents/{made.json()['id']}")).json()
            assert detail["draft_spec"]["system_prompt"] == "내규를 찾아 답하세요." and detail["draft_spec"]["name"] == "내 문서 도우미"
            assert (await client.post("/api/agents", json={"name": "a", "from_template_id": broken["id"]})).status_code == 409
            assert (await client.post("/api/agents", json={"name": "a", "from_template_id": off["id"]})).status_code == 404

            copied = await client.post("/api/agents", json={"name": "복사본", "from_agent_id": shared.id})
            draft = (await client.get(f"/api/agents/{copied.json()['id']}")).json()["draft_spec"]
            assert (draft["system_prompt"], draft["subagents"], draft["name"]) == ("공유된 지시문", ["doc-researcher"], "복사본")
            assert (await client.post("/api/agents", json={"name": "a", "from_agent_id": hidden.id})).status_code == 404

            edited = await client.post("/api/agents/draft-edit", json={"spec": SPEC, "instruction": "메일 정리해서 보내는 에이전트"})
            assert edited.json() == {"spec": {**SPEC, "system_prompt": "메일을 정리하세요.", "tools": ["send_mail"]},
                                     "summary": "메일 발송을 넣었어요."}

            assert (await admin.delete(f"/api/admin/templates/{off['id']}")).status_code == 204
            assert off["id"] not in {t["id"] for t in (await admin.get("/api/admin/templates")).json()}
    finally:
        app.dependency_overrides.pop(get_session)
        app.state.agent_execution = app.state.live_runs = None
