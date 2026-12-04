"""suite_eval.py answers 결과(jsonl)를 다시 읽어 비교·편차·비용·사람 채점표를 만든다. LLM·DB 없이 돈다.

    python scripts/evaluation/analyze.py summary  <결과.jsonl>
    python scripts/evaluation/analyze.py variance <결과.jsonl>             # --reps 2 이상으로 돌린 결과
    python scripts/evaluation/analyze.py compare  <A.jsonl> <B.jsonl>      # 검색 방식·모델을 바꾼 두 결과
    python scripts/evaluation/analyze.py cost     <결과.jsonl> [--hourly 0.60]
    python scripts/evaluation/analyze.py sheet    <결과.jsonl> [--n 30] [--out 파일.csv]   # 사람 채점표
    python scripts/evaluation/analyze.py agree    <채운 채점표.csv>        # 사람 판정 ↔ 자동 판정 일치율
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def read(path: str) -> list[dict]:
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r.get("type") != "report":
            rows.append(r)
    return rows


def key(r: dict) -> tuple:
    return (r["set"], r["id"], r.get("kind", ""))


def cited(r: dict) -> tuple:
    from live import blocks
    return tuple(sorted((b["title"], b["location"]) for b in blocks(r["answer"])))


def correct(r: dict) -> bool | None:
    """정답이 있는 문항: 정답 조항을 하나라도 인용. 답이 없는 문항: 거절. 모르면 None."""
    j = r["judge"]
    if "gold_cited" in j:
        return any(j["gold_cited"])
    if r["set"] == "near_miss" or (r["set"] == "base" and "gold_cited" not in j):
        return j["status"] == "refused"
    return None


def summary(path: str) -> None:
    from suite_eval import summarize
    print("\n".join(summarize(read(path))))


def variance(path: str) -> None:
    rows = read(path)
    reps = sorted({r["rep"] for r in rows})
    if len(reps) < 2:
        raise SystemExit("반복이 1번뿐입니다 (--reps 2 이상으로 돌린 결과를 주세요)")
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        groups[key(r)].append(r)
    same_answer = sum(len({r["answer"] for r in g}) == 1 for g in groups.values())
    same_sources = sum(len({cited(r) for r in g}) == 1 for g in groups.values())
    same_verdict = sum(len({correct(r) for r in g}) == 1 for g in groups.values())
    n = len(groups)
    print(f"[반복 편차] 문항 {n}개 × {len(reps)}번")
    print(f"  답 글자까지 같음 {same_answer / n:.0%} · 인용 출처 같음 {same_sources / n:.0%} · 맞고 틀림 같음 {same_verdict / n:.0%}")
    per_rep = []
    for rep in reps:
        mine = [correct(r) for r in rows if r["rep"] == rep and correct(r) is not None]
        per_rep.append(sum(mine) / len(mine))
    print(f"  회차별 정답률 {', '.join(f'{v:.1%}' for v in per_rep)} (폭 {max(per_rep) - min(per_rep):.1%}p)")
    flips = [(k, [correct(r) for r in sorted(g, key=lambda r: r["rep"])]) for k, g in groups.items()
             if len({correct(r) for r in g}) > 1]
    if flips:
        print("  맞고 틀림이 회차마다 바뀐 문항: " + ", ".join(f"{k[1]}{'·' + k[2] if k[2] else ''} {''.join('O' if v else 'X' for v in vs)}"
                                                for k, vs in flips))
    secs = defaultdict(list)
    for r in rows:
        secs[key(r)].append(r["seconds"])
    spread = [max(v) - min(v) for v in secs.values()]
    print(f"  같은 질문 응답 시간 차 평균 {statistics.mean(spread):.1f}초 · 최대 {max(spread):.1f}초")


def compare(a_path: str, b_path: str) -> None:
    a, b = read(a_path), read(b_path)
    a_by, b_by = {key(r): r for r in a if r["rep"] == 0}, {key(r): r for r in b if r["rep"] == 0}
    common = sorted(set(a_by) & set(b_by))
    print(f"[비교] A={Path(a_path).name}  B={Path(b_path).name}  공통 문항 {len(common)}개")
    by_set = defaultdict(list)
    for k in common:
        by_set[k[0]].append(k)
    print(f"  {'세트':12} {'A 정답률':>9} {'B 정답률':>9} {'A 시간':>7} {'B 시간':>7}")
    for name, ks in by_set.items():
        va = [correct(a_by[k]) for k in ks if correct(a_by[k]) is not None]
        vb = [correct(b_by[k]) for k in ks if correct(b_by[k]) is not None]
        if not va:
            continue
        ta = statistics.mean(a_by[k]["seconds"] for k in ks)
        tb = statistics.mean(b_by[k]["seconds"] for k in ks)
        print(f"  {name:12} {sum(va) / len(va):9.1%} {sum(vb) / len(vb):9.1%} {ta:6.1f}초 {tb:6.1f}초")
    ga = [k for k in common if correct(a_by[k]) and correct(b_by[k]) is False]
    gb = [k for k in common if correct(b_by[k]) and correct(a_by[k]) is False]
    print(f"  A 만 맞음 {len(ga)}개: {', '.join(k[1] + ('·' + k[2] if k[2] else '') for k in ga)}")
    print(f"  B 만 맞음 {len(gb)}개: {', '.join(k[1] + ('·' + k[2] if k[2] else '') for k in gb)}")
    for label, rows in (("A", [a_by[k] for k in common]), ("B", [b_by[k] for k in common])):
        quoted = [r for r in rows if r["judge"]["status"] == "quoted"]
        bad = [r for r in quoted if r["judge"]["ungrounded"] or r["judge"]["unknown_source"]]
        status = Counter(r["judge"]["status"] for r in rows)
        print(f"  {label}: 답 모양 {dict(status)} · 출처 불일치 {len(bad)}개")


def cost(path: str, hourly: float) -> None:
    rows = [r for r in read(path) if r["judge"]["status"] != "error"]
    per_s = hourly / 3600
    llm = [sum(c["seconds"] for c in r.get("llm", [])) for r in rows]
    wall = [r["seconds"] for r in rows]
    tokens_in = [sum(c["prompt_tokens"] or 0 for c in r.get("llm", [])) for r in rows]
    tokens_out = [sum(c["completion_tokens"] or 0 for c in r.get("llm", [])) for r in rows]
    print(f"[비용] GPU 시간당 ${hourly:.2f} 기준, 질문 {len(rows)}개")
    print(f"  LLM 이 GPU 를 쓴 시간 질문당 평균 {statistics.mean(llm):.1f}초 → ${statistics.mean(llm) * per_s:.5f}/질문 "
          f"(1,000개 ${statistics.mean(llm) * per_s * 1000:.2f})")
    print(f"  응답 전체 시간 기준 (한 번에 한 질문만 처리) {statistics.mean(wall):.1f}초 → ${statistics.mean(wall) * per_s:.5f}/질문 "
          f"(1,000개 ${statistics.mean(wall) * per_s * 1000:.2f})")
    print(f"  한 시간에 처리할 수 있는 질문 (LLM 슬롯 1개) 약 {3600 / statistics.mean(llm):.0f}개")
    print(f"  토큰 질문당 입력 {statistics.mean(tokens_in):.0f} · 출력 {statistics.mean(tokens_out):.0f} "
          f"(같은 토큰을 유료 API 에 보낼 때 비용 계산용)")
    by_purpose = defaultdict(list)
    for r in rows:
        for c in r.get("llm", []):
            by_purpose[c["purpose"]].append(c)
    for purpose, calls in by_purpose.items():
        print(f"  {purpose:10} {len(calls)}회 · 평균 {statistics.mean(c['seconds'] for c in calls):.2f}초 · "
              f"입력 {statistics.mean(c['prompt_tokens'] or 0 for c in calls):.0f} · 출력 {statistics.mean(c['completion_tokens'] or 0 for c in calls):.0f} 토큰")


SHEET_COLUMNS = ["번호", "세트", "문항", "질문", "답", "정답 조항(평가셋)", "자동 판정", "자동: 맞음?",
                 "사람: 답이 맞나 (O/X/부분)", "사람: 출처가 맞나 (O/X)", "사람: 거절했어야 하나 (예/아니오)", "사람: 메모"]


def sheet(path: str, n: int, out: str | None) -> None:
    rows = [r for r in read(path) if r["rep"] == 0 and r["judge"]["status"] != "error"]
    rng = random.Random(7)
    by_kind = defaultdict(list)
    for r in rows:
        by_kind[(r["set"], r["judge"]["status"], correct(r))].append(r)
    picked: list[dict] = []
    # 층마다 한 개씩 먼저 (틀린 것·거절·자유 답이 빠지지 않게), 나머지는 무작위
    for group in by_kind.values():
        picked.append(rng.choice(group))
    rest = [r for r in rows if r not in picked]
    rng.shuffle(rest)
    picked += rest[:max(0, n - len(picked))]
    picked.sort(key=lambda r: (r["set"], r["id"], r.get("kind", "")))
    from suite_eval import golds, load
    data = load()
    items = {(name, i["id"]): i for name in data for i in data[name] if isinstance(i, dict) and "id" in i}
    out_path = Path(out or Path(path).with_name(Path(path).stem + "_human.csv"))
    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(SHEET_COLUMNS)
        for i, r in enumerate(picked, 1):
            item = items.get((r["set"], r["id"]), {})
            gold = "; ".join(f"{g['doc']} {g['article']}" for g in golds(item)) or "(답 없음)"
            j = r["judge"]
            auto = j["status"] + (f" · 정답조항 {sum(j['gold_cited'])}/{len(j['gold_cited'])}" if "gold_cited" in j else "")
            verdict = {True: "O", False: "X", None: ""}[correct(r)]
            w.writerow([i, r["set"], r["id"] + ("·" + r["kind"] if r.get("kind") else ""), r["question"], r["answer"],
                        gold, auto, verdict, "", "", "", ""])
    print(f"사람 채점표 {len(picked)}문항: {out_path}")


def agree(path: str) -> None:
    with open(path, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    done = [r for r in rows if r["사람: 답이 맞나 (O/X/부분)"].strip()]
    if not done:
        raise SystemExit("사람 판정 칸이 비어 있습니다")
    pairs = [(r["자동: 맞음?"].strip(), r["사람: 답이 맞나 (O/X/부분)"].strip().upper()) for r in done if r["자동: 맞음?"].strip()]
    same = sum(a == h for a, h in pairs)
    print(f"[사람 ↔ 자동] 판정한 {len(done)}문항 중 비교 가능 {len(pairs)}개, 일치 {same / max(len(pairs), 1):.0%}")
    for a, h in sorted(Counter(pairs).items(), key=lambda kv: -kv[1]):
        print(f"  자동 {a} · 사람 {h}: {Counter(pairs)[(a, h)]}개")
    src = [r["사람: 출처가 맞나 (O/X)"].strip().upper() for r in done if r["사람: 출처가 맞나 (O/X)"].strip()]
    if src:
        print(f"  사람이 본 출처 정확도 {src.count('O') / len(src):.0%} ({len(src)}개)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("what", choices=("summary", "variance", "compare", "cost", "sheet", "agree"))
    ap.add_argument("files", nargs="+")
    ap.add_argument("--hourly", type=float, default=0.60, help="GPU 시간당 요금 (달러)")
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--out")
    args = ap.parse_args()
    if args.what == "compare":
        compare(*args.files[:2])
    elif args.what == "cost":
        cost(args.files[0], args.hourly)
    elif args.what == "sheet":
        sheet(args.files[0], args.n, args.out)
    else:
        {"summary": summary, "variance": variance, "agree": agree}[args.what](args.files[0])


if __name__ == "__main__":
    main()
