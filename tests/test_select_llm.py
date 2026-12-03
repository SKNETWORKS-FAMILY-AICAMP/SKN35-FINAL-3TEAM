"""근거 고르기 전용 모델 (SELECT_LLM_*): 근거 고르기만 그 모델로, 실패하면 로컬로. OpenAI 서버 호환."""
import json

import httpx2 as httpx  # openai 3.x 는 httpx2 를 쓴다
from openai import AsyncOpenAI

from contracts.harness import Message
from harness import create_harness
from harness.grounding import DEFAULT_RULES
from harness.llm import OPENAI_DEFAULT_CONTEXT, OpenAICompatLLM
from services.container import LocalOnErrorLLM, select_llm_from_env
from tests.fakes import FakeRegistry, FixedApprover, MemoryAudit, ScriptedChecker, ScriptedLLM
from tests.test_regulation_evidence import ROW, TEXT, USER, DocTool, selection


def regulation_harness(chat, select):
    tools = FakeRegistry([DocTool("search_doc", [ROW]), DocTool("get_doc_chunk", [ROW])])
    return create_harness(llm=chat, tools=tools, checker=ScriptedChecker({}), approver=FixedApprover(False),
                          audit=MemoryAudit(), max_turns=6, lookup_rules=DEFAULT_RULES, regulation_mode=True,
                          select_llm=select)


async def test_selection_uses_select_llm_and_leaves_chat_llm_alone():
    chat, select = ScriptedLLM([]), ScriptedLLM([selection()])
    result = await regulation_harness(chat, select).run("개인신용정보 삭제 규정", USER, "test")
    assert TEXT in result.final_message.content
    assert len(select.calls) == 1 and not chat.calls


async def test_without_select_llm_the_chat_llm_selects_as_before():
    chat = ScriptedLLM([selection()])
    result = await regulation_harness(chat, None).run("개인신용정보 삭제 규정", USER, "test")
    assert TEXT in result.final_message.content and len(chat.calls) == 1


async def test_external_failure_falls_back_to_local_model():
    remote, local = ScriptedLLM([{"raises": "망 끊김"}]), ScriptedLLM([selection()])
    result = await regulation_harness(ScriptedLLM([]), LocalOnErrorLLM(remote, local)).run("개인신용정보 삭제 규정", USER, "test")
    assert TEXT in result.final_message.content
    assert len(remote.calls) == 1 and len(local.calls) == 1


def test_select_llm_is_off_unless_configured(monkeypatch):
    monkeypatch.delenv("SELECT_LLM_MODEL", raising=False)
    assert select_llm_from_env(ScriptedLLM([])) is None
    monkeypatch.setenv("SELECT_LLM_MODEL", "gpt-5")
    monkeypatch.setenv("SELECT_LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("SELECT_LLM_API_KEY", "test-key")
    llm = select_llm_from_env(ScriptedLLM([]))
    assert isinstance(llm, LocalOnErrorLLM) and llm.model == "gpt-5"


def openai_server(seen: list) -> AsyncOpenAI:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={
            "id": "x", "object": "chat.completion", "created": 0, "model": "gpt-5",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]})

    return AsyncOpenAI(base_url="http://test/v1", api_key="k",
                       http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


async def test_openai_server_gets_max_completion_tokens_and_a_large_context():
    seen: list = []
    llm = OpenAICompatLLM(base_url="https://api.openai.com/v1", model="gpt-5", client=openai_server(seen),
                          reserve_tokens=8000)
    await llm.chat([Message("user", "질문")], [])
    assert seen[0]["max_completion_tokens"] == 8000 and "max_tokens" not in seen[0]
    assert await llm.context_limit() == OPENAI_DEFAULT_CONTEXT


async def test_ollama_still_gets_max_tokens():
    seen: list = []
    llm = OpenAICompatLLM(base_url="http://localhost:11434/v1", model="qwen3:8b-24k", client=openai_server(seen),
                          context_tokens=24576)
    await llm.chat([Message("user", "질문")], [])
    assert "max_tokens" in seen[0] and "max_completion_tokens" not in seen[0]
