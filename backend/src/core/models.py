"""채팅 모델 만들기.

모델 목록은 config/models.yaml, 비밀값·주소는 환경변수(.env)에서 읽는다.
목록 파일 위치는 MODELS_CONFIG 환경변수로 바꿀 수 있다.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml
from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI

DEFAULT_CATALOG_PATH = Path(__file__).resolve().parents[2] / "config" / "models.yaml"


@dataclass(frozen=True)
class ModelSpec:
    id: str
    label: str
    model_env: str
    api_key_env: str
    base_url_env: str | None = None
    timeout_env: str | None = None
    context_tokens_env: str | None = None
    external: bool = False
    max_doc_grade: int | None = None
    small: bool = False


@dataclass(frozen=True)
class ModelCatalog:
    default: str
    models: Mapping[str, ModelSpec]

    def get(self, model_id: str | None) -> ModelSpec:
        key = model_id or self.default
        if key not in self.models:
            raise KeyError(f"모델 목록에 없는 모델입니다: {key}")
        return self.models[key]


def load_catalog(path: str | Path | None = None) -> ModelCatalog:
    path = Path(path or os.environ.get("MODELS_CONFIG") or DEFAULT_CATALOG_PATH)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    models = {key: ModelSpec(id=key, **value) for key, value in raw["models"].items()}
    if raw["default"] not in models:
        raise ValueError(f"default 모델이 목록에 없습니다: {raw['default']}")
    return ModelCatalog(default=raw["default"], models=models)


def _required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name)
    if not value:
        raise RuntimeError(f"환경변수 {name} 가 비어 있습니다")
    return value


def _optional(env: Mapping[str, str], name: str | None) -> str | None:
    return env.get(name) or None if name else None


def model_ready(spec: ModelSpec, env: Mapping[str, str] | None = None) -> bool:
    """모델 이름·키 환경변수가 채워져 있는지 (비어 있으면 그 모델로 실행하면 실패한다)."""
    env = os.environ if env is None else env
    return bool(env.get(spec.model_env)) and bool(env.get(spec.api_key_env))


def build_chat_model(spec: ModelSpec, env: Mapping[str, str] | None = None) -> BaseChatModel:
    """ModelSpec 과 환경변수로 OpenAI 호환 채팅 모델을 만든다 (Raon·OpenAI 공통)."""
    env = os.environ if env is None else env
    kwargs: dict = {
        "model": _required(env, spec.model_env),
        "api_key": _required(env, spec.api_key_env),
    }
    if base_url := _optional(env, spec.base_url_env):
        kwargs["base_url"] = base_url
    if timeout := _optional(env, spec.timeout_env):
        kwargs["timeout"] = float(timeout)
    if context_tokens := _optional(env, spec.context_tokens_env):
        # 요약 미들웨어가 컨텍스트 한도를 여기서 읽는다.
        kwargs["profile"] = {"max_input_tokens": int(context_tokens)}
    return ChatOpenAI(**kwargs)
