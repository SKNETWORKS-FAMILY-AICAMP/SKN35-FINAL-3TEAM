from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_openai import ChatOpenAI

from core.models import build_chat_model, load_catalog


def test_catalog_file_loads():
    catalog = load_catalog()
    assert catalog.get(None).id == catalog.default
    assert any(spec.external for spec in catalog.models.values())


def test_build_from_env():
    spec = load_catalog().get("raon")
    env = {spec.model_env: "m", spec.api_key_env: "k", spec.base_url_env: "http://x/v1", spec.context_tokens_env: "1000"}
    model = build_chat_model(spec, env)
    assert isinstance(model, ChatOpenAI)
    assert model.model_name == "m"
    assert model.profile["max_input_tokens"] == 1000


def test_missing_env_fails():
    spec = load_catalog().get("raon")
    with pytest.raises(RuntimeError):
        build_chat_model(spec, {})


def test_unknown_model_fails():
    with pytest.raises(KeyError):
        load_catalog().get("nope")


async def test_only_external_model_hides_pii(monkeypatch):
    """외부 모델은 만들 때부터 개인정보를 가린다. OpenAI 로 나가는 요청에 진짜 값이 없고 답은 되돌린다."""
    sent = []

    async def fake_generate(self, messages, *args, **kwargs):
        sent.append(str(self._get_request_payload(messages)))
        return ChatResult(generations=[ChatGeneration(message=AIMessage("[이메일_1] 에게 보낼게요"))])

    monkeypatch.setattr(ChatOpenAI, "_agenerate", fake_generate)
    for spec in load_catalog().models.values():
        env = {name: "http://x/v1" for name in (spec.model_env, spec.api_key_env, spec.base_url_env) if name}
        reply = await build_chat_model(spec, env).ainvoke("kim@example.com으로 보내줘")
        assert ("kim@example.com" in sent[-1]) is not spec.external
        assert reply.text == ("kim@example.com 에게 보낼게요" if spec.external else "[이메일_1] 에게 보낼게요")
