"""업무 설정(config/domains/*.yaml)으로 조회·산출 규칙을 만든다. 하네스 코드는 업무 이름을 모른다.

설정 한 파일 = 업무 하나. 새 업무를 붙일 때는 조회 도구(MCP 등) + 이 파일 + 문서 양식 + 에이전트 템플릿만 더한다.

  id, name
  tools:            이 업무의 도구 (hints 를 넣을지 정할 때. lookups·outputs 의 도구는 따로 적지 않아도 된다)
  hints:            계획 담당(LLM)에게 줄 안내 줄. 이 업무의 도구가 하나라도 있을 때만 넣는다
  lookups:          조회 규칙 (계획에 이 조회가 없으면 넣는다)
    - tool:         조회 도구 이름
      alternatives: 그 도구가 없을 때 대신 부를 도구 (같은 인자)
      when:         정규식 목록. 모두 질문에 있어야 한다
      unless:       정규식 목록. 하나라도 있으면 넣지 않는다
      skip_rule_questions: 규정을 묻는 질문이면 넣지 않음 (기본 true)
      skip_writing: 글 쓰기 요청(문구·예시·초안…)이면 넣지 않음 (기본 true)
      covered_by:   이 도구들 중 하나가 계획에 있으면 이 조회는 이미 된 것으로 본다
      replaces:     이 조회가 필요하면 계획에서 뺄 도구 (예: 기간 조회가 필요하면 하루치 조회를 뺌)
      args:         인자 이름 → 뽑는 법 (harness/extract.py): date | {period: {default_days, max_days}, start, end}
                    | {days: {default, min, max}} | {choice: [...]} | {fixed: 값}
      clarify:      날짜를 정할 수 없을 때 되묻는 말
      unavailable:  조회하지 못했을 때 말
      nudge:        LLM 이 조회 없이 답했을 때 다시 시키는 말 ({tool} 자리에 도구 이름)
  outputs:          산출 규칙 (fill_document 양식)
    - form:         양식 id (config/document_forms)
      needs:        먼저 해야 하는 조회 도구 (그 결과의 bundle_id 로 양식을 채운다)
      when, unless: 위와 같다
      params:       양식 params 를 질문에서 뽑는 법 (args 와 같은 형식)
  requires:         도구 → 먼저 성공해야 하는 도구들
  confirm_first:    발송 도구 → 직원이 먼저 확인해야 하는 준비 도구
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from harness import extract
from harness.extract import Unclear

ROOT = Path(__file__).resolve().parents[4]
DOMAINS_DIR = Path(os.environ.get("DOMAINS_DIR", str(ROOT / "config/domains")))
# 계획 프롬프트의 "너는 {ORGANIZATION} 에이전트의 계획 담당이다" (다른 산업에 붙일 때 바꾼다)
ORGANIZATION = os.environ.get("ORGANIZATION_DESCRIPTION", "은행 업무")

# 규정을 묻는 질문 (조회 규칙 대부분이 이런 질문이면 빠진다. 문서 검색 규칙 RequireSearch 가 맡는다)
# '기준'은 '2026-12-01 기준으로'·'오늘 기준'처럼 날짜 바로 뒤면 '그 날짜로 센'이라는 뜻이라 규정 낱말로 보지 않는다
# (2026-12-10 '2026-12-01 기준으로 시장동향 보고서 작성해줘'가 규정 질문으로 빠짐). 뒤보기는 고정 길이만 되어 나눠 적는다
_AS_OF = "".join(f"(?<!{w})(?<!{w} )" for w in ("오늘", "현재", "지금", "어제", "일", r"\d"))
RULE_QUESTION = re.compile(
    r"규정|내규|지침|규칙|절차|조항|조문|매뉴얼|" + _AS_OF + r"기준(?!\s*(?:금리|환율|가격|일|시각))|추심|설명의무|고객확인|누가\s*승인|승인\s*권|"
    r"어떻게\s*(?:적|써|작성|처리|해야)|해야\s*(?:해|하나|돼|합니까|하나요)"
)
# 글 쓰기 요청 ("안내 문구 예시 써 줘"): 조회하지 않는다. 보내 달라는 말이 같이 있으면 실제 발송 요청이다
# (2026-12-10 라우팅 평가 L07: '만기 + 고객' 낱말만 보고 만기 대출 조회를 넣음)
_WRITING = re.compile(r"문구|문안|예시|초안|템플릿|샘플|다듬|고쳐|번역|써\s*줘|써\s*주")
_SEND_ASK = re.compile(r"보내|발송|전송")


def writing_only(question: str) -> bool:
    return bool(_WRITING.search(question) and not _SEND_ASK.search(question))


def _patterns(value) -> tuple[re.Pattern, ...]:
    if value is None:
        return ()
    items = value if isinstance(value, list) else [value]
    return tuple(re.compile(str(item), re.I) for item in items)


@dataclass(frozen=True)
class Trigger:
    when: tuple[re.Pattern, ...] = ()
    unless: tuple[re.Pattern, ...] = ()
    skip_rule_questions: bool = True
    skip_writing: bool = True

    def matches(self, question: str) -> bool:
        return (bool(self.when) and all(p.search(question) for p in self.when)
                and not any(p.search(question) for p in self.unless)
                and not (self.skip_rule_questions and RULE_QUESTION.search(question))
                and not (self.skip_writing and writing_only(question)))

    @classmethod
    def load(cls, raw: dict) -> Trigger:
        return cls(_patterns(raw.get("when")), _patterns(raw.get("unless")),
                   bool(raw.get("skip_rule_questions", True)), bool(raw.get("skip_writing", True)))


def extract_args(question: str, spec: dict[str, Any]) -> dict | Unclear:
    """설정의 args → 인자. 질문에 없는 값은 넣지 않는다 (도구 기본값). 정할 수 없으면 Unclear."""
    out: dict[str, Any] = {}
    for name, how in (spec or {}).items():
        kind, options = (how, {}) if isinstance(how, str) else next(iter(how.items()))
        if kind == "date":
            value = extract.one_date(question)
            if isinstance(value, Unclear):
                return value
            if value is not None:
                out[name] = value
        elif kind == "period":
            options = options or {}
            found = extract.period(question, default_days=options.get("default_days"),
                                   max_days=options.get("max_days", 400))
            if isinstance(found, Unclear):
                return found
            if found is not None:
                out[options.get("start", "start")], out[options.get("end", "end")] = found
        elif kind == "days":
            options = options or {}
            out[name] = extract.days(question, options.get("default", 30), options.get("min", 1), options.get("max", 365))
        elif kind == "choice":
            picked = extract.choice(question, options)
            if picked is not None:
                out[name] = picked
        elif kind == "fixed":
            out[name] = options
        else:
            raise ValueError(f"모르는 인자 뽑기 방법: {kind}")
    return out


@dataclass(frozen=True)
class DomainLookup:
    """설정으로 만든 조회 규칙 (harness/grounding.LookupRule 과 같은 모양)."""

    tool: str
    grounded_tools: frozenset[str]
    domain: str = ""
    trigger: Trigger = field(default_factory=Trigger)
    args: dict = field(default_factory=dict)
    replaces: tuple[str, ...] = ()
    alternatives: tuple[str, ...] = ()
    clarify: str = "조회할 날짜를 날짜로 알려 주세요 (예: 12월 5일, 2026-12-05). 날짜를 추측해서 조회하지 않습니다."
    unavailable: str = "요청한 내용을 실제로 조회하지 못해 답할 수 없습니다. 잠시 뒤 다시 요청해 주세요."
    nudge_message: str = ""

    def available(self, names) -> str | None:
        return next((name for name in (self.tool, *self.alternatives) if name in names), None)

    def needed(self, question: str, answer: str = "", used_other_tools: bool = False) -> bool:
        return self.trigger.matches(question)

    def bound(self, question: str) -> dict | Unclear:
        return extract_args(question, self.args)

    def arguments(self, question: str) -> dict | None:
        found = self.bound(question)
        return None if isinstance(found, Unclear) else found

    def nudge_text(self, tool: str) -> str:
        return (self.nudge_message or "방금 답은 실제 조회 없이 쓴 것이라 쓸 수 없다. 수치를 지어내지 말고 지금은 {tool} 툴만 호출하라."
                ).format(tool=tool)

    def nudge(self, tool: str | None = None):
        from contracts.harness import Message
        return Message("user", self.nudge_text(tool or self.tool))

    def forced_call(self, reply, question: str, tool: str | None = None):
        from harness.grounding import LookupRule
        return LookupRule.forced_call(self, reply, question, tool)  # type: ignore[arg-type]


@dataclass(frozen=True)
class DomainOutput:
    form: str
    needs: str = ""  # 비우면 양식이 데이터를 직접 조회한다 (양식의 source.provider)
    domain: str = ""
    trigger: Trigger = field(default_factory=Trigger)
    params: dict = field(default_factory=dict)
    replaces: tuple[str, ...] = ()  # 이 양식 문서로 만들 때 계획에서 빼는 도구 (예: 예전 리포트 경로)


@dataclass(frozen=True)
class Domain:
    domain_id: str
    name: str
    hints: tuple[str, ...] = ()
    lookups: tuple[DomainLookup, ...] = ()
    declared_tools: frozenset[str] = frozenset()
    outputs: tuple[DomainOutput, ...] = ()
    requires: dict[str, tuple[str, ...]] = field(default_factory=dict)
    confirm_first: dict[str, str] = field(default_factory=dict)

    @property
    def tools(self) -> set[str]:
        names = {l.tool for l in self.lookups} | {a for l in self.lookups for a in l.alternatives}
        names |= {o.needs for o in self.outputs if o.needs} | set(self.requires) | set(self.confirm_first)
        return names | set(self.confirm_first.values()) | set(self.declared_tools)


def load_domain(path: Path) -> Domain:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    domain_id = raw["id"]
    lookups = []
    for item in raw.get("lookups", []):
        covered = frozenset({item["tool"], *item.get("covered_by", [])})
        kwargs = {k: item[k] for k in ("clarify", "unavailable") if k in item}
        if "nudge" in item:
            kwargs["nudge_message"] = item["nudge"]
        lookups.append(DomainLookup(item["tool"], covered, domain_id, Trigger.load(item), item.get("args", {}),
                                    tuple(item.get("replaces", [])), tuple(item.get("alternatives", [])), **kwargs))
    outputs = [DomainOutput(o["form"], o.get("needs", ""), domain_id, Trigger.load(o), o.get("params", {}),
                            tuple(o.get("replaces", []))) for o in raw.get("outputs", [])]
    return Domain(domain_id, raw.get("name", domain_id), tuple(raw.get("hints", [])), tuple(lookups),
                  frozenset(raw.get("tools", [])), tuple(outputs),
                  {k: tuple(v) for k, v in (raw.get("requires") or {}).items()}, dict(raw.get("confirm_first") or {}))


def load_domains(directory: Path | None = None) -> tuple[Domain, ...]:
    directory = directory or DOMAINS_DIR
    if not directory.is_dir():
        return ()
    domains = tuple(load_domain(path) for path in sorted(directory.glob("*.yaml")))
    ids = [d.domain_id for d in domains]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{directory}: 업무 id 가 겹칩니다")
    return domains


DOMAINS: tuple[Domain, ...] = load_domains()


def domain_lookups(domains: tuple[Domain, ...] = DOMAINS) -> tuple[DomainLookup, ...]:
    return tuple(lookup for d in domains for lookup in d.lookups)


def lookup_for(tool: str, domains: tuple[Domain, ...] = DOMAINS) -> DomainLookup | None:
    return next((l for l in domain_lookups(domains) if tool in (l.tool, *l.alternatives)), None)


def output_for(question: str, planned: set[str], domains: tuple[Domain, ...] = DOMAINS) -> DomainOutput | None:
    """질문에 맞는 산출 양식 (먼저 할 조회가 계획에 있는 것만)."""
    return next((o for d in domains for o in d.outputs
                 if (not o.needs or o.needs in planned) and o.trigger.matches(question)), None)


def claims(question: str, names: set[str], domains: tuple[Domain, ...] = DOMAINS) -> bool:
    """에이전트가 가진 업무 도구의 조회·산출 규칙에 걸리는 질문인가. 걸리면 규정 질문으로 보지 않는다
    (예: '2026-12-01 기준으로 시장동향 보고서'의 '기준'·'오늘 기준 평택 재고'의 '기준'). 업무마다 코드에 예외를 두지 않는다."""
    for d in domains:
        for rule in d.lookups:
            if names & {rule.tool, *rule.alternatives} and rule.needed(question):
                return True
        for output in d.outputs:
            usable = output.needs in names if output.needs else "fill_document" in names
            if usable and output.trigger.matches(question):
                return True
    return False


def requires(domains: tuple[Domain, ...] = DOMAINS) -> dict[str, tuple[str, ...]]:
    merged: dict[str, tuple[str, ...]] = {}
    for d in domains:
        merged.update(d.requires)
    return merged


def confirm_first(domains: tuple[Domain, ...] = DOMAINS) -> dict[str, str]:
    merged: dict[str, str] = {}
    for d in domains:
        merged.update(d.confirm_first)
    return merged


def hints(names: set[str], domains: tuple[Domain, ...] = DOMAINS) -> list[str]:
    """에이전트가 가진 도구의 업무 안내 줄만."""
    return [line for d in domains if d.tools & names for line in d.hints]
