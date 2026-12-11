"""조회 규칙 — "이런 질문은 이 조회 툴의 실제 결과 없이 답하면 안 된다" 를 한 목록(DEFAULT_RULES)으로 둔다.

작은 모델은 "찾아보고 답하라"는 프롬프트를 자주 무시하고, 조회 없이 그럴듯한 규정·건수·수치를 지어낸다
(qwen3 8b·14b 모두 확인). 그래서 하네스가 최종 답을 받기 전에 규칙마다 한 번 검사한다.

규칙 하나 = LookupRule: 어떤 툴(tool)인지, 어떤 질문·답이면 필요한지(needed), 질문에서 인자를 어떻게 뽑는지(arguments),
어떤 툴이 성공하면 조회한 것으로 보는지(grounded_tools).
  - 사내 문서 RequireSearch  search_doc      규정을 묻거나 답에 "근거:"·조항 표시가 있을 때
  - 양식 문서 DocumentRule   fill_document   정리표·문서를 만들어 달라고 할 때 (양식은 업무 설정 outputs)
  - 업무 조회 DomainLookup   업무 설정(config/domains/*.yaml)의 lookups (만기 대출·고객 안내·금리·환율 등, harness/domains.py)
에이전트에 그 툴이 있을 때만 적용한다.

어떻게 강제하나 (하네스 runner.py, 규칙마다 run 당 한 번):
1. 조회 없이 쓴 답은 버리고 (기록에 남기지 않는다), 그 툴 하나만 주고 "먼저 조회하라"고 다시 묻는다.
2. 그래도 부르지 않으면 질문에서 뽑은 인자로 하네스가 직접 부른다.
조회도 일반 툴 호출과 똑같이 권한 검사·감사 로그를 거친다.
조회한 뒤의 답은 harness/answer_check.py 가 숫자·근거·완료 주장을 한 번 더 본다.

심사 건 조회(harness/review_grounding.py)는 등록(쓰기)까지 이어지는 흐름이라 따로 둔다 (UC-04, 이번 범위 밖).
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field

from contracts.harness import LLMToolCall, Message
from harness.domains import RULE_QUESTION, Unclear, domain_lookups, extract_args, output_for, writing_only  # noqa: F401

_CITATION = re.compile(r"근거\s*[:：]|제\s*\d+\s*(?:조|절|항|장)")
# "근거: 검색 결과 없음" 처럼 근거가 없다는 줄 (모델이 규칙을 어기고 자주 붙인다)
_EMPTY_CITATION = re.compile(r"^\s*근거\s*[:：][^\n]*(?:없음|없습니다|없다|찾지 못)[^\n]*$", re.M)
_RULE_QUESTION = RULE_QUESTION
# 검색어를 뽑을 때 떼어 낼 조사·어미 (간단한 근사. 형태소 분석기는 쓰지 않는다)
_SUFFIX = re.compile(r"(?:은|는|이|가|을|를|에|의|와|과|로|으로|에서|도|만|해|해요|해줘|할|할까|하나요|인가요|야|요|\?)+$")
_STOP = {"누가", "어떻게", "언제", "무엇", "뭐", "왜", "건", "것", "좀", "알려줘", "알려", "주세요", "해야", "하는", "할", "때"}

NUDGE = (
    "방금 답은 사내 문서를 확인하지 않고 쓴 것이라 쓸 수 없다. "
    "먼저 사내 문서 검색 툴로 관련 규정을 찾아라. 검색어는 질문의 핵심 단어 두세 개로 짧게 쓴다. 지금은 툴만 호출한다."
)


def strip_empty_citation(text: str) -> str:
    """"근거: 검색 결과 없음" 같은 빈 근거 줄을 지운다 (화면의 참고 문서 표시가 대신한다)."""
    return _EMPTY_CITATION.sub("", text).rstrip()


def keyword_query(text: str, limit: int = 2) -> str:
    """질문에서 검색어를 뽑는다: 조사·어미를 떼고 의미 있는 앞 단어 두 개."""
    words = []
    for raw in re.split(r"[\s,.!?~]+", text):
        w = raw.strip()
        stem = _SUFFIX.sub("", w)
        w = stem if len(stem) >= 2 else w  # "휴가" 의 '가' 처럼 단어 일부를 조사로 잘못 떼지 않게
        if len(w) >= 2 and w not in _STOP:
            words.append(w)
        if len(words) == limit:
            break
    return " ".join(words) or text.strip()[:30]


@dataclass(frozen=True)
class LookupRule:
    """조회 규칙 하나. 하위 클래스가 needed·arguments·nudge_text 를 정한다."""

    tool: str
    grounded_tools: frozenset[str]
    unavailable: str = "요청한 내용을 실제로 조회하지 못해 답할 수 없습니다. 잠시 뒤 다시 요청해 주세요."
    alternatives: tuple[str, ...] = ()  # 에이전트에 tool 이 없을 때 대신 부를 조회 툴 (같은 인자)

    def available(self, names) -> str | None:
        """에이전트가 가진 툴 중 이 규칙이 부를 툴 (없으면 None → 규칙을 쓰지 않음)."""
        return next((name for name in (self.tool, *self.alternatives) if name in names), None)

    def needed(self, question: str, answer: str, used_other_tools: bool = False) -> bool:
        raise NotImplementedError

    def arguments(self, question: str) -> dict | None:
        """하네스가 직접 부를 때의 인자. None 이면 직접 부르지 않는다."""
        return {}

    def nudge_text(self, tool: str) -> str:
        return f"방금 답은 실제 조회 없이 쓴 것이라 쓸 수 없다. 지금은 {tool} 툴만 호출하라."

    def nudge(self, tool: str | None = None) -> Message:
        return Message("user", self.nudge_text(tool or self.tool))

    def forced_call(self, reply: Message | None, question: str, tool: str | None = None) -> Message | None:
        """LLM 이 이 툴을 불렀으면 그 호출만 남기고, 아니면 하네스가 만든 호출. 만들 수 없으면 None."""
        tool = tool or self.tool
        calls = tuple(c for c in (reply.tool_calls if reply else ()) if c.tool_name == tool)
        if not calls:
            args = self.arguments(question)
            if args is None:
                return None
            calls = (LLMToolCall(f"forced_{uuid.uuid4().hex[:12]}", tool, args),)
        return Message("assistant", "", tool_calls=calls)


@dataclass(frozen=True)
class RequireSearch(LookupRule):
    """사내 문서 검색. search_tool 이 에이전트 툴에 없으면 아무것도 하지 않는다."""

    tool: str = "search_doc"
    grounded_tools: frozenset[str] = field(default_factory=lambda: frozenset({"search_doc", "get_doc_chunk", "parse_doc"}))
    unavailable: str = "등록된 규정에서 근거를 찾지 못했습니다."
    query_arg: str = "query"

    @property
    def search_tool(self) -> str:
        return self.tool

    def needed(self, question: str, answer: str, used_other_tools: bool = False) -> bool:
        """used_other_tools: 이번 run 에서 문서가 아닌 툴(심사 조회 등)이 성공했는가.
        그런 답에 붙은 근거 줄은 대개 형식적인 것이라 질문이 규정을 묻는 경우에만 강제한다."""
        cited = bool(_CITATION.search(_EMPTY_CITATION.sub("", answer)))
        return (cited and not used_other_tools) or bool(_RULE_QUESTION.search(question))

    def arguments(self, question: str) -> dict:
        return {self.query_arg: keyword_query(question)}

    def nudge_text(self, tool: str) -> str:
        return NUDGE

    def retry_arguments(self, question: str, tried: set[str]) -> dict | None:
        """검색 결과가 0건일 때 한 번 더 찾을 검색어 (결정 사항 1번). 이미 쓴 검색어와 다른 것만."""
        for query in (keyword_query(question, 1), keyword_query(question, 3)):
            if query and query not in tried:
                return {self.query_arg: query}
        return None


_DOC_QUESTION = re.compile(r"정리표|문서|PDF|pdf|워드|DOCX|docx|파일")
_DOC_ACTION = re.compile(r"만들|작성|뽑|정리|받")


@dataclass(frozen=True)
class DocumentRule(LookupRule):
    """양식 문서 만들기 (fill_document). 조회만 하고 "문서로 제공합니다"라고 끝내지 않게 fill_document 를 부르게 한다.
    (실측: 커스텀 에이전트가 조회만 하고 문서를 만들지 않음). 어느 양식인지는 업무 설정의 outputs 가 정한다."""

    tool: str = "fill_document"
    grounded_tools: frozenset[str] = field(default_factory=lambda: frozenset({"fill_document"}))
    unavailable: str = "문서를 만들지 못했습니다. 잠시 뒤 다시 요청해 주세요."

    def needed(self, question: str, answer: str, used_other_tools: bool = False) -> bool:
        return bool(_DOC_QUESTION.search(question) and _DOC_ACTION.search(question)
                    and not _RULE_QUESTION.search(question))

    def arguments(self, question: str) -> dict | None:
        """양식이 데이터를 직접 조회하는 산출 규칙(needs 없음)에 맞을 때만. 어떤 양식인지 모르면 직접 만들지 않는다."""
        output = output_for(question, set())
        if output is None or output.needs:
            return None
        params = extract_args(question, output.params)
        return None if isinstance(params, Unclear) else {"form_id": output.form, "params": params}

    def nudge_text(self, tool: str) -> str:
        return (f"방금 답은 문서를 실제로 만들지 않고 쓴 것이라 쓸 수 없다. 지금은 {tool} 툴만 호출하라. "
                "숫자·표는 넘기지 말고 양식 id 와 기간만 넘긴다.")


# 사내 문서·양식 문서는 공통 규칙, 업무 조회는 업무 설정(config/domains/*.yaml)에서 (harness/domains.py)
DEFAULT_RULES: tuple = (RequireSearch(), DocumentRule(), *domain_lookups())


def last_call_args(history: list[Message], tool: str) -> dict | None:
    """바로 앞 질문의 답에서 tool 을 불렀으면 그 인자. 더 이전 대화는 보지 않는다. history 는 이번 질문을 넣기 전의 대화다."""
    last_user = max((i for i, m in enumerate(history) if m.role == "user"), default=-1)
    found = None
    for message in history[last_user + 1:]:
        for call in message.tool_calls:
            if call.tool_name == tool:
                found = dict(call.arguments)
    return found


def last_prepare_args(history: list[Message]) -> dict | None:
    """바로 앞 답에서 고객 안내문 준비(prepare_maturity_notices)를 했으면 그 인자."""
    return last_call_args(history, "prepare_maturity_notices")
