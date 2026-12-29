"""Install the department ABAC rules. Run from backend after seed_org."""

import asyncio
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from .engine import dispose_engine, session_scope
from .models import Dept, PolicyRule
from .seed_org import ROSTER

LENDING = ("personal-credit", "corporate-banking")
CREDIT = (*LENDING, "credit-risk")
MARKET = ("personal-banking", "corporate-banking", "wealth-management", "sales-planning",
          "investment-banking", "credit-risk")
MARKET_WRITE = ("sales-planning", "investment-banking", "credit-risk")


def condition(attr, op, value):
    return {"attr": attr, "op": op, "value": value}


def rule(name, priority, domains, effect, department_ids, decision="allow", reason=None, extra=()):
    return {
        "policy_rule_id": f"org-{name}",
        "priority": priority,
        "tool": "*",
        "roles": ["member", "dept_head", "admin"],
        "conditions": [
            condition("principal.dept_id", "in", department_ids),
            condition("tool.domain", "in", domains),
            condition("tool.effect", "eq", effect),
            *extra,
        ],
        "decision": decision,
        "reason": reason,
        "enabled": True,
    }


def content_risk_rule():
    """보낼 글에 Kanana Siren 위험 분류(I1~I4)가 걸리면 승인을 받게 한다. 올리기(escalate) 규칙이라 적용 규칙의 결정을
    더 엄하게만 바꾼다 (거부는 그대로, 허용은 상급 승인으로, 승인은 사유를 덧붙여서. permission/store.py).
    content.risk 는 발송 전 검사(config/safeguard.yaml send_check)가 채운다. 검사하지 않은 툴은 값이 없어 맞지 않는다."""
    return {"policy_rule_id": "org-content-risk", "priority": 50, "tool": "*", "roles": [], "mode": "escalate",
            "conditions": [condition("content.risk", "ne", [])], "decision": "ask",
            "reason": "보낼 글에 위험 분류(개인정보·전문 조언 등)가 있어 승인이 필요합니다.", "enabled": True}


def extra_mcp_rules(department_ids):
    """외부 MCP: 조회와 엑셀 쓰기는 허용 (엑셀은 직원 폴더만 씀, core/tools/user_files.py),
    만든 파일을 문서함에 저장하는 것도 허용. 나머지 외부 MCP 쓰기는 규칙이 없어 기본값(거절)."""
    return [
        {**rule("own-files", 205, ["문서"], "write", department_ids), "tool": "save_file_to_documents"},
        rule("extra-read", 270, ["외부 MCP"], "read", department_ids),
        rule("excel-write", 280, ["외부 MCP"], "write", department_ids,
             extra=[condition("destination.server", "eq", "excel")]),
    ]


async def seed_department_policy(session):
    names = {name: code for code, name, _ in ROSTER}
    departments = (await session.execute(select(Dept.name, Dept.id).where(Dept.name.in_(names)))).all()
    if len(departments) != len(names) or {name for name, _ in departments} != names.keys():
        raise ValueError("조직 시드를 먼저 적용하고 부서 이름의 중복을 확인해 주세요.")
    ids = {names[name]: identifier for name, identifier in departments}
    all_departments = sorted(ids.values())

    def selected(codes):
        return sorted(ids[code] for code in codes)

    rules = [
        *({"policy_rule_id": f"system-{tool}", "priority": 10, "tool": tool, "roles": [],
           "conditions": [], "decision": "allow", "reason": None, "enabled": True}
          for tool in ("list_scheduled_actions", "cancel_scheduled_action")),
        {"policy_rule_id": "system-schedule_notification", "priority": 10, "tool": "schedule_notification", "roles": [],
         "conditions": [], "decision": "ask", "reason": "알림 예약을 실행하기 전에 승인이 필요합니다.", "enabled": True},
        {"policy_rule_id": "org-workflow-role", "priority": 1, "tool": "*", "roles": [],
         "conditions": [{"attr": "tool.effect", "op": "not_in", "value_from": "agent.effects"}],
         "decision": "deny", "reason": "워크플로 역할에 허용되지 않은 작업입니다.", "enabled": True},
        {"policy_rule_id": "org-workflow-held", "priority": 2, "tool": "*", "roles": [],
         "conditions": [condition("agent.role", "eq", "executor"), condition("envelope.held", "eq", True)],
         "decision": "deny", "reason": "검증이 보류되어 실행할 수 없습니다.", "enabled": True},
        content_risk_rule(),
        rule("internal-mail", 100, ["메일"], "send", all_departments, "ask", "내부 발송은 상급자 승인이 필요합니다."),
        rule("credit-submit", 110, ["심사"], "send", selected(LENDING), "ask", "심사 제출은 상급자 승인이 필요합니다."),
        rule("common-read", 200, ["문서", "계산", "날짜", "메일", "드라이브"], "read", all_departments),
        # 양식 번호가 없는 글 문서. own-forms 를 관리자가 양식별로 좁혀도(args.form_id 조건) 본인 문서함 저장은 막히지 않게 따로 둔다
        {**rule("own-documents", 206, ["문서"], "write", all_departments), "tool": "save_document"},
        rule("own-forms", 210, ["문서"], "write", all_departments),
        rule("loan-read", 220, ["여신"], "read", selected(LENDING)),
        rule("loan-own-inbox", 230, ["여신"], "write", selected(LENDING)),
        rule("credit-read", 240, ["심사"], "read", selected(CREDIT)),
        rule("market-read", 250, ["시장"], "read", selected(MARKET)),
        rule("market-write", 260, ["시장"], "write", selected(MARKET_WRITE)),
        *extra_mcp_rules(all_departments),
    ]
    statement = insert(PolicyRule).values([{"mode": "enforce", **r} for r in rules])
    columns = ("priority", "tool", "roles", "conditions", "decision", "reason", "enabled", "mode")
    await session.execute(statement.on_conflict_do_update(
        index_elements=[PolicyRule.policy_rule_id],
        set_={key: getattr(statement.excluded, key) for key in columns},
    ))
    return len(rules)


async def main():
    load_dotenv(Path(__file__).resolve().parents[3] / ".env")
    try:
        async with session_scope() as session, session.begin():
            count = await seed_department_policy(session)
    finally:
        await dispose_engine()
    print(f"부서 권한 규칙 {count}개 적용")


if __name__ == "__main__":
    asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)  # Windows 기본 루프로는 psycopg 가 DB 에 붙지 못한다
