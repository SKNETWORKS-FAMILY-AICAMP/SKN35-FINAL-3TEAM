"""업무 설정(config/domains) · 데이터 묶음(contracts/data.py) · 공통 인자 뽑기 (조회 → 가공 → 산출 모듈)."""

from __future__ import annotations

import json
from datetime import date

import pytest

from contracts.harness import ToolResult, ToolSpec
from contracts.permission import ToolCall
from harness import extract
from harness.domains import Unclear, load_domains
from harness.planner import Plan, PlanStep, check_plan
from harness.grounding import DEFAULT_RULES
from services.bundles import BundleRecordingTool, RecordBundleStore, check_bundle
from services.documents import DocumentStore, load_forms
from tests.tools.test_market_tools import KIM, PARK, bridge, call, market_db, market_tools, service  # noqa: F401
from tools.fill_document import FillDocumentTool

DAY = date(2026, 12, 10)  # 목요일


@pytest.mark.parametrize("question,expected", [
    ("2026-12-01 환율", "2026-12-01"),
    ("12월 5일 금리", "2026-12-05"),
    ("12월 25일 환율", "2025-12-25"),  # 올해로 치면 미래 → 작년
    ("어제 환율", "2026-12-09"),
    ("환율 알려줘", None),
])
def test_one_date(question, expected):
    assert extract.one_date(question, DAY) == expected


def test_unclear_dates_are_asked_not_guessed():
    assert isinstance(extract.one_date("2월 30일 환율", DAY), Unclear)
    assert isinstance(extract.one_date("지난 월요일 환율", DAY), Unclear)


@pytest.mark.parametrize("question,expected", [
    ("최근 2주 달러 추이", ("2026-11-26", "2026-12-10")),
    ("지난주 엔화", ("2026-11-30", "2026-12-06")),
    ("이번 달 유로", ("2026-12-01", "2026-12-10")),
    ("지난달 환율", ("2026-11-01", "2026-11-30")),
    ("11월 1일부터 11월 20일까지 환율", ("2026-11-01", "2026-11-20")),
    ("12월 1일부터 달러", ("2026-12-01", "2026-12-10")),
    ("환율 추이", None),
])
def test_period(question, expected):
    assert extract.period(question, DAY) == expected


def test_period_default_and_limit():
    assert extract.period("환율 추이", DAY, default_days=30) == ("2026-11-10", "2026-12-10")
    assert extract.period("2024-01-01부터 환율", DAY, max_days=400)[0] == "2025-11-05"


def test_choice_prefers_specific_items_over_group_words():
    options = [{"match": "달러", "keys": ["USD"]}, {"match": "엔화", "keys": ["JPY"]},
               {"match": "환율", "keys": ["USD", "JPY", "EUR"], "group": True}, {"match": "금리", "keys": ["RATE"], "group": True}]
    assert extract.choice("달러 환율", options) == ["USD"]
    assert extract.choice("달러랑 엔화", options) == ["USD", "JPY"]
    assert extract.choice("금리·환율", options) == ["USD", "JPY", "EUR", "RATE"]
    assert extract.choice("시장 동향", options) is None


def test_domain_files_load_and_rules_are_config_driven():
    tools = {rule.tool for rule in DEFAULT_RULES}
    assert {"search_doc", "fill_document", "loans_maturing", "prepare_maturity_notices", "market_snapshot",
            "market_history"} <= tools


def test_new_domain_is_just_a_yaml_file(tmp_path):
    (tmp_path / "stock.yaml").write_text("""
id: stock
name: 재고
hints: ["- 재고·입고·출고를 물으면 재고 조회 단계를 넣는다."]
lookups:
  - tool: inventory_snapshot
    when: ["재고|입고|출고"]
    args:
      as_of: date
      sites: {choice: [{match: "평택", keys: [PT]}, {match: "구미", keys: [GM]}]}
outputs:
  - form: stock-daily
    needs: inventory_snapshot
    when: ["보고서|리포트", "만들|작성"]
""", encoding="utf-8")
    domain, = load_domains(tmp_path)
    rule = domain.lookups[0]
    assert rule.needed("평택 공장 재고 얼마야?") and rule.bound("2026-12-09 평택 재고") == {"as_of": "2026-12-09", "sites": ["PT"]}
    assert [line for line in domain.hints] == ["- 재고·입고·출고를 물으면 재고 조회 단계를 넣는다."]
    assert not rule.needed("재고 관리 규정 알려줘")  # 규정 질문은 문서 검색이 맡는다
    plan = check_plan(Plan([]), "평택 재고 보고서 만들어줘",
                      [ToolSpec("inventory_snapshot", "x", effect="read"), ToolSpec("fill_document", "x", effect="write")],
                      (rule,), limit=6)
    assert plan.tools == ["inventory_snapshot"]  # 조회 규칙이 넣음 (산출 규칙은 설치된 config/domains 를 본다)


def test_history_replaces_snapshot_and_report_uses_the_form():
    specs = [ToolSpec(n, n, effect="read") for n in ("market_snapshot", "market_history")] + [
        ToolSpec("fill_document", "x", effect="write")]
    plan = check_plan(Plan([PlanStep("market_snapshot")]), "이번 달 달러 추이 알려줘", specs, DEFAULT_RULES, limit=6)
    assert plan.tools == ["market_history"]
    report = check_plan(Plan([PlanStep("market_snapshot")]), "오늘 금리·환율 리포트 만들어줘", specs, DEFAULT_RULES, limit=6)
    assert report.tools == ["market_snapshot", "fill_document"]
    only = check_plan(Plan([PlanStep("market_snapshot")]), "리포트 말고 환율만 알려줘", specs, DEFAULT_RULES, limit=6)
    assert only.tools == ["market_snapshot"]


BUNDLE = {"kind": "data_bundle", "domain": "test", "source": "시험 DB", "as_of": "2026-12-09",
          "items": [{"key": "A", "label": "에이", "value": 10.5, "unit": "원", "change": 0.5}], "tables": {}, "notes": []}


def test_bundle_format_check():
    assert check_bundle(BUNDLE) == []
    assert check_bundle({**BUNDLE, "items": [{"key": "A", "change": "많이"}]}) == ["items[A].change 는 숫자여야 합니다"]
    assert check_bundle({"kind": "other"})


class Lookup:
    spec = ToolSpec("lookup", "x", effect="read")

    def __init__(self, payload):
        self.payload = payload

    async def run(self, call):
        return ToolResult(call.call_id, True, json.dumps(self.payload, ensure_ascii=False))


async def test_lookup_results_are_kept_per_owner_and_documents_read_them_back(tmp_path):
    documents = DocumentStore(tmp_path / "docs.sqlite3", load_forms(__import__("pathlib").Path("config/document_forms")))
    store = RecordBundleStore(documents)
    tool = BundleRecordingTool(Lookup({**BUNDLE, "kind": "data_bundle"}), store)
    result = await tool.run(ToolCall("c1", "lookup", {}, KIM, "s"))
    bundle_id = json.loads(result.content)["bundle_id"]
    assert (await store.get_bundle("kim", bundle_id))["source_tool"] == "lookup"
    assert await store.get_bundle("park", bundle_id) is None  # 남의 조회 결과는 읽을 수 없다
    plain = await BundleRecordingTool(Lookup({"rows": [1]}), store).run(ToolCall("c2", "lookup", {}, KIM, "s"))
    assert "bundle_id" not in plain.content  # 묶음이 아니면 그대로


async def test_market_brief_form_is_filled_from_the_owners_snapshot_bundle(tmp_path, service, bridge):  # noqa: F811
    documents = DocumentStore(tmp_path / "docs.sqlite3", load_forms(__import__("pathlib").Path("config/document_forms")))
    store = RecordBundleStore(documents)
    snapshot = BundleRecordingTool(market_tools(service, bridge, ("market_snapshot",))[0], store)
    looked = json.loads((await snapshot.run(call("market_snapshot", {"base_date": "2026-11-18"}))).content)
    fill = FillDocumentTool(documents, {}, store)
    args = {"form_id": "market-daily-brief", "bundle_id": looked["bundle_id"],
            "fields": {"summary": "USD는 1,338.80원입니다."}}
    made = await fill.run(ToolCall("f1", "fill_document", args, KIM, "s"))
    assert made.ok and json.loads(made.content)["created"]
    record = await documents.get("kim", json.loads(made.content)["document_id"])
    text = json.dumps(record["document"], ensure_ascii=False)
    assert "USD는 1,338.80원입니다." in text
    fx, rate, check = [b["rows"] for b in record["document"]["blocks"] if b["type"] == "table"]
    # 한 묶음을 표 여러 개(환율·기준금리)로 나눈다 (양식의 where)
    assert len(fx) == 4 and fx[0][1] == "1,338.80" and fx[0][5].startswith(("+", "-")) and fx[0][6].endswith("%")
    assert len(rate) == 1 and rate[0][1] == "3.00" and rate[0][4] == "2026-08-27"
    assert check[-1][2] == "요청일과 관측일 다름"  # 기준금리는 요청일(11-18) 전 값을 썼다고 표에 남는다
    # 남의 조회 결과로는 만들 수 없고, 표에 없는 숫자·금지 표현·4문장 이상을 쓴 요약 칸은 비운다
    assert not (await fill.run(ToolCall("f2", "fill_document", args, PARK, "s"))).ok
    for summary, reason in [("USD는 1,500원입니다.", "없는 숫자"), ("달러는 더 오를 전망입니다.", "전망"),
                            ("가. 나. 다. 라.", "문장이")]:
        bad = await fill.run(ToolCall("f3", "fill_document", {**args, "fields": {"summary": summary}}, KIM, "s"))
        assert reason in json.loads(bad.content)["dropped"][0]["reason"]
    assert not (await fill.run(ToolCall("f4", "fill_document", {"form_id": "market-daily-brief"}, KIM, "s"))).ok


async def test_market_history_bundle_computes_change_and_extremes(service, bridge):  # noqa: F811
    history = market_tools(service, bridge, ("market_history",))[0]
    result = await history.run(call("market_history", {"start": "2026-11-01", "end": "2026-11-20", "codes": ["USD"]}))
    bundle = json.loads(result.content)
    assert check_bundle(bundle) == [] and [i["key"] for i in bundle["items"]] == ["USD"]
    usd = bundle["items"][0]
    rows = bundle["tables"]["USD"]
    assert usd["value"] == rows[-1]["value"] and usd["previous"] == rows[0]["value"]
    assert usd["change"] == round(rows[-1]["value"] - rows[0]["value"], 2) and "최고" in usd["note"]


def test_forms_of_unplugged_domains_stay_out_of_the_tool_description(tmp_path):
    documents = DocumentStore(tmp_path / "docs.sqlite3", load_forms(__import__("pathlib").Path("config/document_forms")))
    fill = FillDocumentTool(documents, {}, RecordBundleStore(documents))
    assert "stock-daily-brief" in fill.spec.description  # 설치 목록을 모르면 다 보인다
    fill.show_forms({"market_snapshot", "fill_document"})
    assert "stock-daily-brief" not in fill.spec.description and "market-daily-brief" in fill.spec.description
    fill.show_forms({"inventory__get_stock_snapshot", "fill_document"})
    assert "stock-daily-brief" in fill.spec.description and "market-daily-brief" not in fill.spec.description


async def test_unplugged_form_cannot_be_filled(tmp_path):
    documents = DocumentStore(tmp_path / "docs.sqlite3", load_forms(__import__("pathlib").Path("config/document_forms")))
    fill = FillDocumentTool(documents, {}, RecordBundleStore(documents))
    fill.show_forms({"market_snapshot"})
    result = await fill.run(ToolCall("f", "fill_document", {"form_id": "stock-daily-brief"}, KIM, "s"))
    assert not result.ok and "없는 양식" in result.content


def test_report_question_uses_the_form_instead_of_the_old_report_steps():
    names = ("market_snapshot", "search_report_templates", "get_report_template", "save_morning_report")
    specs = [ToolSpec(n, n, effect="read") for n in names] + [ToolSpec("fill_document", "x", effect="write")]
    plan = check_plan(Plan([PlanStep(n) for n in names]), "오늘 금리·환율 보고서 만들어줘", specs, DEFAULT_RULES, limit=6)
    assert plan.tools == ["market_snapshot", "fill_document"]
    # 양식 문서 도구가 없는 에이전트는 예전 경로 그대로
    old = check_plan(Plan([PlanStep(n) for n in names]), "오늘 금리·환율 보고서 만들어줘", specs[:4], DEFAULT_RULES, limit=6)
    assert "save_morning_report" in old.tools


@pytest.mark.parametrize("question,names,expected", [
    ("2026-12-01 기준으로 시장동향 보고서 작성해줘", {"market_snapshot", "fill_document"}, False),
    ("오늘 기준 평택 재고", {"inventory__get_stock_snapshot", "search_doc"}, False),  # 업무 설정에 걸리면 그 업무 질문
    ("오늘 기준 만기 대출 알려줘", {"loans_maturing", "search_doc"}, False),
    ("재고 관리 규정 알려줘", {"inventory__get_stock_snapshot", "search_doc"}, True),
    ("대출 심사 기준 알려줘", {"loans_maturing", "search_doc"}, True),  # 날짜 뒤가 아닌 '기준'은 규정 낱말
])
def test_as_of_dates_and_domain_questions_are_not_regulation_questions(question, names, expected):
    from harness.regulation import regulation_request
    assert regulation_request(question, names=names) is expected
