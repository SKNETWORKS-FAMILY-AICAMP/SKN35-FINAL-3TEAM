from __future__ import annotations

import pytest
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
