"""라우팅 평가: 질문마다 계획 단계가 고른 도구 순서를 기대값과 비교한다 (도구는 실행하지 않는다).

    uv run --env-file .env python scripts/evaluation/routing_eval.py                 # 전체 (핵심 도구만)
    uv run --env-file .env python scripts/evaluation/routing_eval.py --only S01,M02   # 일부만
    uv run --env-file .env python scripts/evaluation/routing_eval.py --extra          # 외부 MCP 도구도 보이게
    uv run python scripts/evaluation/routing_eval.py compare <A.jsonl> <B.jsonl>       # 두 결과 비교 (LLM 없이)

질문: data/eval_sets/routing_questions.json (기대 도구 순서는 그 파일 설명 참고)
흐름은 채팅과 같다 (services/chat.py send_message → harness/plan_runner.py):
  시스템 프롬프트·도구 목록 → 규정 모드 판정(regulation_request) → 플래너 LLM(make_plan) → 코드 보정(check_plan)
  → 실행기가 붙이는 규정 단계(require_regulation_steps)
기록하는 것:
  llm   플래너 LLM 이 낸 도구 순서 (보정 전)
  final 실제로 실행될 도구 순서 (보정 후)  ← 채점 기준
  notes 보정이 고친 내용, mode 답 방식(첨부·규정·자유)
결과: data/eval_results/routing_<시각>.jsonl (+ 화면 요약: 전체·분류별 정답률, 보정 전 LLM 정답률, 틀린 질문)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/api/src")]
CASES = ROOT / "data/eval_sets/routing_questions.json"
RESULTS = ROOT / "data/eval_results"


def correct(tools: list[str], expect: list[list[str]]) -> bool:
    return any(tools == list(option) for option in expect)


async def plan_case(svc, case: dict, specs_all: list, templates: dict, user) -> dict:
    import harness.planner as planner
    from contracts.harness import LLMToolCall, Message
    from harness.llm import planning_llm
    from harness.plan_runner import DOC_ONLY, MAX_STEPS
    from harness.planner import make_plan, require_regulation_steps
    from harness.regulation import regulation_request
    from services.chat import system_prompt, tool_capability_prompt

    agent = None
    specs = specs_all
    if case.get("agent", "all") != "all":
        template = templates[case["agent"]]
        agent = SimpleNamespace(name=template.name, system_prompt=template.system_prompt)
        specs = [s for s in specs_all if s.name in template.tools]
    names = {s.name for s in specs}
    files = [{"file_id": f"eval-{i}{Path(name).suffix}", "filename": name, "new": True}
             for i, name in enumerate(case.get("files", []))]
    question = case["question"]
    history = [Message("system", system_prompt(svc, agent) + tool_capability_prompt(specs))]
    for role, text, *call in case.get("history", []):  # [역할, 글, {"tool": 이름, "arguments": {...}}] — 앞 답이 부른 도구
        if call:
            history += [Message("assistant", "", tool_calls=(LLMToolCall("h", call[0]["tool"], call[0].get("arguments", {})),)),
                        Message("tool", "{}", tool_call_id="h")]
        history.append(Message(role, text))

    seen: list[list[str]] = []
    original = planner.check_plan

    def spy(plan, *args, **kwargs):  # 보정 전 LLM 계획을 남긴다
        seen.append(list(plan.tools))
        return original(plan, *args, **kwargs)

    planner.check_plan = spy
    started = time.perf_counter()
    try:
        limit = max(1, min(MAX_STEPS, svc.max_turns - 2))
        plan = await make_plan(planning_llm(svc.llm), question, history, specs, svc.lookup_rules,
                               limit=limit, files=files)
    finally:
        planner.check_plan = original
    seconds = time.perf_counter() - started

    # 실행기(plan_runner.run)가 계획 뒤에 정하는 것: 규정 모드면 검색 뒤에 원문 열람을 붙인다
    custom = agent is not None
    regulation = regulation_request(question, names=names, custom=custom,
                                    role=(agent.name + " " + agent.system_prompt) if agent else "")
    regulation = regulation and "parse_doc" not in plan.tools
    if not regulation and not files and plan.tools and set(plan.tools) <= DOC_ONLY and DOC_ONLY <= names:
        regulation = True
    if regulation and "search_doc" in names:
        require_regulation_steps(plan, {s.name: s for s in specs})
    mode = "첨부" if "parse_doc" in plan.tools else "규정" if regulation else "자유"
    final = plan.tools
    llm = seen[0] if seen else []
    if regulation and "search_doc" in llm and "get_doc_chunk" in names and "get_doc_chunk" not in llm:
        at = llm.index("search_doc") + 1  # 보정 전 LLM 계획도 실행기가 붙이는 원문 열람까지 넣고 채점한다
        llm = [*llm[:at], "get_doc_chunk", *llm[at:]]
    return {"id": case["id"], "category": case["category"], "agent": case.get("agent", "all"), "question": question,
            "expect": case["expect"], "llm": llm, "final": final, "source": plan.source,
            "notes": plan.notes, "mode": mode, "ok": correct(final, case["expect"]),
            "llm_ok": correct(llm, case["expect"]), "seconds": round(seconds, 2)}


def summary(rows: list[dict]) -> str:
    total = len(rows)
    ok = sum(r["ok"] for r in rows)
    llm_ok = sum(r["llm_ok"] for r in rows)
    lines = [f"정답률 {ok}/{total} ({ok / total:.0%}) · 보정 전 LLM 만 {llm_ok}/{total} ({llm_ok / total:.0%})"
             f" · 계획 실패(규칙만) {sum(r['source'] != 'llm' for r in rows)}건"
             f" · 평균 {sum(r['seconds'] for r in rows) / total:.1f}초"]
    by = defaultdict(list)
    for r in rows:
        by[r["category"]].append(r)
    lines.append("\n분류별 (정답/전체, 보정 전 LLM)")
    for category, items in by.items():
        lines.append(f"  {category:<12} {sum(r['ok'] for r in items)}/{len(items)}  (LLM {sum(r['llm_ok'] for r in items)})")
    wrong = [r for r in rows if not r["ok"]]
    if wrong:
        lines.append("\n틀린 질문")
        for r in wrong:
            lines.append(f"  {r['id']} [{r['agent']}] {r['question'][:40]}\n"
                         f"      기대 {r['expect']}\n      LLM  {r['llm']}\n      최종 {r['final']}  {'; '.join(r['notes'])}")
    fixed = [r for r in rows if r["ok"] and not r["llm_ok"]]
    broken = [r for r in rows if r["llm_ok"] and not r["ok"]]
    lines.append(f"\n보정이 고친 질문 {len(fixed)}건: {', '.join(r['id'] for r in fixed) or '-'}")
    lines.append(f"보정이 망친 질문 {len(broken)}건: {', '.join(r['id'] for r in broken) or '-'}")
    return "\n".join(lines)


async def run(args) -> None:
    import os

    if not args.extra:
        os.environ["EXTRA_MCP_URLS"] = ""  # 외부 MCP 를 빼고 핵심 도구로만 잰다 (켜져 있는지에 따라 결과가 바뀌지 않게)
    from services.container import build_from_env
    from services.templates import load_templates

    svc = build_from_env()
    if getattr(svc, "auth", None):
        await svc.auth.startup()
    user = svc.users.get(args.user)
    specs_all = await (await svc.available_tools()).specs()
    templates = {t.template_id: t for t in load_templates(ROOT / "config/agent_templates.yaml")}
    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))["cases"]
    if args.only:
        wanted = set(args.only.split(","))
        cases = [c for c in cases if c["id"] in wanted]
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"routing_{Path(args.cases).stem.removeprefix('routing_')}_{datetime.now():%Y%m%d_%H%M%S}.jsonl"
    rows = []
    with out.open("w", encoding="utf-8") as f:
        for case in cases:
            row = await plan_case(svc, case, specs_all, templates, user)
            rows.append(row)
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            mark = "O" if row["ok"] else "X"
            print(f"{mark} {row['id']} {row['final']}  (LLM {row['llm']}, {row['seconds']}초)", flush=True)
        f.write(json.dumps({"type": "report", "model": os.environ.get("LLM_MODEL"), "extra": args.extra,
                            "tools": len(specs_all)}, ensure_ascii=False) + "\n")
    print("\n" + summary(rows))
    print(f"\n결과: {out}")


def compare(a: str, b: str) -> None:
    def read(path):
        return {r["id"]: r for r in map(json.loads, Path(path).read_text(encoding="utf-8").splitlines())
                if r.get("type") != "report"}
    left, right = read(a), read(b)
    for path, rows in ((a, left), (b, right)):
        print(f"{Path(path).name}: {sum(r['ok'] for r in rows.values())}/{len(rows)}")
    for key in sorted(left.keys() & right.keys()):
        if left[key]["ok"] != right[key]["ok"]:
            arrow = "X→O" if right[key]["ok"] else "O→X"
            print(f"  {arrow} {key} {left[key]['final']} → {right[key]['final']}  {right[key]['question'][:40]}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", nargs="?", default="run", choices=["run", "compare"])
    parser.add_argument("paths", nargs="*", help="compare: 두 결과 파일")
    parser.add_argument("--only", help="질문 id 몇 개만 (쉼표로)")
    parser.add_argument("--cases", default=str(CASES), help="평가셋 파일 (기본: 은행 업무 라우팅 평가셋)")
    parser.add_argument("--extra", action="store_true", help="외부 MCP 도구(EXTRA_MCP_URLS)도 보이게")
    parser.add_argument("--user", default="E1001", help="질문하는 직원 (config/dev_users.yaml)")
    args = parser.parse_args()
    if args.command == "compare":
        compare(*args.paths)
    else:
        asyncio.run(run(args))


if __name__ == "__main__":
    main()
