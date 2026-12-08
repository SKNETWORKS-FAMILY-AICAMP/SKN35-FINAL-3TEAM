"""harness.llm 테스트. 가짜 HTTP 응답으로 변환을 확인하고,
RUN_OLLAMA_TESTS=1 이면 로컬 Ollama 로 실제 호출도 해 본다.
"""

from __future__ import annotations

import json
import os

import httpx2 as httpx  # openai 3.x 는 httpx2 를 쓴다
import pytest
from openai import AsyncOpenAI

from contracts.harness import LLMClient, LLMToolCall, Message, ToolSpec
from harness.llm import OpenAICompatLLM, parse_arguments, strip_thinking


def fake_llm(reply: dict, seen: list) -> OpenAICompatLLM:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={
            "id": "x", "object": "chat.completion", "created": 0, "model": "m",
            "choices": [{"index": 0, "message": {"role": "assistant", **reply},
                         "finish_reason": "tool_calls" if reply.get("tool_calls") else "stop"}],
        })

    client = AsyncOpenAI(base_url="http://test/v1", api_key="k",
                         http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return OpenAICompatLLM(base_url="unused", model="m", client=client)


SEARCH = ToolSpec("search", "문서 검색", {"type": "object", "properties": {"q": {"type": "string"}}})


async def test_is_llm_client():
    assert isinstance(fake_llm({"content": "hi"}, []), LLMClient)


async def test_request_shape_and_tool_call_parsing():
    seen: list = []
    llm = fake_llm({"content": None, "tool_calls": [
        {"id": "call_1", "type": "function", "function": {"name": "search", "arguments": '{"q": "휴가 규정"}'}},
    ]}, seen)
    history = [
        Message("system", "너는 사내 비서"),
        Message("user", "이전 질문"),
        Message("assistant", "", (LLMToolCall("c0", "search", {"q": "a"}),)),
        Message("tool", "결과", tool_call_id="c0"),
        Message("user", "휴가 규정 찾아줘"),
    ]
    resp = await llm.chat(history, [SEARCH])

    body = seen[0]
    assert body["model"] == "m"
    assert body["tools"][0]["function"]["name"] == "search"
    assert body["messages"][2]["tool_calls"][0]["function"]["arguments"] == '{"q": "a"}'
    assert body["messages"][3] == {"role": "tool", "tool_call_id": "c0", "content": "결과"}
    assert resp.message.tool_calls == (LLMToolCall("call_1", "search", {"q": "휴가 규정"}),)
    assert resp.message.content == ""
    assert resp.finish_reason == "tool_calls"


async def test_no_tools_param_when_empty_and_thinking_stripped():
    seen: list = []
    llm = fake_llm({"content": "<think>음...</think>\n\n안녕하세요"}, seen)
    resp = await llm.chat([Message("user", "안녕")], [])
    assert "tools" not in seen[0]
    assert resp.message.content == "안녕하세요"


async def test_required_tool_request_is_scoped_to_the_given_tool():
    from contracts.harness import RequiredToolLLMClient

    seen = []
    llm = fake_llm({"content": None, "tool_calls": [
        {"id": "required", "type": "function", "function": {"name": "search", "arguments": '{"q":"test"}'}},
    ]}, seen)
    assert isinstance(llm, RequiredToolLLMClient)
    reply = await llm.chat_required_tool([Message("user", "검색해줘")], SEARCH)
    assert seen[0]["tool_choice"] == {"type": "function", "function": {"name": "search"}}
    assert [item["function"]["name"] for item in seen[0]["tools"]] == ["search"]
    assert reply.message.tool_calls[0].tool_name == "search"
    await llm.chat([Message("user", "일반 질문")], [SEARCH])
    assert "tool_choice" not in seen[1]


def cut_llm(reply: dict, seen: list, finish: str, context_tokens: int) -> OpenAICompatLLM:
    """finish_reason 과 컨텍스트 한도를 정할 수 있는 가짜 LLM."""
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={
            "id": "x", "object": "chat.completion", "created": 0, "model": "m",
            "choices": [{"index": 0, "message": {"role": "assistant", **reply}, "finish_reason": finish}],
        })

    client = AsyncOpenAI(base_url="http://test/v1", api_key="k",
                         http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return OpenAICompatLLM(base_url="unused", model="m", client=client, context_tokens=context_tokens)


async def test_answer_length_is_capped_by_reserved_tokens():
    """답(생각 포함)은 남겨 둔 몫까지만: 24k 모델이면 4096, 4k 모델이면 1/4 인 1024."""
    seen: list = []
    await cut_llm({"content": "답"}, seen, "stop", 24576).chat([Message("user", "q")], [])
    await cut_llm({"content": "답"}, seen, "stop", 4096).chat([Message("user", "q")], [])
    assert [body["max_tokens"] for body in seen] == [4096, 1024]


async def test_cut_off_answer_hides_unfinished_thinking():
    seen: list = []
    thinking_only = await cut_llm({"content": "<think>계속 생각하는 중..."}, seen, "length", 24576).chat(
        [Message("user", "q")], [])
    assert thinking_only.finish_reason == "length"
    assert thinking_only.message.content == "답이 너무 길어져 중간에 멈췄습니다. 질문을 나눠서 다시 시도해 주세요."
    partial = await cut_llm({"content": "<think>음</think>\n앞부분 답"}, seen, "length", 24576).chat(
        [Message("user", "q")], [])
    assert partial.message.content == "앞부분 답"


def test_parse_arguments_edge_cases():
    assert parse_arguments("") == {}
    assert parse_arguments('{"a": 1}') == {"a": 1}
    assert parse_arguments("{broken") == {"_raw": "{broken"}
    assert parse_arguments("[1, 2]") == {"_raw": "[1, 2]"}
    assert strip_thinking(None) == ""


@pytest.mark.skipif(os.environ.get("RUN_OLLAMA_TESTS") != "1", reason="RUN_OLLAMA_TESTS=1 일 때만")
async def test_live_ollama_tool_call():
    llm = OpenAICompatLLM.from_env(temperature=0)
    resp = await llm.chat(
        [Message("user", "사내 문서에서 '휴가 규정'을 검색해줘. 반드시 search 툴을 써.")], [SEARCH]
    )
    assert resp.message.tool_calls, resp
    assert resp.message.tool_calls[0].tool_name == "search"
    assert "q" in resp.message.tool_calls[0].arguments


# ── 계획·근거 고르기 temperature (harness/llm.planning_llm) ─────────────────

async def test_with_options_sends_temperature_and_keeps_original():
    from harness.llm import with_options

    seen: list = []
    llm = fake_llm({"content": "ok"}, seen)
    fixed = with_options(llm, temperature=0)
    await fixed.chat([Message("user", "a")], [])
    await llm.chat([Message("user", "b")], [])
    assert seen[0]["temperature"] == 0
    assert "temperature" not in seen[1]  # 원래 LLM 은 서버 기본값 그대로


def test_planning_llm_temperature_from_env(monkeypatch):
    from harness.llm import planning_llm

    llm = fake_llm({"content": "ok"}, [])
    monkeypatch.delenv("LLM_PLAN_TEMPERATURE", raising=False)
    assert planning_llm(llm)._extra == {"temperature": 0.0}  # 기본 0
    monkeypatch.setenv("LLM_PLAN_TEMPERATURE", "0.2")
    assert planning_llm(llm)._extra == {"temperature": 0.2}
    for off in ("", "off", "숫자아님"):  # 비우거나 끄거나 잘못 적으면 서버 기본값 (예전 동작)
        monkeypatch.setenv("LLM_PLAN_TEMPERATURE", off)
        assert planning_llm(llm) is llm


def test_planning_llm_keeps_clients_that_cannot_change_options():
    from harness.llm import planning_llm
    from harness.local_math import LocalMathClient

    plain = LocalMathClient()
    assert planning_llm(plain) is plain


def test_fallback_llm_passes_options_to_both_models():
    from harness.llm import planning_llm
    from services.container import FallbackLLM

    primary, fallback = fake_llm({"content": "a"}, []), fake_llm({"content": "b"}, [])
    llm = FallbackLLM(primary, fallback)
    llm._missing = True
    fixed = planning_llm(llm)
    assert isinstance(fixed, FallbackLLM) and fixed._missing  # 없는 모델을 다시 부르지 않는다
    assert fixed.primary._extra == fixed.fallback._extra == {"temperature": 0.0}
    assert primary._extra == {} and fallback._extra == {}
