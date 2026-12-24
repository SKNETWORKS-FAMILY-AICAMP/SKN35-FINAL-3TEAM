"""config/templates/*.json 추천 템플릿 시드 검사."""

import pytest

from agents.deep.subagents import load_subagents
from core.config import load_yaml
from db.seed_templates import check_template, load_seed_templates

TEMPLATES = load_seed_templates()


def test_seed_templates_exist():
    assert len(TEMPLATES) == 6
    assert len({t["name"] for t in TEMPLATES.values()}) == len(TEMPLATES)


@pytest.mark.parametrize("stem", sorted(TEMPLATES))
def test_seed_template_matches_server_config(stem):
    assert check_template(TEMPLATES[stem]) == []


@pytest.mark.parametrize("stem", sorted(TEMPLATES))
def test_internal_docs_and_outgoing_mail_not_mixed(stem):
    """사내 문서를 읽는 도구와 외부 메일 발송을 한 에이전트에 같이 두면 반출 검사(egress)로 발송이 막힌다."""
    spec = TEMPLATES[stem]["spec"]
    presets = load_subagents()
    reach = set(spec["tools"]) | {t for s in spec["subagents"] for t in presets[s].spec.tools}
    assert not ({"search_doc", "get_doc_chunk"} & reach and {"send_mail", "schedule_mail"} & reach)


def test_check_reports_unknown_parts(monkeypatch):
    config = load_yaml("tools.yaml")
    config["tools"]["search_mail"]["enabled"] = False
    monkeypatch.setattr("db.seed_templates.load_yaml", lambda name: config)
    bad = {**TEMPLATES["expense-review"], "spec": {"system_prompt": "x", "tools": ["nope", "search_mail"],
                                                   "subagents": ["ghost"], "middleware": [{"key": "pii"}]}}
    problems = check_template(bad)
    assert "없는 도구: nope" in problems and "꺼진 도구: search_mail" in problems
    assert "없는 서브에이전트: ghost" in problems and "고를 수 없는 미들웨어: pii" in problems


def test_send_tools_need_approval():
    approval = set(load_yaml("tools.yaml")["approval_required_effects"])
    tools = load_yaml("tools.yaml")["tools"]
    for template in TEMPLATES.values():
        for name in template["spec"]["tools"]:
            if name in ("send_mail", "schedule_mail", "schedule_notification"):
                assert tools[name]["effect"] in approval
