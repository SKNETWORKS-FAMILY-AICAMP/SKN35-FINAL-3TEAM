"""규정 안내 평가: 검색이 정답 조항을 찾는지(검색), LLM 근거 고르기가 맞는 원문을 인용하는지(고르기) 잰다.

    uv run python scripts/evaluation/regulation_eval.py                         # 검색만: 벡터·하이브리드 비교
    uv run python scripts/evaluation/regulation_eval.py --mode hybrid --select 3   # + 근거 고르기 3회 (LLM_* 환경변수의 모델)

- 질문: data/eval_sets/regulation_questions.json (정답 = 문서 제목 + 조항, 다시 색인해도 그대로 쓸 수 있게 청크 번호는 안 씀)
- 검색: 질문 글 그대로 (규정 모드와 같음), 모든 회사 공개 문서를 보는 등급 5 사용자로. 권한 거르기는 tests/db 에서 따로 확인한다.
- 고르기: 규정 모드와 같은 순서 — 검색 상위 5개 → 후보 3개(candidates) → 번호 붙인 조각 → LLM(SELECT_PROMPT) → selected_quotes.
  인용에 keys 가 모두 있으면 정답, 인용이 없으면 근거없음, 다른 걸 인용하면 틀림. 답이 없는 질문은 근거없음이 정답.
- 결과 기록: data/eval_results/<시각>.jsonl (git 에 안 올림)
- 필요한 것: .env 의 DATABASE_URL · EMBEDDING_MODEL_PATH, 시드 문서(scripts/db/seed_docs.py). --select 는 LLM_BASE_URL · LLM_MODEL.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/api/src")]

from scripts.db._env import load_dotenv

QUESTIONS = ROOT / "data" / "eval_sets" / "regulation_questions.json"
RESULTS = ROOT / "data" / "eval_results"
GRADE = 5
TOP_K = 5   # DbSearchDocsTool 기본값과 같게


def compact(text: str) -> str:
    return "".join(text.split())


def is_gold(hit: dict, gold: dict | None) -> bool:
    from tools.db_docs import _location
    return bool(gold) and hit["title"] == gold["doc"] and gold["article"] in _location(hit)


def rank_of(hits: list[dict], gold: dict | None) -> int | None:
    return next((i + 1 for i, h in enumerate(hits) if is_gold(h, gold)), None)


async def retrieve(embedder, question: str, mode: str, k: int = TOP_K) -> list[dict]:
    from db.engine import session_scope
    from knowledge import retrieval

    qvec = embedder.embed_query(question)
    async with session_scope() as session:
        if mode == "vector":
            return await retrieval.search_chunks(session, qvec, dept_id=None, security_grade=GRADE, k=k)
        return await retrieval.hybrid_search(session, question, qvec, dept_id=None, security_grade=GRADE, k=k)


def retrieval_report(items: list[dict], hits: dict[str, dict[str, list[dict]]], modes: list[str]) -> list[str]:
    lines = []
    answerable = [q for q in items if q["gold"]]
    for kind in ("paraphrase", "exact", None):
        group = [q for q in answerable if kind is None or q["kind"] == kind]
        if not group:
            continue
        lines.append(f"\n[검색] {kind or '전체'} {len(group)}문항")
        for mode in modes:
            ranks = [rank_of(hits[q["id"]][mode], q["gold"]) for q in group]
            at = {n: sum(r is not None and r <= n for r in ranks) / len(ranks) for n in (1, 3, 5)}
            mrr = sum(1 / r for r in ranks if r) / len(ranks)
            lines.append(f"  {mode:7} R@1 {at[1]:.0%}  R@3 {at[3]:.0%}  R@5 {at[5]:.0%}  MRR {mrr:.3f}")
    nones = [q for q in items if not q["gold"]]
    for mode in modes:
        if nones:
            tops = [hits[q["id"]][mode][0]["score"] if hits[q["id"]][mode] else 0.0 for q in nones]
            worst = min((hits[q["id"]][mode][0]["score"] for q in answerable if hits[q["id"]][mode]), default=0.0)
            lines.append(f"  {mode:7} 답 없는 질문 1등 점수 최고 {max(tops):.2f} / 답 있는 질문 1등 점수 최저 {worst:.2f}")
    lines.append("\n문항별 정답 순위 (- = 5위 밖)")
    for q in answerable:
        ranks = [rank_of(hits[q["id"]][m], q["gold"]) for m in modes]
        mark = "  ←" if len(set(ranks)) > 1 else ""
        lines.append(f"  {q['id']:4} " + "  ".join(f"{m} {r or '-'}" for m, r in zip(modes, ranks)) + f"{mark}  {q['q'][:34]}")
    return lines


async def select_once(llm, item: dict, hits: list[dict], minimum: float) -> dict:
    from harness.regulation import (
        SELECT_PROMPT,
        Evidence,
        candidates,
        selected_quotes,
        selection_request,
    )
    from tools.db_docs import _location
    from tools.search_doc import PREVIEW_LENGTH

    from contracts.harness import Message

    payload = json.dumps({"matches": [{"chunk_id": str(h["chunk_id"]), "title": h["title"], "score": h["score"],
                                       "preview": h["content"][:PREVIEW_LENGTH]} for h in hits]}, ensure_ascii=False)
    by_id = {str(h["chunk_id"]): h for h in hits}
    picked = candidates(payload, item["q"], minimum)
    records = [Evidence(m["chunk_id"], by_id[m["chunk_id"]]["title"], _location(by_id[m["chunk_id"]]),
                        by_id[m["chunk_id"]]["content"][:6000]) for m in picked]
    started = time.time()
    try:
        reply = (await llm.chat([Message("system", SELECT_PROMPT),
                                 Message("user", json.dumps(selection_request(item["q"], records), ensure_ascii=False))],
                                [])).message
        raw = reply.content or ""
        quotes = [] if reply.tool_calls else selected_quotes(raw, records, item["q"])
    except Exception as e:  # noqa: BLE001 — 통신 오류도 기록에 남기고 집계에서는 뺀다
        raw, quotes = f"ERROR {e!r}", []
    shown = compact(" ".join(q for _, q in quotes))
    if raw.startswith("ERROR"):
        verdict = "error"
    elif not item["gold"]:
        verdict = "correct" if not quotes else "wrong"
    elif not quotes:
        verdict = "unavailable"
    else:
        verdict = "correct" if all(compact(k) in shown for k in item["keys"]) else "wrong"
    return {"verdict": verdict, "seconds": round(time.time() - started, 1), "candidates": [m["chunk_id"] for m in picked],
            "raw": raw[-600:], "quotes": [{"title": r.title, "location": r.location, "text": q[:1500]} for r, q in quotes]}


def selection_report(rows: list[dict], items: dict[str, dict], modes: list[str]) -> list[str]:
    lines = []
    for mode in modes:
        mine = [r for r in rows if r["mode"] == mode and r["verdict"] != "error"]
        errors = sum(r["mode"] == mode and r["verdict"] == "error" for r in rows)
        ans = [r for r in mine if items[r["id"]]["gold"]]
        neg = [r for r in mine if not items[r["id"]]["gold"]]
        secs = [r["seconds"] for r in mine]
        lines.append(f"\n[고르기] {mode}: {len(mine)}회 (통신 오류 {errors}회 제외), 평균 {sum(secs) / max(len(secs), 1):.1f}초")
        if ans:
            n = len(ans)
            count = {v: sum(r["verdict"] == v for r in ans) for v in ("correct", "unavailable", "wrong")}
            lines.append(f"  답 있는 질문 {n}회: 정답 {count['correct'] / n:.1%}  근거없음 {count['unavailable'] / n:.1%}  "
                         f"틀린 인용 {count['wrong'] / n:.1%}")
        if neg:
            lines.append(f"  답 없는 질문 {len(neg)}회: 정직하게 근거없음 {sum(r['verdict'] == 'correct' for r in neg) / len(neg):.0%}")
        misses = {}
        for r in mine:
            if r["verdict"] != "correct":
                misses.setdefault(r["id"], []).append(r["verdict"][0].upper())
        if misses:
            lines.append("  틀린 문항 (U 근거없음, W 틀린 인용): " + ", ".join(f"{k} {''.join(v)}" for k, v in misses.items()))
    return lines


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mode", choices=("vector", "hybrid", "both"), default="both")
    parser.add_argument("--select", type=int, default=0, metavar="N", help="근거 고르기를 N회 돌린다 (0 = 검색만)")
    parser.add_argument("--only", help="이 문항들만 (쉼표로, 예: QA2,E05)")
    args = parser.parse_args()
    load_dotenv()

    from knowledge.ingestion.embedders import KureEmbedder

    modes = ["vector", "hybrid"] if args.mode == "both" else [args.mode]
    items = json.loads(QUESTIONS.read_text(encoding="utf-8"))["questions"]
    if args.only:
        wanted = set(args.only.split(","))
        items = [q for q in items if q["id"] in wanted]
    embedder = KureEmbedder()
    hits = {q["id"]: {m: await retrieve(embedder, q["q"], m) for m in modes} for q in items}
    report = retrieval_report(items, hits, modes)
    print("\n".join(report), flush=True)

    rows = []
    if args.select:
        from harness.llm import OpenAICompatLLM
        llm = OpenAICompatLLM.from_env()
        minimum = float(os.environ.get("DOC_EVIDENCE_MIN_SCORE", "0"))
        print(f"\n근거 고르기: {llm.model} @ {os.environ.get('LLM_BASE_URL')} × {args.select}회", flush=True)
        for rep in range(args.select):
            for mode in modes:
                for q in items:
                    row = {"rep": rep, "mode": mode, "id": q["id"],
                           **await select_once(llm, q, hits[q["id"]][mode], minimum)}
                    rows.append(row)
                    print(f"  {rep} {mode:6} {q['id']:4} {row['verdict']:11} {row['seconds']}초", flush=True)
        summary = selection_report(rows, {q["id"]: q for q in items}, modes)
        print("\n".join(summary))
        report += summary

    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"regulation_{datetime.now():%Y%m%d_%H%M%S}.jsonl"
    with out.open("w", encoding="utf-8") as f:
        for q in items:
            for m in modes:
                f.write(json.dumps({"type": "retrieval", "id": q["id"], "mode": m, "rank": rank_of(hits[q["id"]][m], q["gold"]),
                                    "hits": [{"chunk_id": h["chunk_id"], "title": h["title"], "score": round(h["score"], 4)}
                                             for h in hits[q["id"]][m]]}, ensure_ascii=False) + "\n")
        for r in rows:
            f.write(json.dumps({"type": "selection", **r}, ensure_ascii=False) + "\n")
        f.write(json.dumps({"type": "report", "lines": report}, ensure_ascii=False) + "\n")
    print(f"\n기록: {out.relative_to(ROOT)}")


if __name__ == "__main__":
    asyncio.run(main())
