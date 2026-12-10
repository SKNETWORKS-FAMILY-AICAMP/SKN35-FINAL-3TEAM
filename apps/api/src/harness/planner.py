"""플래너: 직원 요청을 "어떤 툴을 어떤 순서로 쓸지" 계획으로 바꾼다.

흐름 (harness/plan_runner.py 가 실행한다):
  1. make_plan   LLM 이 에이전트의 툴 목록·역할 설명을 보고 JSON 계획을 낸다. {"steps": [{"tool", "goal"}]}
  2. check_plan  코드가 계획을 검사·보정한다. LLM 의 계획을 그대로 믿지 않는다 (작은 모델은 조회를 자주 빠뜨린다).
                 - 에이전트에 없는 툴, 겹치는 단계는 뺀다
                 - 저장·발송(write·send) 단계는 직원이 만들기·저장·보내기를 분명히 요청했을 때만 남긴다
                 - 조회 규칙(harness/grounding.py)이 필요하다고 보는 조회가 빠졌으면 앞에 넣는다
                 - 앞 단계 결과가 필요한 툴(REQUIRES)은 그 단계를 앞에 넣는다 (예: 리포트 저장 앞에 시장 조회)
  3. 계획을 못 읽으면(JSON 아님·모델 오류) 빈 계획에서 2번 보정만 한 계획을 쓴다 (fallback).
툴 실행은 계획의 단계마다 그 툴 하나만 LLM 에게 붙여서 한다. 권한 검사·감사 로그는 기존 경로 그대로다.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from dataclasses import dataclass, field

from contracts.harness import LLMClient, Message, ToolSpec
from harness.attachment_grounding import refers_to_attachment
from harness import domains
from harness.grounding import LookupRule, RequireSearch, last_call_args
from harness.market_grounding import wants_report

log = logging.getLogger(__name__)

# 계획 한 번에 기다리는 시간(초). 넘으면 규칙만으로 계획한다
# (2026-11-24 실측: qwen3 8b 가 /no_think 를 무시하고 생각만 하다 4분 걸린 적이 있음)
PLANNER_TIMEOUT = float(os.environ.get("HARNESS_PLANNER_TIMEOUT_SECONDS", "60"))
# 첨부를 읽어도 사내 문서 검색이 따로 필요한 질문 (첨부를 사내 규정과 비교 등)
_CORPORATE = re.compile(r"사내|내규|우리\s*(?:은행|회사|규정)|규정|지침")

EFFECT_LABEL = {"read": "조회", "write": "저장", "send": "발송"}
# 저장·발송 툴은 이런 요청이 있을 때만 계획에 남긴다
_ASKS_ACTION = re.compile(r"만들|작성|생성|저장|보내|발송|등록|올려|넣어|정리표|정리해|뽑아|추가|알림함|받을|받고|PDF|pdf|DOCX|docx")

# 툴 → 그 툴보다 먼저 성공해야 하는 툴들 (에이전트에 있는 것만 넣는다). 업무 도구는 업무 설정(config/domains)의 requires
REQUIRES: dict[str, tuple[str, ...]] = {
    "get_doc_chunk": ("search_doc",),
    **domains.requires(),
}
# 발송 툴 → 직원이 먼저 확인해야 하는 준비 툴 (업무 설정의 confirm_first).
# 준비가 같은 계획에 있으면 발송은 빼고, 다음 요청("보내 줘")에서 한다
CONFIRM_FIRST: dict[str, str] = domains.confirm_first()
# 산출(양식 문서) 도구와 예전 리포트 저장 도구: 계획에 있으면 산출 규칙이 양식 단계를 또 넣지 않는다
OUTPUT_TOOLS = {"fill_document", "save_morning_report"}
# 메일 발송(send_mail)은 보내 달라는 요청이고 초안 요청이 아닐 때만 계획에 둔다.
# 받는 사람은 단계에서 코드가 직원 목록으로 정하고(harness/steps.py), 못 찾으면 보내지 않고 초안만 쓴다.
# 초안만 달라고 하면 답에 초안('제목: ...' + 본문)을 쓰고, 화면의 '메일로 보내기'에서 직원을 골라 보낸다
_SEND_VERB = re.compile(r"보내|발송|전송")
_DRAFT = re.compile(r"초안|draft", re.I)
# 첨부 표로 계산해 달라는 말 (합계·차액·증감·비율·평균). 이런 질문이면 첨부 읽기 뒤에 계산 단계를 넣는다
CALC_WORDS = re.compile(r"합계|합산|총합|총액|더하|더한|빼|차이|차액|증감|증가|감소|늘었|줄었|늘어|줄어|비율|비중|%|퍼센트|"
                        r"평균|계산|몇\s*배|얼마나|이익|손익|마진|수익률")
# 짧은 업무 질문 ("당좌 개설 서류?", "연차 며칠?"). 계획 LLM 이 도구를 하나도 고르지 않았을 때만 본다 (2026-12-10 실측:
# 같은 내용을 "당좌예금 개설할 때 필요한 서류는?"으로 물으면 검색하고, 짧게 물으면 2번 모두 검색 없이 "확인할 수 없습니다")
BUSINESS_WORDS = re.compile(r"서류|구비|제출|한도|기간|요건|자격|절차|수수료|연차|휴가|휴직|여비|출장|수당|급여|복무|징계|"
                            r"개설|해지|발급|신청|대상|조건|승인|보존|보관|우대|담보|보증|연체|송금|환전|예금|적금|당좌|어음|수표|"
                            r"전결|위임|결재")
# 글을 써 달라는 요청은 문서 검색으로 바꾸지 않는다 (초안은 답으로 쓴다)
_COMPOSE = re.compile(r"초안|작성|써\s*줘|써\s*주|만들|번역|요약|다듬|고쳐|문구|메일|문자|인사말")
_SMALLTALK = re.compile(r"^(?:안녕|반가|고마|감사|수고)")
_YES = re.compile(r"^\s*(?:응|어|네|넵|예|그래|좋아|ㅇㅇ|오케이|ok)(?:[\s.!,~]|$)", re.I)


def confirm_follow_up(question: str, by_name: dict, history: list[Message] | None = None) -> tuple[str, str] | None:
    """준비 결과(목록)를 본 뒤의 발송 요청이면 (준비 툴, 발송 툴). 보내 달라(또는 "응")는 말이고, 처음 요청은 아니다.
    history 를 주면 바로 앞 답에서 준비 툴을 실제로 불렀을 때만이다 (2026-12-10 라우팅 평가 E03: 만기와 상관없는
    "팀장님께 메일 보내줘"에도 안내문 준비·발송을 붙였다). history 가 None 이면 대화를 모르는 호출이라 낱말로만 본다."""
    if _DRAFT.search(question) or not (_SEND_VERB.search(question) or _YES.match(question)):
        return None
    for send, prepare in CONFIRM_FIRST.items():
        if not {send, prepare} <= by_name.keys():
            continue
        if history is not None and last_call_args(history, prepare) is None:
            continue
        first_request = domains.lookup_for(prepare)
        if first_request is not None and first_request.tool == prepare and first_request.needed(question):
            continue
        return prepare, send
    return None


def notice_follow_up(question: str, by_name: dict, history: list[Message] | None = None) -> bool:
    return confirm_follow_up(question, by_name, history) is not None


PLANNER_PROMPT = """너는 {org} 에이전트의 계획 담당이다. 직원 요청을 처리할 단계를 정한다.
각 단계는 아래 도구 중 하나를 쓰는 일이다. 도구를 직접 호출하지 말고 계획만 쓴다.

사용할 수 있는 도구:
{tools}

규칙:
- 도구 이름은 위 목록에 있는 것만 그대로 쓴다.
- 규정·수치·고객·대출 정보가 필요한 답이면 그 정보를 조회하는 단계를 반드시 넣는다. 조회 없이 답하는 계획을 쓰지 않는다.
{hints}- 저장·발송 도구는 직원이 만들기·저장·보내기를 분명히 요청했을 때만 넣는다.
- 앞 단계 결과가 필요한 단계는 그 뒤에 둔다.
- 메일을 보내 달라는 요청이면 메일 보내기 도구를 넣는다. 받는 사람은 서버가 직원 목록에서 정한다.
  초안만 써 달라는 요청이면 넣지 않는다 (초안은 답으로 쓰고, 직원이 화면에서 받는 사람을 골라 보낸다).
- 첨부 파일 내용이 필요한 요청이면 parse_doc 을 첫 단계로 넣는다. 어떤 파일을 읽을지는 서버가 정한다.
- 도구가 필요 없는 요청(인사, 일반 개념 설명)이면 steps 를 빈 목록으로 둔다.
- 단계는 최대 {limit}개다. 최종 답 쓰기는 단계에 넣지 않는다.
- question 에는 앞선 대화를 반영해, 앞 대화 없이 혼자 읽어도 뜻이 통하는 요청을 한 문장으로 쓴다.
  예: 앞 요청 '해외 출장 여비 기준 알려줘' 다음에 '국내는?' → '국내 출장 여비 기준 알려줘'.
  앞선 대화가 없거나 앞 대화와 상관없는 요청이면 직원 요청을 그대로 쓴다.

에이전트 역할 (단계 순서의 참고):
{role}

출력 형식 (JSON 객체 하나만, 설명 없이):
{{"question": "혼자 읽히는 요청", "steps": [{{"tool": "도구 이름", "goal": "이 단계에서 할 일 한 문장"}}]}}"""


@dataclass(frozen=True)
class PlanStep:
    tool: str
    goal: str = ""
    added_by: str = "planner"  # planner | rule | requires | fallback (어디서 넣은 단계인가)


@dataclass
class Plan:
    steps: list[PlanStep] = field(default_factory=list)
    source: str = "llm"  # llm | fallback
    notes: list[str] = field(default_factory=list)  # 검사가 고친 내용 (로그용)
    question: str = ""  # 앞 대화를 반영해 플래너가 다시 쓴 요청 (없으면 빈 값). 쓰는 곳: regulation.followup_query

    @property
    def tools(self) -> list[str]:
        return [s.tool for s in self.steps]

    def describe(self) -> str:
        return " → ".join(f"{s.tool}({s.added_by})" for s in self.steps) or "(도구 없음)"


def _plan_json(text: str) -> dict | None:
    """모델 답에서 JSON 객체를 꺼낸다. 코드 블록·앞뒤 설명이 섞여 있어도 첫 { 부터 마지막 } 까지 본다."""
    text = re.sub(r"^```(?:json)?|```$", "", (text or "").strip(), flags=re.MULTILINE).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def parse_question(text: str) -> str:
    """모델 답에서 앞 대화를 반영해 다시 쓴 요청(question)을 꺼낸다. 없거나 글이 아니면 빈 값."""
    value = (_plan_json(text) or {}).get("question")
    return re.sub(r"\s+", " ", value).strip()[:300] if isinstance(value, str) else ""


def parse_plan(text: str) -> list[PlanStep] | None:
    """모델 답에서 계획을 꺼낸다. 코드 블록·앞뒤 설명이 섞여 있어도 첫 { 부터 마지막 } 까지 본다."""
    data = _plan_json(text)
    steps = data.get("steps") if data is not None else None
    if not isinstance(steps, list):
        return None
    out = []
    for item in steps:
        if isinstance(item, str):
            out.append(PlanStep(item.strip()))
        elif isinstance(item, dict) and isinstance(item.get("tool"), str):
            out.append(PlanStep(item["tool"].strip(), str(item.get("goal") or "")[:300]))
    return out


def _tool_lines(specs: list[ToolSpec]) -> str:
    return "\n".join(f"- {s.name} ({EFFECT_LABEL.get(s.effect, s.effect)}): {s.description}" for s in specs)


def _recent(history: list[Message], limit: int = 4) -> str:
    """앞선 대화 중 사용자·답변 메시지 몇 개 (예: "보낼까요?" 다음의 "응 보내줘" 를 이해하게)."""
    lines = [f"{m.role}: {m.content[:300]}" for m in history if m.role in ("user", "assistant") and m.content]
    return "\n".join(lines[-limit:])


async def make_plan(
    llm: LLMClient, question: str, history: list[Message], specs: list[ToolSpec],
    rules: tuple[LookupRule, ...], *, limit: int, files: list[dict] | None = None,
) -> Plan:
    role = next((m.content for m in history if m.role == "system"), "")
    hints = "".join(f"{line.rstrip()}\n" for line in domains.hints({s.name for s in specs}))
    prompt = PLANNER_PROMPT.format(tools=_tool_lines(specs), limit=limit, role=role[:1500] or "(없음)",
                                   hints=hints, org=domains.ORGANIZATION)
    recent = _recent(history)
    # /no_think: qwen3 가 생각 없이 바로 JSON 을 쓰게 한다 (사용자 메시지 끝에 있어야 듣는다)
    attached = ", ".join(f["filename"] + (" (이번에 첨부)" if f.get("new") else "") for f in files or [])
    user = ((f"앞선 대화:\n{recent}\n\n" if recent else "") + (f"첨부 파일: {attached}\n\n" if attached else "")
            + f"직원 요청:\n{question[:2000]}\n/no_think")
    steps: list[PlanStep] | None = None
    rewritten = ""
    try:
        reply = (await asyncio.wait_for(llm.chat([Message("system", prompt), Message("user", user)], []),
                                        PLANNER_TIMEOUT)).message
        steps = parse_plan(reply.content)
        rewritten = parse_question(reply.content) if recent else ""  # 앞 대화가 없으면 다시 쓸 것이 없다
    except TimeoutError:
        log.warning("플래너가 %g초 안에 답하지 않아 규칙으로 계획을 만듭니다", PLANNER_TIMEOUT)
    except Exception:
        log.warning("플래너 LLM 호출 실패, 규칙으로 계획을 만듭니다", exc_info=True)
    plan = Plan(steps or [], "llm" if steps is not None else "fallback", question=rewritten)
    return check_plan(plan, question, specs, rules, limit=limit, files=files, history=history)


def check_plan(plan: Plan, question: str, specs: list[ToolSpec], rules: tuple[LookupRule, ...], *, limit: int,
               files: list[dict] | None = None, history: list[Message] | None = None) -> Plan:
    """LLM 계획을 검사·보정한다 (모듈 설명 2번). plan 을 고쳐서 돌려준다."""
    by_name = {s.name: s for s in specs}
    asks_action = bool(_ASKS_ACTION.search(question))
    kept: list[PlanStep] = []
    for step in plan.steps:
        spec = by_name.get(step.tool)
        if spec is None:
            plan.notes.append(f"없는 도구 뺌: {step.tool}")
        elif any(k.tool == step.tool for k in kept):
            plan.notes.append(f"겹치는 단계 뺌: {step.tool}")
        elif spec.effect in ("write", "send") and not asks_action:
            plan.notes.append(f"요청하지 않은 저장·발송 뺌: {step.tool}")
        elif step.tool == "send_mail" and (_DRAFT.search(question) or not _SEND_VERB.search(question)):
            plan.notes.append("초안 요청이거나 보내 달라는 요청이 아니라 send_mail 을 뺌 (화면에서 직원을 골라 보냄)")
        elif step.tool == "parse_doc" and not files:
            plan.notes.append("첨부가 없어 parse_doc 을 뺌")
        elif step.tool == "save_morning_report" and not wants_report(question):
            plan.notes.append("리포트 저장 요청이 아니라 저장 단계를 뺌")
        else:
            kept.append(step)

    # 첨부: 질문이 첨부를 가리키면 parse_doc 을 넣고, 읽기는 항상 첫 단계로 둔다 (다음 단계가 원문을 쓴다)
    if files and "parse_doc" in by_name:
        reading = next((s for s in kept if s.tool == "parse_doc"), None)
        if reading is None and refers_to_attachment(question, files):
            reading = PlanStep("parse_doc", "첨부 문서에서 질문과 관련된 원문을 읽는다", "rule")
            plan.notes.append("첨부를 가리키는 질문이라 parse_doc 을 넣음")
        if reading is not None:
            kept = [reading, *(s for s in kept if s.tool != "parse_doc")]
            # 계산은 계산 도구가 한다 (2026-12-10 실측: 계획 6건 모두 첨부 읽기만 넣고 모델이 암산 → 답 검사에 막힘)
            if "calculate" in by_name and CALC_WORDS.search(question) and not any(s.tool == "calculate" for s in kept):
                kept.append(PlanStep("calculate", "첨부 원문의 숫자로 질문에 필요한 값을 계산한다", "rule"))
                plan.notes.append("첨부로 계산하는 질문이라 calculate 를 넣음")

    # 조회 규칙: 필요한 조회가 계획에 없으면 맨 앞에 넣는다 (규칙 순서대로)
    # 첨부 읽기는 첨부를 가리키는 질문에서만 사내 문서 조회를 대신한다. 사내 규정과 비교하는 질문이면 검색도 한다
    attachment_only = bool(files) and refers_to_attachment(question, files) and not _CORPORATE.search(question)
    lookups: list[PlanStep] = []
    for rule in rules:
        tool = rule.available(by_name)
        planned = {s.tool for s in [*lookups, *kept]}
        grounded = rule.grounded_tools
        if isinstance(rule, RequireSearch) and not attachment_only:
            grounded = grounded - {"parse_doc"}
        if not tool or not rule.needed(question, ""):
            continue
        replaced = set(getattr(rule, "replaces", ())) & planned  # 예: 기간 조회가 필요하면 하루치 조회를 뺀다
        if replaced:
            kept = [s for s in kept if s.tool not in replaced]
            lookups = [s for s in lookups if s.tool not in replaced]
            plan.notes.append(f"{tool} 가 필요한 질문이라 뺌: {', '.join(sorted(replaced))}")
            planned -= replaced
        if not (planned & grounded):
            lookups.append(PlanStep(tool, f"{by_name[tool].label}로 필요한 정보를 조회한다", "rule"))
            plan.notes.append(f"조회 규칙으로 넣음: {tool}")
    # 짧은 업무 질문: 계획이 비었으면 사내 문서 검색을 넣는다 (BUSINESS_WORDS 설명)
    if (not lookups and not kept and not files and "search_doc" in by_name and BUSINESS_WORDS.search(question)
            and not _COMPOSE.search(question) and not _SMALLTALK.match(question.strip())):
        lookups.append(PlanStep("search_doc", "사내 문서에서 질문과 관련된 규정을 찾는다", "rule"))
        plan.notes.append("짧은 업무 질문이라 search_doc 을 넣음")
    # 산출 규칙 (업무 설정 outputs): 조회 결과로 양식 문서를 만들어 달라는데 문서 단계가 없으면 넣는다 (예: 시장 리포트)
    planned_now = {s.tool for s in [*lookups, *kept]}
    output = domains.output_for(question, planned_now)
    if "fill_document" in by_name and output is not None and output.needs:
        replaced = set(output.replaces) & planned_now
        if replaced:
            kept = [s for s in kept if s.tool not in replaced]
            lookups = [s for s in lookups if s.tool not in replaced]
            plan.notes.append(f"{output.form} 양식 문서로 만들어 뺌: {', '.join(sorted(replaced))}")
            planned_now -= replaced
    if ("fill_document" in by_name and output is not None and output.needs and not planned_now & OUTPUT_TOOLS):
        kept.append(PlanStep("fill_document", f"조회 결과로 {output.form} 양식 문서를 만든다", "rule"))
        plan.notes.append(f"산출 규칙으로 넣음: fill_document({output.form})")
        planned_now.add("fill_document")
    # 예전 리포트 경로: 양식 문서 도구가 없고 시장 리포트 저장 도구만 있는 에이전트
    if ("save_morning_report" in by_name and "market_snapshot" in planned_now and not planned_now & OUTPUT_TOOLS
            and wants_report(question)):
        kept.append(PlanStep("save_morning_report", "조회 결과로 리포트를 저장한다", "rule"))
        plan.notes.append("리포트 요청이라 저장 단계를 넣음")

    # 메일을 보내 달라는데 계획에 메일 보내기가 없으면 넣는다 (고객 만기 안내 메일은 그 전용 도구가 맡는다)
    planned_now = {s.tool for s in [*lookups, *kept]}
    if ("send_mail" in by_name and "send_mail" not in planned_now and "메일" in question
            and _SEND_VERB.search(question) and not _DRAFT.search(question)
            and not planned_now & {"prepare_maturity_notices", "send_maturity_notice"}):
        kept.append(PlanStep("send_mail", "요청한 내용으로 메일을 써서 보낸다", "rule"))
        plan.notes.append("메일을 보내 달라는 요청이라 send_mail 을 넣음")

    # 앞 단계가 필요한 툴은 그 단계를 먼저 둔다
    ordered: list[PlanStep] = []

    def add(step: PlanStep) -> None:
        if any(s.tool == step.tool for s in ordered):
            return
        for need in REQUIRES.get(step.tool, ()):
            if need in by_name:
                found = next((s for s in [*lookups, *kept] if s.tool == need), None)
                add(found or PlanStep(need, f"{by_name[need].label} 결과가 다음 단계에 필요하다", "requires"))
        ordered.append(step)

    for step in [*lookups, *kept]:
        add(step)
    ordered.sort(key=lambda s: s.tool != "parse_doc")  # 첨부 읽기가 맨 앞 (나머지 순서는 그대로)
    planned = {s.tool for s in ordered}
    follow = confirm_follow_up(question, by_name, history)
    if follow is not None:
        # 목록을 본 뒤의 "보내 줘·홍*동에게만 보내 줘": 목록을 같은 조건으로 다시 확인하고 바로 보낸다.
        # 앞 대화에 목록이 없으면 보내지 않는다 (예: harness/steps.py bind_send_maturity_notice).
        # (2026-11-25 실측: "홍*동 고객에게만 보내 줘"에 플래너가 발송 단계를 넣지 않아, 모델이 "자동 발송"이라고만 답함)
        prepare, send = follow
        ordered = [s for s in ordered if s.tool not in CONFIRM_FIRST and s.tool not in CONFIRM_FIRST.values()]
        ordered += [PlanStep(prepare, "직원이 본 목록을 같은 조건으로 다시 확인한다", "rule"),
                    PlanStep(send, "확인한 대상에게 보낸다", "rule")]
        plan.notes.append("목록을 본 뒤의 발송 요청이라 준비 → 발송 단계를 넣음")
    else:
        for send, prepare in CONFIRM_FIRST.items():
            if send in planned and prepare in planned:
                ordered = [s for s in ordered if s.tool != send]
                plan.notes.append(f"{prepare} 결과를 직원이 확인한 뒤에 보내도록 {send} 를 뺌")
    if len(ordered) > limit:
        plan.notes.append(f"단계가 {len(ordered)}개라 {limit}개까지만 씀")
    plan.steps = ordered[:limit]
    return plan


def require_regulation_steps(plan: Plan, specs: dict[str, ToolSpec]) -> None:
    """규정 모드: 사내 문서 검색이 계획에 있어야 하고, 원문 열람 툴이 있으면 검색 바로 뒤에 둔다."""
    if "search_doc" not in plan.tools:
        plan.steps.insert(0, PlanStep("search_doc", "사내 문서에서 관련 규정을 찾는다", "rule"))
        plan.notes.append("규정 질문이라 search_doc 을 넣음")
    if "get_doc_chunk" in specs:
        plan.steps = [s for s in plan.steps if s.tool != "get_doc_chunk"]
        at = next(i for i, s in enumerate(plan.steps) if s.tool == "search_doc") + 1
        plan.steps.insert(at, PlanStep("get_doc_chunk", "찾은 규정의 원문을 읽는다", "rule"))
