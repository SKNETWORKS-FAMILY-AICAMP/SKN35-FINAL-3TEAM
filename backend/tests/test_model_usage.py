"""모델 사용량: 누가 부르든 한 실행에 모이는지, 실패·승인 대기가 맞게 남는지."""

from __future__ import annotations

import asyncio
import uuid

import httpx
import openai
import pytest
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import START, StateGraph
from langgraph.types import interrupt
from sqlalchemy import select, text

from agents.deep.builder import AgentSpec, SubAgentSpec, build_agent
from app.services.model_usage import DbUsageStore, measure
from app.services.runs import Runner
from core.middleware.call_limit import STOP_REASON
from core.models import build_chat_model, load_catalog
from core.run_context import RunContext
from db.models import ModelUsage
from permission.contracts import Principal
from tests.conftest import needs_db
from tests.fakes import call_tool

CATALOG = load_catalog()
MAIN = CATALOG.get(None)
OTHER = next(spec for spec in CATALOG.models.values() if spec.id != MAIN.id)
REQUEST = httpx.Request("POST", "http://x/v1")


def ctx(agent_id: str | None = "7") -> RunContext:
    return RunContext(principal=Principal(user_id="t-usage", attributes={}), session_id="s", agent_id=agent_id)


def model(spec=MAIN):
    env = {name: f"http://{spec.id}/v1" for name in (spec.model_env, spec.api_key_env, spec.base_url_env) if name}
    return build_chat_model(spec, env)


def answer(content="", tokens=(10, 2), cached=None, **kwargs):
    usage = {"input_tokens": tokens[0], "output_tokens": tokens[1], "total_tokens": sum(tokens)}
    if cached is not None:
        usage["input_token_details"] = {"cache_read": cached}
    return AIMessage(content=content, usage_metadata=usage, **kwargs)


@pytest.fixture
def replies(monkeypatch):
    """진짜 build_chat_model 이 만든 모델이 정해 둔 답(또는 오류)을 차례로 낸다."""
    queue: list = []

    async def fake(self, messages, *args, **kwargs):
        await asyncio.sleep(0)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return ChatResult(generations=[ChatGeneration(message=item)])

    monkeypatch.setattr(ChatOpenAI, "_agenerate", fake)
    return queue


class Kept(list):
    async def save(self, record):
        self.append(record)


def agent(spec=None, **kwargs):
    return build_agent(spec or AgentSpec(name="m", system_prompt="", tools=()), tools={},
                       resolve_model=lambda model_id: model(CATALOG.get(model_id)),
                       middleware=lambda *a, **k: [], checkpointer=InMemorySaver(), **kwargs)


async def start(graph, store, thread="t", context=None):
    return await Runner(None, store).start(graph, thread_id=thread, ctx=context or ctx(),
                                           inputs={"messages": [("user", "질문")]})


async def test_run_collects_main_and_subagent_calls(replies):
    """서브에이전트가 다른 모델을 써도 같은 실행에 모델별로 모인다."""
    main_call = call_tool("task", {"description": "조사", "subagent_type": "helper"}, "c1")
    main_call.usage_metadata = answer().usage_metadata
    replies += [main_call, answer("조사 결과", (100, 20), cached=40), answer("끝", (30, 5))]
    spec = AgentSpec(name="m", system_prompt="", tools=(), subagents=(
        SubAgentSpec(name="helper", description="조사", system_prompt="", tools=(), model_id=OTHER.id),))
    store = Kept()
    assert (await start(agent(spec), store)).reply == "끝"
    (record,) = store
    assert (record.kind, record.login_id, record.thread_id, record.agent_id) == ("chat", "t-usage", "t", "7")
    assert (record.result.status, record.result.failure) == ("completed", None)
    calls = {model_id: c for (model_id, _), c in record.meter.models.items()}
    assert (calls[MAIN.id].calls, calls[MAIN.id].input_tokens, calls[MAIN.id].output_tokens) == (2, 40, 7)
    assert calls[MAIN.id].cached_input_tokens is None
    assert (calls[OTHER.id].calls, calls[OTHER.id].input_tokens, calls[OTHER.id].cached_input_tokens) == (1, 100, 40)


async def test_concurrent_runs_do_not_mix(replies):
    """모델 객체 하나를 같이 써도 실행마다 따로 센다."""
    shared = model()
    replies += [answer(tokens=(1, 1)) for _ in range(5)]
    stores = [Kept(), Kept()]

    async def run(store, times):
        async with measure(store, "draft", "u"):
            for _ in range(times):
                await shared.ainvoke("q")

    await asyncio.gather(run(stores[0], 2), run(stores[1], 3))
    assert [next(iter(s[0].meter.models.values())).calls for s in stores] == [2, 3]


@pytest.mark.parametrize(("error", "kind"), [
    (openai.APITimeoutError(REQUEST), "timeout"),
    (openai.APIConnectionError(request=REQUEST), "model_unreachable"),
    (openai.RateLimitError("m", response=httpx.Response(429, request=REQUEST), body=None), "model_busy"),
    (openai.InternalServerError("m", response=httpx.Response(500, request=REQUEST), body=None), "model_error"),
    (ValueError("고객 이름이 섞인 글"), "other"),
])
async def test_failure_keeps_reason_without_text(replies, error, kind):
    replies.append(error)
    store = Kept()
    with pytest.raises(type(error)):
        await start(agent(), store)
    (record,) = store
    assert (record.result.status, record.result.failure.kind) == ("failed", kind)
    assert record.result.failure.type == type(error).__name__
    (calls,) = record.meter.models.values()
    assert (calls.calls, calls.failed_calls, calls.input_tokens) == (1, 1, None)


async def test_swallowed_model_error_is_a_failure(replies):
    """아이콘 고르기처럼 모델 오류를 삼키는 곳도 실패로 남는다."""
    replies.append(openai.APIConnectionError(request=REQUEST))
    store = Kept()
    async with measure(store, "icon", "u"):
        with pytest.raises(openai.APIConnectionError):
            await model().ainvoke("q")
    assert (store[0].result.status, store[0].result.failure.kind) == ("failed", "model_unreachable")


async def test_cancelled_and_kinds(replies):
    store = Kept()
    with pytest.raises(asyncio.CancelledError):
        async with measure(store, "chat", "u"):
            raise asyncio.CancelledError
    assert store[0].result.status == "cancelled"
    replies += [answer("답"), answer("답")]
    await start(agent(), store, thread="test-7-abc")
    await start(agent(), store, context=ctx(None))
    assert [r.kind for r in store[1:]] == ["test", "workflow"]


async def test_waiting_and_resume_are_two_records(replies):
    """승인으로 멈춘 데까지와 이어 간 뒤가 따로 남는다 (사람을 기다린 시간은 빠진다)."""
    class Approvals:
        async def open(self, ticket):
            self.interrupt_id = ticket.interrupt_id
            return 1

    async def step(state):
        await model().ainvoke("q")
        interrupt({"type": "workflow_approval", "title": "확인"})
        return {}

    builder = StateGraph(dict)
    builder.add_node("step", step)
    builder.add_edge(START, "step")
    graph, approvals, store = builder.compile(checkpointer=InMemorySaver()), Approvals(), Kept()
    replies += [answer(), answer()]
    runner = Runner(approvals, store)
    assert (await runner.start(graph, thread_id="w", ctx=ctx(None), inputs={"a": 1})).status == "waiting"
    await runner.resume(graph, thread_id="w", ctx=ctx(None), decisions={approvals.interrupt_id: {"outcome": "approved"}})
    assert [(r.kind, r.result.status, len(r.meter.models)) for r in store] == [
        ("workflow", "waiting", 1), ("workflow", "completed", 1)]


async def test_call_limit_answer_is_a_failure(replies):
    replies.append(answer("한도에 걸렸어요", response_metadata={"stop_reason": STOP_REASON}))
    store = Kept()
    await start(agent(), store)
    assert (store[0].result.status, store[0].result.failure.kind) == ("failed", "call_limit")


async def test_store_error_does_not_break_run(replies):
    class Broken:
        async def save(self, record):
            raise RuntimeError("DB 없음")

    replies.append(answer("답"))
    assert (await start(agent(), Broken())).reply == "답"


@needs_db
async def test_saved_rows(db_sessions, replies):
    async with db_sessions() as s:
        dept = await s.scalar(text("INSERT INTO dept (name) VALUES ('시험부') RETURNING id"))
        user = await s.scalar(text(
            "INSERT INTO users (login_id, name, dept_id) VALUES ('t-usage', 'u', :d) RETURNING id"), {"d": dept})
        await s.commit()
    store, thread = DbUsageStore(db_sessions), str(uuid.uuid4())
    replies += [answer(tokens=(10, 2)), answer(tokens=(20, 4))]
    async with measure(store, "chat", "t-usage", thread_id=thread, agent_id="7"):
        await model(MAIN).ainvoke("q")
        await model(OTHER).ainvoke("q")
    async with measure(store, "workflow", "t-usage", thread_id=thread):
        pass
    async with db_sessions() as s:
        rows = (await s.scalars(select(ModelUsage).where(ModelUsage.thread_id == thread).order_by(ModelUsage.id))).all()
    first, second, empty = rows
    assert first.run_id == second.run_id != empty.run_id
    assert [(r.user_id, r.dept_id, r.agent_id, r.status) for r in rows] == [
        (user, dept, 7, "completed"), (user, dept, 7, "completed"), (user, dept, None, "completed")]
    assert {r.model_id: (r.input_tokens, r.output_tokens) for r in (first, second)} == {MAIN.id: (10, 2), OTHER.id: (20, 4)}
    assert (empty.kind, empty.model_id, empty.calls) == ("workflow", None, 0)
