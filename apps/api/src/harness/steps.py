"""계획의 단계마다 붙는 툴별 처리 (harness/plan_runner.py 가 부른다).

툴마다 두 가지를 정할 수 있다.
  bind(ctx)          단계를 실행하기 전. 인자를 코드가 정할 수 있으면 정한다 (LLM 호출 없이).
                     - Args(dict)   이 인자로 바로 실행
                     - Finish(text) 실행하지 않고 이 문구로 끝냄 (예: 기준일을 모름 → 되묻기)
                     - None         LLM 에게 이 툴 하나만 주고 인자를 정하게 한다
  after(ctx, ok, content)  단계를 실행한 뒤.
                     - Finish(text) 이 문구로 끝냄 (예: 저장한 리포트 본문을 그대로 보여 줌)
                     - Args(dict)   같은 툴을 이 인자로 한 번 더 실행 (예: 문서 검색 0건 → 검색어를 바꿔 재검색)
                     - None         다음 단계로
규칙이 없는 툴은 LLM 이 인자를 정하고, 결과는 마지막 답 쓰기에서 LLM 이 읽는다.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from contracts.harness import LLMClient, Message, ToolSpec
from harness.attachment_grounding import extractive_reply, parse_record, pick_files, read_call
from harness.domains import Unclear, extract_args, lookup_for, output_for
from harness.grounding import RequireSearch, last_prepare_args
from harness.bundle_text import bundle_markdown, is_bundle
from harness.market_grounding import snapshot_view, template_query
from harness.regulation import UNAVAILABLE, Evidence, candidates, read_evidence

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Args:
    arguments: dict[str, Any]


@dataclass(frozen=True)
class Calls:
    """같은 툴을 여러 번 (예: 첨부 파일마다 한 번씩)."""

    arguments: list[dict[str, Any]]


@dataclass(frozen=True)
class Finish:
    text: str


@dataclass(frozen=True)
class Skip:
    """이 단계를 실행하지 않고 다음으로. note 는 최종 답 끝에 붙는다 (왜 안 했는지)."""

    note: str


@dataclass
class StepContext:
    question: str
    llm: LLMClient
    specs: dict[str, ToolSpec]
    later: list[str]  # 이번 단계 뒤에 남은 툴 이름
    results: dict[str, Any] = field(default_factory=dict)  # 툴 이름 → 마지막 성공 결과 (JSON 이면 dict)
    tried_queries: set[str] = field(default_factory=set)
    retried: set[str] = field(default_factory=set)  # 한 번 더 실행한 툴 (run 당 한 번)
    llm_calls: int = 0  # 단계 처리 중 쓴 LLM 호출 (요약 등)
    llm_budget: int = 0  # 단계 처리에 더 쓸 수 있는 LLM 호출 수
    files: list[dict] = field(default_factory=list)  # 대화에 연결된 첨부 (서버 확인, file_id·filename·new)
    reading: list[dict] = field(default_factory=list)  # 이번에 읽는 첨부
    records: list[dict] = field(default_factory=list)  # 읽은 첨부 원문 (parse_record)
    read_args: dict[str, dict] = field(default_factory=dict)  # file_id → 마지막으로 읽은 인자 (이어 읽기용)
    # 규정 모드 (harness/regulation.py): 검색 후보를 점수·주제로 거르고, 원문을 읽어 인용만 답한다
    regulation: bool = False
    min_score: float = 0.0  # 규정 모드 검색 점수 하한 (harness/regulation.py MIN_SCORE, 기본 0 = 거르지 않음)
    candidates: list[dict] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)
    search_queries: list[str] = field(default_factory=list)  # 이어지는 질문: [앞 대화를 반영한 질문, 원문] 순서로 찾는다
    # 메일 보내기: 받는 사람 목록 조회 함수 (harness 가 principal 을 묶어 넘김), 코드가 고정하는 인자, LLM 에게 줄 안내
    recipients: Any = None
    forced: dict[str, dict] = field(default_factory=dict)  # 툴 → LLM 인자 위에 덮어쓸 값
    hints: dict[str, str] = field(default_factory=dict)  # 툴 → 단계 안내에 덧붙일 말
    fallback: dict[str, dict] = field(default_factory=dict)  # 툴 → LLM 이 인자를 못 정했을 때 그대로 쓸 인자
    history: list[Message] = field(default_factory=list)  # 이번 질문 전까지의 대화 (지난 툴 호출 포함)


def load(content: str) -> Any:
    try:
        return json.loads(content)
    except (ValueError, TypeError):
        return content


def _error(content: str) -> str:
    return content.removeprefix("error: ")


# ── 사내 문서 (규정 안내) ─────────────────────────────────────

_DOC_RULE = RequireSearch()


def _hit_count(data: Any) -> int:
    """문서 검색 결과의 건수. 모양을 모르면 1 (0건으로 잘못 보지 않게)."""
    matches = data.get("matches") if isinstance(data, dict) else None
    return len(matches) if isinstance(matches, list) else 1


async def bind_search_doc(ctx: StepContext):
    if ctx.regulation:  # 규정 모드: 질문 원문으로 먼저 찾는다 (이어지는 질문이면 앞 대화를 반영한 질문으로. 없으면 한 번 더)
        query = ctx.search_queries[0] if ctx.search_queries else ctx.question.strip()
        return Args({_DOC_RULE.query_arg: query[:2000]})
    return None  # 검색어는 LLM 이 정한다. 못 정하면 plan_runner 가 규칙의 인자(질문 핵심 단어)를 쓴다


def _after_regulation_search(ctx: StepContext, ok: bool, content: str):
    if not ok:
        return Finish("문서 검색을 완료하지 못해 규정의 근거를 확인할 수 없습니다. 잠시 뒤 다시 시도해 주세요.")
    ctx.candidates = candidates(content, ctx.question, ctx.min_score)
    if not ctx.candidates:
        # 한 번 더: 이어지는 질문이면 아직 안 쓴 검색어(질문 원문), 아니면 질문의 핵심 단어
        retry = next(({_DOC_RULE.query_arg: q[:2000]} for q in ctx.search_queries if q[:2000] not in ctx.tried_queries),
                     None) or _DOC_RULE.arguments(ctx.question)
        if "search_doc" not in ctx.retried and retry[_DOC_RULE.query_arg] not in ctx.tried_queries:
            ctx.retried.add("search_doc")
            return Args(retry)
        return Finish(UNAVAILABLE)
    if "get_doc_chunk" not in ctx.specs:  # 원문 열람 툴이 없으면 잘리지 않은 미리보기만 근거로
        ctx.evidence = [Evidence(m["chunk_id"], m["title"], str(m.get("location") or ""), m["preview"])
                        for m in ctx.candidates if m.get("is_truncated") is False]
    return None


def after_search_doc(ctx: StepContext, ok: bool, content: str, arguments: dict):
    ctx.tried_queries.add(str(arguments.get(_DOC_RULE.query_arg, "")))
    if ctx.regulation:
        return _after_regulation_search(ctx, ok, content)
    if not ok or _hit_count(load(content)):
        return None
    if "search_doc" not in ctx.retried:  # 0건이면 검색어를 바꿔 한 번 더 (결정 사항 1번)
        retry = _DOC_RULE.retry_arguments(ctx.question, ctx.tried_queries)
        if retry:
            ctx.retried.add("search_doc")
            return Args(retry)
    if "get_doc_chunk" in ctx.later:
        return None
    return Finish(_DOC_RULE.unavailable)


async def bind_get_doc_chunk(ctx: StepContext):
    if not ctx.regulation:
        return None  # 어떤 문단을 열지는 LLM 이 검색 결과를 보고 정한다
    if not ctx.candidates:
        return Finish(UNAVAILABLE)
    return Calls([{"chunk_id": m["chunk_id"]} for m in ctx.candidates])


def after_get_doc_chunk(ctx: StepContext, ok: bool, content: str, arguments: dict):
    if ctx.regulation and ok:
        match = next((m for m in ctx.candidates if m["chunk_id"] == arguments.get("chunk_id")), None)
        record = read_evidence(content, match) if match else None
        if record:
            ctx.evidence.append(record)
    return None


# ── 메일 보내기 ─────────────────────────────────────────────

MAIL_PICK = "답변 아래 '메일로 보내기'에서 받는 사람을 골라 보낼 수 있습니다."


async def bind_send_mail(ctx: StepContext):
    """받는 사람은 코드가 정한다: 요청에 이름·사번·이메일이 적힌 직원만, 서버의 직원 목록에서.
    제목·본문은 LLM 이 쓴다 (단계 LLM 호출). 승인 카드에서 직원이 받는 사람·제목·본문을 확인한 뒤 보내진다."""
    from services.mail_recipients import named_recipients

    if ctx.recipients is None:
        return Skip("메일 받는 사람 목록을 확인할 수 없어 보내지 않았습니다. " + MAIL_PICK)
    try:
        directory = await ctx.recipients()
    except Exception:
        log.warning("메일 받는 사람 목록 조회 실패", exc_info=True)
        return Skip("메일 받는 사람 목록을 읽지 못해 보내지 않았습니다. Gmail 연결을 확인해 주세요.")
    found, ambiguous = named_recipients(ctx.question, directory)
    if ambiguous:
        return Skip(f"'{ambiguous[0]}' 이름의 직원이 여러 명이라 보내지 않았습니다. " + MAIL_PICK)
    if not found:
        return Skip("요청에서 받는 사람을 찾지 못해 보내지 않았습니다. " + MAIL_PICK)
    ctx.forced["send_mail"] = {"to": [p["email"] for p in found], "cc": []}
    ctx.hints["send_mail"] = ("받는 사람(" + ", ".join(p["name"] for p in found) + ")은 서버가 넣는다. "
                              "제목과 본문만 직원 요청에 맞게 쓴다. 확인하지 않은 사실·숫자는 넣지 않는다.")
    ctx.results["mail_recipients"] = found
    return None


def after_send_mail(ctx: StepContext, ok: bool, content: str, arguments: dict):
    if ctx.later:
        return None
    names = ", ".join(p["name"] for p in ctx.results.get("mail_recipients", [])) or ", ".join(arguments.get("to", []))
    subject = arguments.get("subject", "")
    data = load(content) if ok else None
    status = data.get("status") if isinstance(data, dict) else None
    if status == "sent":
        return Finish(f"{names}에게 메일을 보냈습니다. (제목: {subject})")
    if status == "simulated":
        return Finish(f"시험 발송 모드라 실제 메일은 발송되지 않았습니다. (받는 사람: {names}, 제목: {subject})")
    return Finish("발송 성공을 확인하지 못했습니다. 자동으로 다시 보내지 않았으니 보낸편지함을 확인해 주세요.")


# ── 첨부 문서 ───────────────────────────────────────────────

READ_FAILED = "첨부 문서를 읽는 과정에서 오류가 발생했습니다. 아래 도구 실행 결과를 확인해 주세요. 문서에 내용이 없다는 뜻은 아닙니다."


async def bind_parse_doc(ctx: StepContext):
    """읽을 파일과 인자는 서버가 정한다. LLM 이 file_id 를 지어내거나 다른 사람 파일을 고를 수 없다."""
    ctx.reading = pick_files(ctx.question, ctx.files)
    if not ctx.reading:
        return Finish("이 대화에 연결된 첨부 파일이 없습니다. 읽을 파일을 첨부해 주세요.")
    return Calls([read_call(f, ctx.question).arguments for f in ctx.reading])


def after_parse_doc(ctx: StepContext, ok: bool, content: str, arguments: dict):
    file = next((f for f in ctx.reading if f["file_id"] == arguments.get("file_id")), None)
    record = parse_record(content, file["filename"]) if ok and file else None
    if record is None:
        return Finish(READ_FAILED)
    retry_key = "parse_doc:" + file["file_id"]
    if not record["text"].strip() and arguments.get("query") and retry_key not in ctx.retried:
        # 질문 낱말과 맞는 문단이 없으면 (예: "결산 어때?") 검색어 없이 앞에서부터 다시 읽는다 (2026-12-10)
        ctx.retried.add(retry_key)
        return Args({**arguments, "query": ""})
    ctx.records.append(record)
    ctx.read_args[file["file_id"]] = dict(arguments)
    if len(ctx.records) == len(ctx.reading) and not any(r["text"].strip() for r in ctx.records):
        return Finish(extractive_reply(ctx.records))  # 질문과 맞는 문단이 없음
    return None


# ── 계산 ─────────────────────────────────────────────────

CALC_HINT = ("식은 숫자와 + - * / ( ) 만 쓰고, 숫자는 앞 단계 도구 결과(첨부 원문)에 있는 값을 쉼표 없이 그대로 쓴다. "
             "질문에 필요한 계산을 expressions 에 한 번에 모두 넣는다. 증감률은 (나중 값 - 이전 값) / 이전 값 * 100 으로 쓴다.")
CALC_CONSTANTS = frozenset({"1", "100"})  # 원문에 없어도 식에 쓸 수 있는 수 (비율·백분율)


async def bind_calculate(ctx: StepContext):
    ctx.hints["calculate"] = CALC_HINT
    return None  # 식은 LLM 이 쓴다. 쓴 식의 숫자는 실행 전에 check_calculate 가 원문과 대조한다


def check_calculate(arguments: dict, sources: list[str]) -> tuple[dict | None, list[str]]:
    """식에 쓴 숫자가 근거(이번 run 의 도구 결과·직원 질문)에 있는 식만 남긴다. (남긴 인자 또는 None, 뺀 식들).
    모델이 원문에 없는 숫자를 지어내 계산하면 결과가 근거처럼 보이게 되므로 실행 전에 막는다."""
    from tools.calculate import CalcError, numbers
    from tools.number_check import numbers_in

    allowed = set(CALC_CONSTANTS)
    for source in sources:
        allowed |= numbers_in(source)
    items = arguments.get("expressions")
    items = [items] if isinstance(items, dict) else items if isinstance(items, list) else []
    kept, dropped = [], []
    for item in items:
        expression = item.get("expression") if isinstance(item, dict) else None
        try:
            used = {next(iter(numbers_in(format(n, "f"))), "0") for n in numbers(expression)} if isinstance(expression, str) else None
        except CalcError:
            used = set()  # 식 오류는 도구가 알려 준다
        if used is None or not used <= allowed:
            dropped.append(str(expression))
        else:
            kept.append(item)
    return ({**arguments, "expressions": kept} if kept else None), dropped


# ── 금리·환율 리포트 ──────────────────────────────────────────

async def bind_search_report_templates(ctx: StepContext):
    return Args({"query": template_query(ctx.question)})


def after_search_report_templates(ctx: StepContext, ok: bool, content: str, arguments: dict):
    if not ok:
        return Finish("보고서 양식을 검색하지 못했습니다. " + _error(content))
    data = load(content)
    matches = data.get("matches", []) if isinstance(data, dict) else []
    if "get_report_template" not in ctx.later:  # 양식 목록만 물었다
        return Finish(data.get("markdown", "")) if not ctx.later else None
    if not matches:
        return Finish(data.get("markdown", "") + "\n\n사용할 양식이 없어 보고서를 저장하지 않았습니다.")
    if len(matches) > 1 and matches[0]["score"] == matches[1]["score"]:
        return Finish(data.get("markdown", "") + "\n\n어느 양식을 사용할지 양식 이름을 알려 주세요.")
    return None


async def bind_get_report_template(ctx: StepContext):
    found = ctx.results.get("search_report_templates")
    matches = found.get("matches", []) if isinstance(found, dict) else []
    if not matches:
        return Finish("보고서 양식을 먼저 찾지 못해 리포트를 만들지 않았습니다.")
    return Args({"template_id": matches[0]["template_id"], "expected_hash": matches[0]["template_hash"]})


def after_get_report_template(ctx: StepContext, ok: bool, content: str, arguments: dict):
    return None if ok else Finish("선택한 보고서 양식을 읽지 못했습니다. " + _error(content))


async def bind_save_morning_report(ctx: StepContext):
    data = ctx.results.get("market_snapshot")
    if not isinstance(data, dict):
        return Finish("금리·환율을 조회하지 못해 리포트를 저장하지 않았습니다.")
    selection = ctx.results.get("get_report_template")
    selection = selection if isinstance(selection, dict) else None
    summary = ""
    if not re.search(r"표만|요약\s*없이", ctx.question) and ctx.llm_budget > 0:
        summary, used = await market_summary(ctx.llm, data, selection, max_calls=ctx.llm_budget)
        ctx.llm_calls += used
    args = {"snapshot_id": data["snapshot_id"], "summary": summary}
    if selection:
        args["template_selection_id"] = selection["template_selection_id"]
    return Args(args)


def after_save_morning_report(ctx: StepContext, ok: bool, content: str, arguments: dict):
    if not ok:
        data = ctx.results.get("market_snapshot") or {}
        return Finish(data.get("markdown", "") + "\n\n리포트 저장 성공을 확인하지 못했습니다. " + _error(content))
    saved = load(content)
    return Finish(saved.get("text", saved.get("markdown", ""))) if isinstance(saved, dict) else None


# ── 고객 만기 안내 (UC-05) ────────────────────────────────────
# 1) 처음 요청: 안내문을 준비하고 보낼 목록을 코드가 보여 준다 (모델이 쓰면 직원을 "고객님"이라 부르는 등 틀렸다, 2026-11-25).
# 2) 목록을 본 뒤 "보내 줘": 지난 턴과 같은 조건으로 다시 준비하고(그사이 보낸 건은 빠진다), 고른 고객에게만 보낸다.
#    한 통마다 승인 카드를 거친다 (permission/customer_mail.py). 앞 턴에 목록이 없으면 보내지 않는다.

_EXCLUDE = re.compile(r"빼고|제외")


async def bind_prepare_maturity_notices(ctx: StepContext) -> Args | None:
    if "send_maturity_notice" in ctx.later:
        previous = last_prepare_args(ctx.history)
        if previous is not None:
            return Args(previous)
    return None


def _picked_notices(question: str, notices: list[dict]) -> list[dict]:
    """질문에 고객 이름(가린 이름 그대로, 예: 홍*동)이 있으면 그 고객만, '빼고'면 그 고객을 빼고. 이름이 없으면 전부."""
    text = re.sub(r"\s+", "", question)
    named = [n for n in notices if isinstance(n.get("customer"), str) and re.sub(r"\s+", "", n["customer"]) in text]
    if not named:
        return notices
    if _EXCLUDE.search(question):
        return [n for n in notices if n not in named]
    return named


async def bind_send_maturity_notice(ctx: StepContext) -> Calls | Finish:
    if last_prepare_args(ctx.history) is None:
        return Finish("보낼 안내 목록을 먼저 확인해야 합니다. '7일 이내 만기 고객에게 안내 메일 보내 줘'처럼 요청하면 "
                      "보낼 고객 목록을 보여 드립니다.")
    data = ctx.results.get("prepare_maturity_notices")
    notices = [n for n in (data.get("notices") or []) if isinstance(n, dict) and n.get("loan_id")] if isinstance(data, dict) else []
    picked = _picked_notices(ctx.question, notices)
    if not picked:
        return Finish("보낼 안내 메일이 없습니다. 이미 보낸 고객에게는 다시 보내지 않습니다.")
    return Calls([{"loan_id": n["loan_id"]} for n in picked])


def _product(notice: dict) -> str:
    found = re.search(r"\]\s*(.+?)\s*만기일 안내", str(notice.get("subject", "")))
    return found.group(1) if found else ""


def notice_list_text(data: dict) -> str:
    """준비한 안내문 목록을 직원에게 보여 줄 글 (모델 없이)."""
    notices, already, skipped = data.get("notices") or [], data.get("already") or [], data.get("skipped") or []
    days = data.get("days")
    if not notices:
        lines = [f"{days}일 이내 만기 고객 중 지금 보낼 안내 메일이 없습니다." if days else "지금 보낼 안내 메일이 없습니다."]
    else:
        lines = [f"{days}일 이내 만기 고객 {len(notices)}명에게 보낼 안내 메일을 준비했습니다. 아직 보내지 않았습니다.", "",
                 "**보낼 고객**"]
        lines += [f"- {n.get('customer')} · {_product(n)} · 만기 {n.get('maturity_date')}".replace(" ·  · ", " · ") for n in notices]
    if already:
        lines += ["", "**이미 보낸 고객** (다시 보내지 않습니다)"]
        lines += [f"- {a.get('customer')} · 만기 {a.get('maturity_date')} · {a.get('status')} {a.get('at', '')}".rstrip() for a in already]
    if skipped:
        lines += ["", "**보내지 못하는 고객**"]
        lines += [f"- {s.get('customer')} · 만기 {s.get('maturity_date')} · {s.get('reason')}" for s in skipped]
    if notices:
        lines += ["", "이대로 보낼까요? 일부만 보내려면 '홍*동에게만 보내 줘'처럼 고객 이름을 적어 주세요. "
                      "보내기 전에 한 통마다 받는 사람·제목·본문을 보여 주는 승인 카드가 뜹니다."]
    return "\n".join(lines)


def after_prepare_maturity_notices(ctx: StepContext, ok: bool, content: str, arguments: dict) -> Finish | None:
    if not ok or "send_maturity_notice" in ctx.later:
        return None
    data = load(content)
    return Finish(notice_list_text(data)) if isinstance(data, dict) else None


# ── 업무 설정의 조회 (config/domains, harness/domains.py) ─────────────
# 인자는 질문에서 코드로 뽑는다 (날짜·기간·항목). 정할 수 없으면 되묻는다. 결과는 마지막 답 쓰기에서 LLM 이 읽고,
# 답의 숫자는 조회 결과와 대조한다 (harness/answer_check.py).


def bind_lookup(tool: str):
    rule = lookup_for(tool)

    async def bind(ctx: StepContext):
        found = rule.bound(ctx.question)
        if isinstance(found, Unclear):
            return Finish(rule.clarify)
        return Args(found) if rule.args else None
    return bind


def after_lookup(tool: str):
    rule = lookup_for(tool)

    def after(ctx: StepContext, ok: bool, content: str, arguments: dict):
        return None if ok else Finish(rule.unavailable + "\n\n" + _error(content))
    return after


# ── 양식 문서 (fill_document) ────────────────────────────────
# 업무 설정의 outputs 가 양식을 정한다. 조회 결과(데이터 묶음)가 필요한 양식이면 그 bundle_id 를 코드가 넘긴다
# (숫자·표는 모델이 넘기지 않는다). 모델은 양식의 문장 칸(fields)만 쓴다.

FILL_HINT = ("양식·데이터는 서버가 정했습니다. fields 에 양식의 문장 칸만 쓰세요. 숫자는 조회 결과에 있는 값만 그대로 쓰고, "
             "전망·원인 추측은 쓰지 않습니다.")


async def bind_fill_document(ctx: StepContext):
    output = output_for(ctx.question, set(ctx.results))
    if output is None:
        return None  # 어떤 양식인지 LLM 이 정한다
    forced: dict = {"form_id": output.form}
    params = extract_args(ctx.question, output.params)
    if isinstance(params, Unclear):
        return Finish("문서에 넣을 기간·날짜를 질문에서 정하지 못했습니다. 날짜나 기간을 알려 주세요.")
    if params:
        forced["params"] = params
    if output.needs:
        data = ctx.results.get(output.needs)
        bundle_id = data.get("bundle_id") if isinstance(data, dict) else None
        if not bundle_id:
            return Finish("조회 결과를 보관하지 못해 문서를 만들지 않았습니다. 잠시 뒤 다시 요청해 주세요.")
        forced["bundle_id"] = bundle_id
    ctx.forced["fill_document"] = forced
    ctx.fallback["fill_document"] = forced
    ctx.hints["fill_document"] = FILL_HINT + f" (양식 {output.form})"
    return None


def bind_for(tool: str):
    if tool in BIND:
        return BIND[tool]
    return bind_lookup(tool) if lookup_for(tool) is not None else None


def after_for(tool: str):
    if tool in AFTER:
        return AFTER[tool]
    return after_lookup(tool) if lookup_for(tool) is not None else None


BIND = {
    "fill_document": bind_fill_document,
    "prepare_maturity_notices": bind_prepare_maturity_notices,
    "send_maturity_notice": bind_send_maturity_notice,
    "send_mail": bind_send_mail,
    "get_doc_chunk": bind_get_doc_chunk,
    "parse_doc": bind_parse_doc,
    "calculate": bind_calculate,
    "search_doc": bind_search_doc,
    "search_report_templates": bind_search_report_templates,
    "get_report_template": bind_get_report_template,
    "save_morning_report": bind_save_morning_report,
}
AFTER = {
    "prepare_maturity_notices": after_prepare_maturity_notices,
    "send_mail": after_send_mail,
    "get_doc_chunk": after_get_doc_chunk,
    "parse_doc": after_parse_doc,
    "search_doc": after_search_doc,
    "search_report_templates": after_search_report_templates,
    "get_report_template": after_get_report_template,
    "save_morning_report": after_save_morning_report,
}


# ── 시장 리포트 요약 (플래너·기존 흐름 공용) ────────────────────

SUMMARY_PROMPT = (
    "은행 직원용 시장 리포트의 요약만 한국어 3문장 이내의 평문으로 작성한다. 양식 목차는 다룰 범위를 알려 주는 참고일 뿐이니 "
    "목차의 제목·항목 이름(예: '주요 환율:')을 쓰지 말고, 제목·목록·굵은 글씨 없이 문장만 쓴다. 선택한 양식의 목적과 항목 범위만 "
    "다루고 양식 전체를 다시 쓰지 않는다. 표의 수치와 단위를 그대로 쓰고 전망·원인 추측·투자 권유를 쓰지 않는다. 기록 재생이면 "
    "실시간이라고 하지 않는다. 실제 기준일이 요청일보다 과거이면 관측일 이후에도 변동이 없었다고 단정하지 않는다."
)


async def market_summary(llm: LLMClient, data: dict, selection: dict | None, *, max_calls: int = 2) -> tuple[str, int]:
    """시장 조회 결과로 3문장 요약을 쓴다. (요약, LLM 호출 수). 검사에 걸리면 한 번 다시 쓰고, 그래도 걸리는 문장은 뺀다."""
    calls = 0
    try:
        if is_bundle(data):  # 시장 조회 결과가 데이터 묶음이면 예전 모양으로 본다 (요약 검사가 그 모양을 읽는다)
            data = {**snapshot_view(data), "markdown": bundle_markdown(data)}
        body = data["markdown"]
        outline = ""
        if selection:
            template = selection["template"]
            used = template["bindings"]
            values = {key: data[key] for key in ("base_date", "mode")}
            if "fx_table" in used or "data_quality" in used:
                values["fx"] = data["fx"]
            if "rates" in used or "data_quality" in used:
                values["rates"] = data["rates"]
            # 전체 양식은 서버가 보관/렌더링한다. 요약 모델에는 짧은 목차·작성 규칙만 줘 긴 양식도 자르지 않는다.
            outline = "\n".join(s["text"] for s in template["sections"] if s["type"] == "heading")[:600]
            body = ("사용할 양식:\n" + template["name"] + "\n" + template["description"][:400]
                    + "\n요약 작성 조건:\n" + template.get("summary_instructions", "")
                    + "\n양식 목차:\n" + outline + "\n확인한 수치:\n" + json.dumps(values, ensure_ascii=False))
        prompt = [Message("system", SUMMARY_PROMPT), Message("user", body)]
        reply = (await llm.chat(prompt, [])).message
        calls = 1
        problem = summary_problem(plain_summary(reply.content, outline), data)
        if problem and max_calls > 1:  # 저장 전에 같은 검사를 해 보고, 걸리면 이유를 알려 주고 한 번만 다시 쓰게 한다
            reply = (await llm.chat([*prompt, Message("assistant", reply.content), Message("user", problem)], [])).message
            calls = 2
        summary = plain_summary(reply.content, outline) if len(reply.content) <= 2000 else ""
        if summary and summary_problem(summary, data):
            # 다시 써도 걸리면 걸리는 문장만 빼고, 남은 문장이 검사를 통과할 때만 쓴다
            kept = " ".join(p for p in re.split(r"(?<=[.!?다])\s+", summary) if p and not summary_problem(p, data))
            summary = kept if kept and not summary_problem(kept, data) else summary
        return summary, calls
    except Exception:
        # 시장 수치/표는 모델 없이도 확인 가능하다. 연결 실패 시 지어낸 요약을 사용하지 않는다.
        log.warning("시장 요약 생성 실패, 요약 없이 저장")
        return "", max(calls, 1)


def plain_summary(text: str, outline: str) -> str:
    """요약에서 양식 항목 이름 머리("한눈에 보는 요약:", "**주요 환율**:")와 마크다운 기호를 뗀다 (문장만 남김)."""
    headings = {re.sub(r"^\s*(?:#+\s*)?(?:\d+[.)]\s*)?", "", line).strip() for line in outline.splitlines()} - {""}
    headings |= {"요약", "핵심 요약", "한눈에 보는 요약"}  # 수치 이름(기준금리 등)은 문장의 주어라 남긴다
    text = re.sub(r"[*#`>]+", "", text)
    for heading in sorted(headings, key=len, reverse=True):
        text = re.sub(rf"(?m)(^|(?<=[\s.]))(?:\d+[.)]\s*)?{re.escape(heading)}\s*[:：]\s*", r"\1", text)
    text = re.sub(r"(?m)^\s*[-•]\s*", "", text)
    return re.sub(r"\s*\n\s*", " ", text).strip()


def summary_problem(summary: str, snapshot: dict) -> str:
    """시장 리포트 저장 때와 같은 요약 검사 (market_mcp.service.check_summary). 통과하면 빈 문자열."""
    try:
        from market_mcp.service import check_summary

        check = check_summary(summary, snapshot)
    except Exception:
        return ""
    if check.get("passed"):
        return ""
    reasons = [*(f"표에 없는 숫자 {n}" for n in check.get("numbers_not_in_table", [])), *check.get("forbidden_words", [])]
    return ("방금 요약은 검사를 통과하지 못했다: " + ", ".join(reasons or ["3문장 초과"]) +
            ". 표에 있는 수치만 쓰고, 관측하지 않은 기간의 변동 여부를 단정하지 말고, 3문장 이내 평문으로 다시 써라.")
