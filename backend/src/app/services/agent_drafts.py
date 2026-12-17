"""에이전트 초안 만들기: 추천 템플릿·다른 에이전트 복사·말로 설명.

초안(agent.draft_spec)은 화면 모양 그대로다: 서브에이전트는 기본 서브에이전트 id 목록.
게시할 때 routers/agents.py 의 publish 가 id 를 서브에이전트 설정으로 풀어 버전에 굳힌다.
"""

import json
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

import yaml
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.tools import BaseTool

from agents.deep.subagents import CONFIG_DIR, load_subagents
from core.middleware.egress import EgressPolicy
from core.middleware.stack import load_middleware_config
from core.models import ModelCatalog, model_ready
from permission.contracts import Decision, Principal

DEFAULT_DRAFT_CONFIG = CONFIG_DIR / "agent_draft.yaml"
EMPTY_SPEC = {"system_prompt": "", "model_id": None, "tools": [], "subagents": [], "middleware": []}


class DraftError(RuntimeError):
    """모델이 초안을 만들지 못했다 (호출 실패·JSON 아님)."""


class DraftAnswerError(DraftError):
    """모델 답을 쓸 수 없다 (JSON 아님 등). 다시 시킬 수 있다."""


def new_spec(name: str, base: Mapping[str, Any] | None = None) -> dict:
    """빈 초안 위에 base 를 얹고 이름은 새 에이전트 것으로."""
    return {**EMPTY_SPEC, **(base or {}), "name": name}


def spec_ready(spec: Mapping[str, Any], tools: Mapping[str, BaseTool], models: ModelCatalog) -> bool:
    """spec 의 모델·도구·서브에이전트가 지금 서버에 다 있는지 (템플릿 '준비 중' 표시)."""
    presets = load_subagents()
    model_id = spec.get("model_id")
    return ((model_id is None or model_id in models.models)
            and all(name in tools for name in spec.get("tools") or [])
            and all(isinstance(item, str) and item in presets
                    and all(t in tools for t in presets[item].spec.tools) for item in spec.get("subagents") or []))


def draft_from_published(spec: Mapping[str, Any]) -> dict:
    """게시 버전 spec → 초안 모양. 풀어 둔 서브에이전트 설정을 기본 서브에이전트 id 로 되돌린다."""
    presets = load_subagents()
    subagents = [item if isinstance(item, str) else item.get("name") for item in spec.get("subagents") or []]
    return {**spec, "subagents": [name for name in subagents if name in presets]}


def expand_subagents(spec: Mapping[str, Any]) -> dict:
    """초안 → 실행·게시용 spec. 기본 서브에이전트 id 를 설정으로 푼다. 없는 id 면 KeyError."""
    presets = load_subagents()
    return {**spec, "subagents": [asdict(presets[item].spec) if isinstance(item, str) else item
                                  for item in spec.get("subagents") or []]}


def _load_config(path: str | Path | None = None) -> dict:
    path = Path(path or os.environ.get("AGENT_DRAFT_CONFIG") or DEFAULT_DRAFT_CONFIG)
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def draft_model_id() -> str | None:
    return _load_config().get("model_id")


def draft_model(models: ModelCatalog, requested: str | None, configured: str | None) -> str:
    """초안을 짜는 모델: 화면에서 고른 것 → 설정 파일 → 기본 모델. 목록에 없거나 설정이 없으면 ValueError."""
    model_id = requested or configured or models.default
    spec = models.models.get(model_id)
    if spec is None:
        raise ValueError(f"모델 목록에 없는 모델입니다: {model_id}")
    if not model_ready(spec):
        raise ValueError(f"'{spec.label}' 모델은 서버 설정이 없어 지금 쓸 수 없어요.")
    return model_id


async def admit_draft_model(egress: EgressPolicy | None, principal: Principal, models: ModelCatalog, model_id: str) -> None:
    """초안은 그래프 밖에서 모델을 부르므로 여기서 외부 모델 사용 권한을 판정·기록한다 (core/middleware/egress.py).
    막히면 PermissionError(화면에 보여 줄 문장)."""
    if egress is None:
        return
    spec = models.get(model_id)
    result = await egress.admit_model(principal, spec)
    if result.decision is not Decision.ALLOW:
        raise PermissionError(egress.model_denied_text(spec, result))


def json_model(model: BaseChatModel, config: Mapping[str, Any]) -> BaseChatModel:
    """json_mode 면 모델 서버에 JSON 객체로만 답하게 한다 (OpenAI·llama-server·vLLM 의 response_format)."""
    return model.bind(response_format={"type": "json_object"}) if config.get("json_mode") else model


def _model_line(spec, ready: bool) -> str:
    notes = (["외부 모델" + ("" if spec.max_doc_grade else ", 사내 문서 못 씀")] if spec.external else []) + \
            ([] if ready else ["지금 쓸 수 없음 — 고르지 말 것"])
    return f"- {spec.id}: {spec.label}" + (f" ({', '.join(notes)})" if notes else "")


def _catalog_text(tools: Mapping[str, BaseTool], models: ModelCatalog,
                  documents: Sequence[Mapping[str, Any]] = ()) -> str:
    lines = ["모델:"]
    lines += [_model_line(m, model_ready(m)) for m in models.models.values()]
    lines.append("도구:")
    for name, tool in tools.items():
        meta = tool.metadata or {}
        summary = (tool.description or "").strip().splitlines()[:1]
        lines.append(f"- {name} ({meta.get('display_name', name)}, {meta.get('effect', 'write')}): {''.join(summary)}")
    lines.append("서브에이전트:")
    lines += [f"- {key}: {entry.spec.description.strip()}" for key, entry in load_subagents().items()
              if all(t in tools for t in entry.spec.tools)]
    lines.append("미들웨어 (key: 설명 / params):")
    lines += [f"- {key}: {value['label']} / {', '.join(value.get('params') or []) or '없음'}"
              for key, value in load_middleware_config().selectable.items()]
    lines.append("지식 문서 (id: 제목, 분류, 보안 등급):")
    lines += [f"- {d['id']}: {d['title']}, {d['category']}, {d['security_grade']}등급" for d in documents] or ["(없음)"]
    return "\n".join(lines)


_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


def _json_object(text: str) -> dict:
    """모델 답에서 JSON 객체 하나를 꺼낸다. 생각 블록(<think>)·코드 울타리·앞뒤 설명은 건너뛴다."""
    text = _THINK.sub("", text)
    decoder = json.JSONDecoder()
    found_brace = False
    for start in [m.start() for m in re.finditer(r"\{", text)]:
        found_brace = True
        try:
            value, _ = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    raise DraftAnswerError("모델 답의 JSON 을 읽지 못했습니다." if found_brace else "모델 답에 JSON 이 없습니다.")


async def ask_json(model: BaseChatModel, messages: list, attempts: int, check) -> Any:
    """JSON 으로 답을 받아 check 로 검사한다. 쓸 수 없는 답이면 이유를 알려 주고 attempts 번까지 다시 시킨다.
    check 가 DraftAnswerError 를 내면 다시 시키고, 그 밖의 오류는 그대로 올린다."""
    problem = "초안을 만들지 못했습니다."
    for _ in range(max(1, attempts)):
        try:
            reply = await model.ainvoke(messages)
        except Exception as error:  # 모델 서버 오류는 종류가 많아 한데 묶는다
            raise DraftError("초안 모델을 부르지 못했습니다.") from error
        try:
            return check(_json_object(reply.text))
        except DraftAnswerError as error:
            problem = str(error)
            messages = [*messages, AIMessage(reply.text),
                        HumanMessage(f"이 답은 쓸 수 없습니다: {problem}\n고친 JSON 하나로만 다시 답하세요.")]
    raise DraftAnswerError(problem)


def _middleware(value: Any) -> list[dict]:
    """빌더에서 고를 수 있는 미들웨어만, 선언된 params 만 남긴다."""
    selectable = load_middleware_config().selectable
    out: dict[str, dict] = {}
    for item in value if isinstance(value, list) else []:
        key = item.get("key") if isinstance(item, Mapping) else item
        if key not in selectable:
            continue
        params = item.get("params") if isinstance(item, Mapping) and isinstance(item.get("params"), Mapping) else {}
        allowed = selectable[key].get("params") or []
        out[key] = {"key": key, "params": {k: v for k, v in params.items()
                                           if k in allowed and isinstance(v, (str, int, float)) and not isinstance(v, bool)}}
    return list(out.values())


def _knowledge(value: Any, current: list[int], documents: Sequence[Mapping[str, Any]], model) -> list[int]:
    """고를 수 있는 문서 id 만 남긴다. 이미 고정한 문서는 그대로 둘 수 있다.
    외부 모델이면 새로 넣는 문서는 그 모델에 보낼 수 있는 등급(max_doc_grade)까지만, 없으면 넣지 않는다."""
    grades = {int(d["id"]): int(d["security_grade"]) for d in documents}

    def sendable(doc_id: int) -> bool:
        if doc_id not in grades:
            return False
        if model is None or not model.external:
            return True
        return model.max_doc_grade is not None and grades[doc_id] <= model.max_doc_grade

    picked = []
    for item in value if isinstance(value, list) else []:
        try:
            doc_id = int(item)
        except (TypeError, ValueError):
            continue
        if doc_id in current or sendable(doc_id):
            picked.append(doc_id)
    return list(dict.fromkeys(picked))


EDITABLE = ("system_prompt", "model_id", "tools", "subagents", "middleware", "knowledge")


async def draft_edit(model: BaseChatModel, spec: Mapping[str, Any], instruction: str,
                     tools: Mapping[str, BaseTool], models: ModelCatalog,
                     documents: Sequence[Mapping[str, Any]] = ()) -> tuple[dict, str]:
    """설명이나 고칠 말로 초안을 고친다. 저장은 하지 않는다.
    답에 없는 항목은 지금 값을 그대로 두고, 목록에 없는 도구·서브에이전트·모델·미들웨어·문서는 버린다.
    documents: 직원이 읽을 수 있는 문서 (지식으로 고를 후보)."""
    config = _load_config()
    current = {key: spec.get(key) for key in EDITABLE}
    messages = [
        SystemMessage(config["system_prompt"].format(catalog=_catalog_text(tools, models, documents))),
        HumanMessage(f"지금 설정:\n{json.dumps(current, ensure_ascii=False)}\n\n요청:\n{instruction}"),
    ]
    answer = await ask_json(json_model(model, config), messages, int(config.get("max_attempts") or 1), lambda a: a)

    presets = load_subagents()
    usable = {key for key, entry in presets.items() if all(t in tools for t in entry.spec.tools)}
    edited = dict(spec)
    if isinstance(answer.get("system_prompt"), str) and answer["system_prompt"].strip():
        edited["system_prompt"] = answer["system_prompt"]
    model_id = answer.get("model_id")
    if model_id in models.models and model_ready(models.models[model_id]):
        edited["model_id"] = model_id
    if isinstance(answer.get("tools"), list):
        edited["tools"] = list(dict.fromkeys(t for t in answer["tools"] if t in tools))
    if isinstance(answer.get("subagents"), list):
        edited["subagents"] = list(dict.fromkeys(s for s in answer["subagents"] if s in usable))
    if isinstance(answer.get("middleware"), list):
        edited["middleware"] = _middleware(answer["middleware"])
    if isinstance(answer.get("knowledge"), list):
        chosen = models.models.get(edited.get("model_id") or models.default)
        knowledge = _knowledge(answer["knowledge"], list(spec.get("knowledge") or []), documents, chosen)
        if knowledge:
            edited["knowledge"] = knowledge
        else:
            edited.pop("knowledge", None)
    return edited, str(answer.get("summary") or "초안을 고쳤어요.")
