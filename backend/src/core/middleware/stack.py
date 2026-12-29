"""에이전트 하나에 붙일 미들웨어 묶음 만들기.

순서 (앞이 바깥쪽):
  A. 서버가 항상 거는 가드 — 모델 재시도 · 모델 호출 제한 · 순서를 지켜야 하는 툴은 하나씩 · 틀이 붙이는 툴 숨기기 · 개인정보 가리기(redact 등. placeholder 는 모델이 한다) · 반출 검사(외부 모델 권한·외부 MCP)
     · 문서 등급 라벨(외부 전송 검사) · 주입 거르기 · URL 검사(사내망·허용 도메인) · 권한 · 읽기 툴 재시도 · 툴 시간 제한
  B. 사용자가 빌더에서 고른 미들웨어 (config/middleware.yaml 의 selectable 안에서만).
     그 뒤에 사용자 기억(core/middleware/memory.py) — memory=True 로 부른 메인 에이전트에만, GuardDeps.memory 가 있을 때 붙는다.
  C. 오늘 날짜(always.current_date) → 답 언어 지시·답 글 군더더기 지우기(always.reply_language) — 맨 안쪽이라 시스템 지시의 맨 끝에 붙는다.
B 는 A 안쪽에 붙으므로 A 를 건너뛸 수 없다. 설정 값은 config/middleware.yaml 에서 읽는다 (core/config.py 가 찾는다).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any, Protocol

from langchain.agents import middleware as lc_middleware
from langchain.agents.middleware import (
    AgentMiddleware,
    ModelRetryMiddleware,
    PIIMiddleware,
    ToolRetryMiddleware,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool

from core.middleware.call_limit import CallLimitMiddleware
from core.middleware.current_date import CurrentDateMiddleware
from core.middleware.egress import EgressMiddleware, EgressPolicy
from core.middleware.hidden_tools import hidden_tools
from core.middleware.injection_guard import InjectionGuard, InjectionGuardMiddleware
from core.middleware.label import DocGrades, DocLabelMiddleware
from core.middleware.memory import UserMemoryBackend, UserMemoryMiddleware
from core.middleware.permission import PermissionMiddleware
from core.middleware.pii import applies as pii_applies
from core.middleware.reply_language import ReplyLanguageMiddleware
from core.middleware.tool_order import ToolOrderMiddleware
from core.middleware.tool_reply import ToolReplyMiddleware
from core.middleware.tool_timeout import ToolTimeoutMiddleware
from core.middleware.url_guard import UrlGuardMiddleware, UrlPolicy
from core.config import load_yaml
from core.models import ModelCatalog, ModelSpec, build_chat_model
from core.safeguard import ContentCheck
from permission.contracts import AuditLogger, PermissionChecker

@dataclass(frozen=True)
class MiddlewareChoice:
    """빌더에서 사용자가 고른 미들웨어 하나. key 는 middleware.yaml 의 selectable 키."""

    key: str
    params: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class MiddlewareConfig:
    always: Mapping[str, Any]
    selectable: Mapping[str, Any]
    memory: Mapping[str, Any] = field(default_factory=dict)


def load_middleware_config(path: str | Path | None = None) -> MiddlewareConfig:
    raw = load_yaml("middleware.yaml", path)
    return MiddlewareConfig(always=raw["always"], selectable=raw.get("selectable") or {}, memory=raw.get("memory") or {})


@dataclass(frozen=True)
class GuardDeps:
    """가드가 쓰는 바깥 부품. 실행 환경마다 서버가 만든다."""

    checker: PermissionChecker
    audit: AuditLogger
    tools: Mapping[str, BaseTool]  # 우리 툴 전부 (이름 → 툴). 권한·주입 거르기·재시도 대상
    injection_guard: InjectionGuard | None = None  # None 이면 주입 거르기를 붙이지 않는다
    doc_grades: DocGrades | None = None  # doc_id → 등급 조회. None 이면 모든 문서를 unknown_grade 로 본다
    memory: UserMemoryBackend | None = None  # 사용자 기억 저장소. None 이면 기억을 붙이지 않는다
    egress: EgressPolicy | None = None  # 외부 모델 권한·외부 MCP 반출 검사. None 이면 붙이지 않는다 (시험용)
    content_check: ContentCheck | None = None  # 발송 전 글 검사 (Kanana Siren). None 이면 검사하지 않는다


def _pii(cfg: Mapping[str, Any], model: ModelSpec) -> list[AgentMiddleware]:
    if cfg["strategy"] == "placeholder" or not pii_applies(cfg, external=model.external):
        return []  # placeholder 는 모델이 직접 가린다 (core/models.py build_chat_model)
    common = {
        "strategy": cfg["strategy"],
        "apply_to_input": cfg["apply_to_input"],
        "apply_to_tool_results": cfg["apply_to_tool_results"],
    }
    found: list[AgentMiddleware] = [PIIMiddleware(pii_type, **common) for pii_type in cfg.get("types") or []]
    found += [PIIMiddleware(name, detector=pattern, **common) for name, pattern in (cfg.get("patterns") or {}).items()]
    return found


def _tools_with_effect(tools: Mapping[str, BaseTool], effects: Sequence[str]) -> list[str]:
    return [name for name, tool in tools.items() if (tool.metadata or {}).get("effect") in effects]


def always_middleware(config: MiddlewareConfig, deps: GuardDeps, model: ModelSpec,
                      actor: Mapping[str, Any] | None = None) -> list[AgentMiddleware]:
    a = config.always
    return [
        ModelRetryMiddleware(**a["model_retry"]),
        CallLimitMiddleware(**a["model_call_limit"]),
        ToolReplyMiddleware(deps.tools),
        ToolOrderMiddleware(deps.tools),
        *hidden_tools(a),
        *_pii(a["pii"], model),
        *tool_middleware(config, deps, model, pii_masked=pii_applies(a["pii"], external=model.external), actor=actor),
    ]


def tool_middleware(config: MiddlewareConfig, deps: GuardDeps, model: ModelSpec | None, *,
                    pii_masked: bool = False, actor: Mapping[str, Any] | None = None) -> list[AgentMiddleware]:
    """툴 호출에 거는 가드 (반출 검사 · 라벨 · 주입 거르기 · URL 검사 · 권한 · 재시도 · 시간 제한). 반출 검사는 모델 호출에도 건다.
    model=None 은 모델 없이 툴을 바로 부르는 워크플로 툴·알림 칸이 쓴다.
    actor: 이 가드를 단 실행 주체 (메인·서브에이전트·참조 에이전트). 감사 기록·승인 카드에 남는다."""
    a = config.always
    stack: list[AgentMiddleware] = []
    egress = None
    if deps.egress is not None:  # 모델 재시도 안쪽: 다시 보낼 때마다 판정·기록한다
        egress = EgressMiddleware(deps.egress, model, pii_masked=pii_masked, actor=actor)
        stack.append(egress)
    # 라벨은 주입 거르기보다 바깥: 안쪽 미들웨어가 ToolMessage 를 그대로 받아 거를 수 있게
    stack.append(DocLabelMiddleware(deps.doc_grades, model, deps.tools, **a["doc_label"],
                                    on_withheld=egress.withheld if egress else None))
    if deps.injection_guard is not None:
        stack.append(InjectionGuardMiddleware(deps.injection_guard, guarded_tools=deps.tools))
    # 권한보다 바깥: 막을 주소면 승인 카드를 띄우지 않고 바로 거절한다
    stack.append(UrlGuardMiddleware(UrlPolicy.from_config(a["url_guard"]), deps.tools,
                                    record=deps.egress.record_block if deps.egress else None, actor=actor))
    stack.append(PermissionMiddleware(deps.checker, deps.audit, guarded_tools=deps.tools,
                                      destinations=deps.egress.destinations if deps.egress else None, actor=actor,
                                      content_check=deps.content_check, preview=a.get("approval_preview")))
    retry = a["tool_retry"]
    if retry_tools := _tools_with_effect(deps.tools, retry["effects"]):
        stack.append(ToolRetryMiddleware(max_retries=retry["max_retries"], tools=retry_tools))
    stack.append(ToolTimeoutMiddleware(a["tool_timeout"]["default_seconds"], deps.tools))
    return stack


def current_date(config: MiddlewareConfig) -> list[AgentMiddleware]:
    """오늘 날짜 알림. 설정 문장이 비어 있으면 붙이지 않는다."""
    instruction = ((config.always.get("current_date") or {}).get("instruction") or "").strip()
    return [CurrentDateMiddleware(instruction)] if instruction else []


def reply_language(config: MiddlewareConfig) -> list[AgentMiddleware]:
    """답 언어 지시. 설정 문장이 비어 있으면 붙이지 않는다."""
    raw = config.always.get("reply_language") or {}
    instruction, cleanup = (raw.get("instruction") or "").strip(), [tuple(pair) for pair in raw.get("cleanup") or []]
    return [ReplyLanguageMiddleware(instruction, cleanup)] if instruction or cleanup else []


def selected_middleware(config: MiddlewareConfig, choices: Sequence[MiddlewareChoice]) -> list[AgentMiddleware]:
    stack: list[AgentMiddleware] = []
    former = config.memory.get("former_choice")
    for choice in choices:
        if former and choice.key == former:  # 기억은 이제 항상 붙는다. 예전 spec 의 선택은 건너뛴다
            continue
        entry = config.selectable.get(choice.key)
        if entry is None:
            raise ValueError(f"고를 수 없는 미들웨어입니다: {choice.key}")
        unknown = set(choice.params) - set(entry.get("params") or [])
        if unknown:
            raise ValueError(f"{choice.key} 에 쓸 수 없는 설정입니다: {', '.join(sorted(unknown))}")
        stack.append(getattr(lc_middleware, entry["class"])(**dict(choice.params)))
    names = [m.name for m in stack]
    if len(names) != len(set(names)):
        raise ValueError("같은 미들웨어를 두 번 고를 수 없습니다")
    return stack


class MiddlewareFactory(Protocol):
    """(모델 id, 사용자 선택, 실행 주체) → 미들웨어 묶음. memory=True 면 사용자 기억을 붙인다 (메인 에이전트만)."""

    def __call__(self, model_id: str | None, choices: Sequence[MiddlewareChoice], *,
                 actor: Mapping[str, Any] | None = None, memory: bool = False) -> list[AgentMiddleware]: ...


def memory_extractor(memory: Mapping[str, Any], catalog: ModelCatalog) -> Callable[[], BaseChatModel] | None:
    """기억할 줄을 뽑는 모델 (memory.extract_model). 직원 말이 회사 밖으로 나가지 않게 사내 모델만 받는다.
    모델은 처음 쓸 때 한 번 만든다 (환경변수가 없는 시험 환경에서도 조립은 된다)."""
    if not (model_id := memory.get("extract_model")):
        return None
    spec = catalog.get(model_id)
    if spec.external:
        raise ValueError(f"memory.extract_model 은 사내 모델이어야 합니다: {model_id} 는 외부 모델입니다")
    return cache(lambda: build_chat_model(spec))


def middleware_factory(config: MiddlewareConfig, deps: GuardDeps, catalog: ModelCatalog) -> MiddlewareFactory:
    """(모델 id, 사용자 선택) → 미들웨어 묶음. 조립 함수가 메인·서브에이전트마다 부른다 (인스턴스는 매번 새로)."""
    extractor = memory_extractor(config.memory, catalog) if deps.memory is not None else None

    def build(model_id: str | None, choices: Sequence[MiddlewareChoice], *,
              actor: Mapping[str, Any] | None = None, memory: bool = False) -> list[AgentMiddleware]:
        return (always_middleware(config, deps, catalog.get(model_id), actor)
                + selected_middleware(config, choices)
                + ([UserMemoryMiddleware(deps.memory, extractor)] if memory and deps.memory is not None else [])
                + current_date(config) + reply_language(config))

    return build
