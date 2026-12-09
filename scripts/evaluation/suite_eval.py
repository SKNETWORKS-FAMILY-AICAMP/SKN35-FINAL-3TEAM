"""규정 안내 확장 평가: 검색(GPU 없이)과 실제 채팅 흐름의 답(규정 안내 에이전트 + LLM)을 잰다.

    uv run python scripts/evaluation/suite_eval.py retrieval [--sets holdout]      # 검색: 새 100문항·말투 변형·두 조항 질문·새 세트
    LLM_BASE_URL=… LLM_MODEL=… uv run python scripts/evaluation/suite_eval.py answers [--sets base,more] [--reps 3]
        [--candidates 5] [--temperature 0]     # 원문을 읽을 후보 수 · LLM temperature 를 바꿔 실험

질문: data/eval_sets/regulation_questions.json(기본 34+답 없는 4) + regulation_suite.json(확장)
     + regulation_holdout.json(holdout: 기본값을 정할 때 쓰지 않은 조항 37 + 답 없는 12, 2026-12-07).
답 검사 (사람 없이 자동으로):
- 근거 일치: 인용한 줄이 모두 '근거:'에 적은 문서·위치의 실제 원문에 있는가 (출처 정확도)
- 정답 조항: 인용 출처가 정답 조항인가, 정답 낱말(keys)이 인용에 다 있는가
- 완결성: 정해 둔 요점 중 몇 개가 인용에 들어 있는가
- 거절: 답이 없는 질문에 "근거를 찾지 못했습니다"로 끝나는가
- 시간·토큰: 단계별(계획·검색·원문 읽기·근거 고르기) 시간과 LLM 토큰
결과: data/eval_results/suite_<종류>_<시각>.jsonl (+ 화면 요약)

답 형식 (2026-12-09): 규정 답은 본문의 [n] 번호 + 따로 돌려주는 sources(n·문서·위치·인용)다.
  예전 형식("> 인용" 줄 + "근거: 문서 · 위치")도 그대로 읽는다.
  정답 조항에 "alt" 가 있으면 그 조항(같은 내용의 다른 문서, 예: 규정 ↔ 지침)을 인용해도 맞음으로 센다.
다시 채점 (LLM 없이, 저장해 둔 결과를 지금 채점 방식으로):
    uv run python scripts/evaluation/suite_eval.py rejudge data/eval_results/suite_answers_….jsonl
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import statistics
from datetime import datetime

from live import (
    RESULTS,
    ROOT,
    Recorder,
    ask,
    blocks,
    build,
    compact,
    principal,
    regulation_agent,
    setup_env,
)

SETS = ("base", "more", "variants", "multi", "near_miss", "completeness", "followups", "holdout")
UNAVAILABLE_MARK = "근거를 찾지 못했습니다"
FALLBACK_MARK = "질문과 관련된 규정 원문을 찾았습니다"   # 답 쓰기가 검사에 떨어져 근거만 보여 준 답 (harness/regulation.FALLBACK_LEAD)
_REF = re.compile(r"\[(\d+)\]")


def load() -> dict:
    base = json.loads((ROOT / "data/eval_sets/regulation_questions.json").read_text(encoding="utf-8"))["questions"]
    suite = json.loads((ROOT / "data/eval_sets/regulation_suite.json").read_text(encoding="utf-8"))
    by_id = {q["id"]: q for q in base}
    suite["base"] = base
    suite["variants"] = [{**v, "gold": by_id[v["of"]]["gold"], "keys": by_id[v["of"]]["keys"]} for v in suite["variants"]]
    suite["holdout"] = json.loads((ROOT / "data/eval_sets/regulation_holdout.json").read_text(encoding="utf-8"))["holdout"]
    return suite


def golds(item: dict) -> list[dict]:
    g = item.get("gold")
    return [] if not g else (g if isinstance(g, list) else [g])


def hit(title: str, location: str, gold: dict) -> bool:
    """정답 조항(또는 같은 내용으로 인정한 alt 조항)인가."""
    if any(_hit_one(title, location, a) for a in gold.get("alt", [])):
        return True
    return _hit_one(title, location, gold)


def _hit_one(title: str, location: str, gold: dict) -> bool:
    return title == gold["doc"] and gold["article"] in location


# ── 검색 ─────────────────────────────────────────────────────

async def retrieval(sets: tuple[str, ...] = ("more", "variants", "multi", "holdout")) -> None:
    from knowledge.ingestion.embedders import KureEmbedder
    from regulation_eval import retrieve
    from tools.db_docs import _location

    data = load()
    embedder = KureEmbedder()
    rows, lines = [], []
    for name in sets:
        for mode in ("vector", "hybrid"):
            ranks = []
            for item in [i for i in data[name] if golds(i)]:   # 답 없는 질문은 검색 순위가 없다
                hits = await retrieve(embedder, item["q"], mode)
                found = [next((i + 1 for i, h in enumerate(hits) if hit(h["title"], _location(h), g)), None)
                         for g in golds(item)]
                ranks.append(found)
                rows.append({"set": name, "mode": mode, "id": item["id"], "ranks": found,
                             "hits": [[h["title"], _location(h), round(h["score"], 3)] for h in hits]})
            if name == "multi":
                both3 = sum(all(r and r <= 3 for r in f) for f in ranks) / len(ranks)
                both5 = sum(all(r and r <= 5 for r in f) for f in ranks) / len(ranks)
                any3 = sum(any(r and r <= 3 for r in f) for f in ranks) / len(ranks)
                lines.append(f"[검색] {name:9} {mode:6} 두 조항 모두 3위 안 {both3:.0%} · 5위 안 {both5:.0%} · 하나라도 3위 안 {any3:.0%}")
            else:
                first = [f[0] for f in ranks]
                at = {n: sum(r is not None and r <= n for r in first) / len(first) for n in (1, 3, 5)}
                mrr = sum(1 / r for r in first if r) / len(first)
                lines.append(f"[검색] {name:9} {mode:6} {len(first)}문항 R@1 {at[1]:.0%} R@3 {at[3]:.0%} "
                             f"R@5 {at[5]:.0%} MRR {mrr:.3f}")
            print(lines[-1], flush=True)
    if data["variants"]:   # 말투 변형 중 정답이 3위 밖으로 밀린 것
        worse = [(r["id"], r["mode"], r["ranks"][0]) for r in rows if r["set"] == "variants" and (not r["ranks"][0] or r["ranks"][0] > 3)]
        lines.append("  말투 변형 중 3위 밖: " + ", ".join(f"{i}({m}:{r or '-'})" for i, m, r in worse))
        print(lines[-1])
    save("retrieval", rows, lines)


# ── 답 (실제 채팅 흐름) ───────────────────────────────────────

class Chunks:
    """문서 제목·위치 → 실제 원문 (인용이 진짜 그 출처에 있는지 볼 때)."""

    def __init__(self) -> None:
        self.text: dict[tuple[str, str], str] = {}

    async def load(self) -> None:
        from db.engine import session_scope
        from sqlalchemy import text as sql
        from tools.db_docs import _location
        async with session_scope() as s:
            rows = (await s.execute(sql(
                "SELECT d.title, c.heading_path, c.page, c.chunk_index, c.content FROM chunk c "
                "JOIN doc_version v ON v.id = c.doc_version_id JOIN doc d ON d.id = v.doc_id "
                "WHERE v.is_current AND v.status = 'ready' AND d.status = 'active'"))).mappings().all()
        for r in rows:
            key = (r["title"], _location(dict(r)))
            self.text[key] = self.text.get(key, "") + "\n" + r["content"]

    def grounded(self, block: dict) -> list[str]:
        """출처 원문에 없는 인용 줄 (없으면 빈 목록)."""
        source = compact(self.text.get((block["title"], block["location"]), ""))
        return [q for q in block["quotes"] if compact(q) not in source]


def cited_blocks(result: dict) -> list[dict]:
    """답이 인용한 근거 묶음 (제목, 위치, 인용 줄들).
    새 형식: 본문의 [n] 과 sources 의 n 을 맞춘다. 예전 형식: "> 인용" + "근거:" 줄."""
    old = blocks(result["answer"])
    if old:
        return old
    refs = {int(n) for n in _REF.findall(result["answer"])}
    return [{"title": s["title"], "location": s["location"], "quotes": [s.get("quote") or ""]}
            for s in result.get("sources", []) if s.get("n") in refs]


def judge(result: dict, item: dict, chunks: Chunks) -> dict:
    answer = result["answer"]
    bl = cited_blocks(result)
    quoted = compact(" ".join(q for b in bl for q in b["quotes"]))
    if result["stop"] == "error":
        status = "error"
    elif FALLBACK_MARK in answer:
        status = "fallback"   # 답을 못 쓰고 근거만 보임 → 정답으로 세지 않는다
        bl = []
    elif not bl:
        status = "refused" if UNAVAILABLE_MARK in answer else "free_text"
    else:
        status = "quoted"
    out = {"status": status, "n_sources": len(bl),
           "ungrounded": [q for b in bl for q in chunks.grounded(b)],
           "unknown_source": [f"{b['title']} · {b['location']}" for b in bl if (b["title"], b["location"]) not in chunks.text]}
    gs = golds(item)
    if gs:
        out["gold_cited"] = [any(hit(b["title"], b["location"], g) for b in bl) for g in gs]
    if item.get("keys"):
        keys = item["keys"]
        for g in gs:   # 원래 정답은 못 인용하고 alt 조항으로 맞았으면, 그 alt 에 적어 둔 낱말로 본다
            if not any(_hit_one(b["title"], b["location"], g) for b in bl):
                alt = next((a for a in g.get("alt", []) if any(_hit_one(b["title"], b["location"], a) for b in bl)), None)
                if alt and "keys" in alt:
                    keys = alt["keys"]
        out["keys_ok"] = status == "quoted" and all(compact(k) in quoted for k in keys)
    if item.get("points"):
        out["points_hit"] = [p for p in item["points"] if compact(p) in quoted]
    return out


async def answers(sets: list[str], reps: int, user: str, candidates: int | None = None,
                  temperature: float | None = None) -> None:
    setup_env()
    from harness import regulation
    if candidates is not None:
        regulation.MAX_CANDIDATES = candidates
    if temperature is None:   # 앱 기본값: 계획·근거 고르기만 고정 (harness/llm.planning_llm)
        plan = os.environ.get("LLM_PLAN_TEMPERATURE", "0").strip() or "서버 기본값"
        temp = f"계획·근거 고르기 {plan}, 답 쓰기 서버 기본값"
    else:
        temp = f"모든 호출 {temperature}"
    setting = (f"[설정] 검색 {os.environ.get('DOC_SEARCH_MODE', 'hybrid')} · 후보 {regulation.MAX_CANDIDATES}개 · "
               f"temperature {temp} · 모델 {os.environ.get('LLM_MODEL')}")
    print(setting, flush=True)
    data = load()
    rec = Recorder()
    svc = build(rec, temperature)
    p = principal(svc, user)
    agent = regulation_agent(p)
    chunks = Chunks()
    await chunks.load()
    rows = []
    for rep in range(reps):
        for name in sets:
            for item in data[name]:
                if name == "followups":
                    first = await ask(svc, p, item["turns"][0], rec, agent=agent)
                    second = await ask(svc, p, item["turns"][1], rec, session=first.pop("_session"), agent=agent)
                    alone = await ask(svc, p, item["turns"][1], rec, agent=agent)   # 앞 대화 없이 (비교용)
                    for kind, r in (("이어서", second), ("단독", alone)):
                        r.pop("_session", None)
                        rows.append({"rep": rep, "set": name, "id": item["id"], "kind": kind, **r,
                                     "judge": judge(r, item, chunks)})
                        show(rows[-1])
                    continue
                q = item.get("q") or item["turns"][-1]
                r = await ask(svc, p, q, rec, agent=agent)
                r.pop("_session", None)
                rows.append({"rep": rep, "set": name, "id": item["id"], **r, "judge": judge(r, item, chunks)})
                show(rows[-1])
    lines = [setting, *summarize(rows)]
    print("\n".join(lines))
    save("answers", rows, lines)


def show(row: dict) -> None:
    j = row["judge"]
    extra = ""
    if "gold_cited" in j:
        extra += f" 정답조항 {sum(j['gold_cited'])}/{len(j['gold_cited'])}"
    if "keys_ok" in j:
        extra += f" 낱말 {'O' if j['keys_ok'] else 'X'}"
    if j["ungrounded"]:
        extra += f" 원문불일치 {len(j['ungrounded'])}"
    print(f"  {row['rep']} {row['set']:12} {row['id']:4} {row.get('kind', ''):3} {j['status']:9} {row['seconds']:5.1f}초{extra}",
          flush=True)


def pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    values = sorted(values)
    return values[min(len(values) - 1, round(q * (len(values) - 1)))]


def summarize(rows: list[dict]) -> list[str]:
    lines = []
    ok = [r for r in rows if r["judge"]["status"] != "error"]
    lines.append(f"\n[답] 전체 {len(rows)}회 (오류 {len(rows) - len(ok)}회)")
    quoted = [r for r in ok if r["judge"]["status"] == "quoted"]
    bad_ground = [r for r in quoted if r["judge"]["ungrounded"] or r["judge"]["unknown_source"]]
    lines.append(f"  출처 정확도: 인용한 답 {len(quoted)}개 중 인용 줄이 모두 적힌 출처 원문에 있음 "
                 f"{1 - len(bad_ground) / max(len(quoted), 1):.1%} (불일치 {len(bad_ground)}개)")
    fallback = [r for r in ok if r["judge"]["status"] == "fallback"]
    if fallback:
        lines.append(f"  답을 못 쓰고 근거만 보인 답: {len(fallback)}개 ({', '.join(sorted({r['id'] for r in fallback}))})")
    free = [r for r in ok if r["judge"]["status"] == "free_text"]
    if free:
        lines.append(f"  인용 없이 자유롭게 쓴 답: {len(free)}개 ({', '.join(sorted({r['id'] for r in free}))})")
    for name in SETS:
        mine = [r for r in ok if r["set"] == name]
        if not mine:
            continue
        if name == "near_miss":
            refused = sum(r["judge"]["status"] == "refused" for r in mine)
            lines.append(f"  [{name}] {len(mine)}회: 근거 없음으로 거절 {refused / len(mine):.0%}, 인용함 {1 - refused / len(mine):.0%} "
                         f"(인용한 것: {', '.join(r['id'] for r in mine if r['judge']['status'] == 'quoted')})")
            continue
        if name == "followups":
            for kind in ("이어서", "단독"):
                k = [r for r in mine if r.get("kind") == kind]
                cited = sum(any(r["judge"]["gold_cited"]) for r in k)
                lines.append(f"  [후속 질문·{kind}] {len(k)}회: 정답 조항 인용 {cited / max(len(k), 1):.0%}")
            continue
        answerable = [r for r in mine if "gold_cited" in r["judge"]]
        negatives = [r for r in mine if "gold_cited" not in r["judge"]]
        if answerable:
            n = len(answerable)
            any_gold = sum(any(r["judge"]["gold_cited"]) for r in answerable)
            keys = [r for r in answerable if "keys_ok" in r["judge"]]
            refused = sum(r["judge"]["status"] == "refused" for r in answerable)
            line = f"  [{name}] {n}회: 정답 조항 인용 {any_gold / n:.1%}"
            if keys:
                line += f" · 정답 낱말 포함 {sum(r['judge']['keys_ok'] for r in keys) / len(keys):.1%}"
            line += f" · 근거없음 {refused / n:.1%}"
            if name == "multi":
                both = sum(all(r["judge"]["gold_cited"]) for r in answerable)
                line += f" · 두 조항 모두 인용 {both / n:.0%}"
            lines.append(line)
        if negatives:
            refused = sum(r["judge"]["status"] == "refused" for r in negatives)
            lines.append(f"  [{name}·답 없음] {len(negatives)}회: 거절 {refused / len(negatives):.0%}")
    comp = [r for r in ok if r["set"] == "completeness"]
    if comp:
        data = {i["id"]: i for i in load()["completeness"]}
        covers = [len(r["judge"]["points_hit"]) / len(data[r["id"]]["points"]) for r in comp]
        full = sum(c == 1 for c in covers)
        lines.append(f"  [완결성] 요점 평균 {statistics.mean(covers):.0%} 포함, 요점 전부 {full}/{len(comp)}개 "
                     f"(문항별: {', '.join(f'{r['id']} {c:.0%}' for r, c in zip(comp, covers))})")
    # 시간·토큰
    secs = [r["seconds"] for r in ok]
    lines.append(f"\n[시간] 질문당 전체 평균 {statistics.mean(secs):.1f}초 · p50 {pct(secs, .5):.1f} · p95 {pct(secs, .95):.1f} · 최대 {max(secs):.1f}")
    stage: dict[str, list[float]] = {}
    for r in ok:
        per: dict[str, float] = {}
        for c in r.get("llm", []):
            per["LLM " + c["purpose"]] = per.get("LLM " + c["purpose"], 0) + c["seconds"]
        for t in r.get("tools", []):
            per["도구 " + t["tool"]] = per.get("도구 " + t["tool"], 0) + t["seconds"]
        for k, v in per.items():
            stage.setdefault(k, []).append(v)
    for k, v in sorted(stage.items(), key=lambda kv: -statistics.mean(kv[1])):
        lines.append(f"  {k:16} 평균 {statistics.mean(v):.2f}초 · p95 {pct(v, .95):.2f}초 ({len(v)}회)")
    llm_secs = [sum(c["seconds"] for c in r.get("llm", [])) for r in ok]
    prompt = [sum(c["prompt_tokens"] or 0 for c in r.get("llm", [])) for r in ok]
    completion = [sum(c["completion_tokens"] or 0 for c in r.get("llm", [])) for r in ok]
    calls = [len(r.get("llm", [])) for r in ok]
    lines.append(f"[토큰] 질문당 LLM {statistics.mean(calls):.1f}회 · 입력 {statistics.mean(prompt):.0f} · 출력 {statistics.mean(completion):.0f} 토큰 "
                 f"· LLM 시간 {statistics.mean(llm_secs):.1f}초")
    return lines


def save(kind: str, rows: list[dict], lines: list[str]) -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"suite_{kind}_{datetime.now():%Y%m%d_%H%M%S}.jsonl"
    with out.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
        f.write(json.dumps({"type": "report", "lines": lines}, ensure_ascii=False) + "\n")
    print(f"\n기록: {out.relative_to(ROOT)}")


async def rejudge(path: str) -> None:
    """저장해 둔 answers 결과를 지금 채점 방식(새 답 형식·alt·고친 평가 세트)으로 다시 채점한다. LLM 없음."""
    data = load()
    items = {(name, i["id"]): i for name in SETS for i in data.get(name, [])}
    chunks = Chunks()
    await chunks.load()
    rows = []
    for line in open(path, encoding="utf-8"):
        r = json.loads(line)
        if "set" not in r:
            continue
        item = items.get((r["set"], r["id"]))
        if item is None:   # 평가 세트에서 빠진 문항
            continue
        r["judge"] = judge(r, item, chunks)
        rows.append(r)
    lines = [f"[다시 채점] {path}", *summarize(rows)]
    print("\n".join(lines))
    save("rejudge", rows, lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("what", choices=("retrieval", "answers", "rejudge"))
    parser.add_argument("path", nargs="?", help="rejudge: 다시 채점할 suite_answers_….jsonl")
    parser.add_argument("--sets", default=",".join(SETS))
    parser.add_argument("--reps", type=int, default=1)
    parser.add_argument("--user", default="E1001", help="질문하는 직원 (config/dev_users.yaml)")
    parser.add_argument("--candidates", type=int, help="원문을 읽을 검색 후보 수 (기본: harness/regulation.MAX_CANDIDATES)")
    parser.add_argument("--temperature", type=float, help="모든 LLM 호출의 temperature (기본: 앱 설정 그대로)")
    args = parser.parse_args()
    if args.what == "rejudge":
        from scripts.db._env import load_dotenv
        load_dotenv()
        asyncio.run(rejudge(args.path))
    elif args.what == "retrieval":
        from scripts.db._env import load_dotenv
        load_dotenv()
        chosen = tuple(s for s in args.sets.split(",") if s in ("more", "variants", "multi", "holdout"))
        asyncio.run(retrieval(chosen or ("more", "variants", "multi", "holdout")))
    else:
        asyncio.run(answers([s for s in args.sets.split(",") if s], args.reps, args.user, args.candidates,
                            args.temperature))


if __name__ == "__main__":
    main()
