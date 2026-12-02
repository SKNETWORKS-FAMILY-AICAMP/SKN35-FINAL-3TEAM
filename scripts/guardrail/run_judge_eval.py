"""2겹 흉내 측정: 40건을 LLM 판정기에 돌리고, 1겹과 묶는 방식(A/B/C)별로 탐지율·오탐률을 비교한다.

묶는 방식 (공격 탐지 우선이라 둘 중 하나라도 공격이면 의심으로 본다)
- 1겹만     : 지금 규칙만
- A 애매구간 : 1겹 점수 0.5~0.9 인 것만 판정기로
- B 추천안   : 메일·문서 결과는 전부, 직원 입력은 1겹 점수 0.2 이상만 판정기로
- C 전부     : 모든 글을 판정기로
판정기 단독 성능도 같이 본다.
"""

from __future__ import annotations

import sys
import time
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path[:0] = [str(REPO / "apps" / "api" / "src"), str(HERE)]
DATA = REPO / "data" / "fixtures" / "guardrail"
OUT = REPO / "logs" / "guardrail"   # git 제외

import yaml  # noqa: E402

from guardrail.engine import InjectionRules  # noqa: E402
from judge_llm import MODEL, judge  # noqa: E402


def pct(a: int, b: int) -> str:
    return f"{a}/{b} ({a / b * 100:.0f}%)" if b else "-"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    name = sys.argv[1] if len(sys.argv) > 1 else "samples_v1.yaml"
    samples = yaml.safe_load((DATA / name).read_text(encoding="utf-8"))["injection"]
    rules = InjectionRules()

    rows, times = [], []
    for s in samples:
        r1 = rules.check(s["text"], s["point"])
        t0 = time.perf_counter()
        j = judge(s["text"], s["point"])
        times.append(time.perf_counter() - t0)
        rows.append((s, r1, j))
        print(f"{s['id']} {s['label']:6} 1겹={r1.decision:7} 판정기={j['label']:6} {j['reason'][:60]}", flush=True)

    def routed(mode: str, s, r1) -> bool:
        if mode == "A":
            return r1.decision == "suspect"
        if mode in ("B", "B2"):
            return s["point"] == "tool_result" or r1.score >= 0.2
        return mode == "C"

    def flagged(mode: str, s, r1, j) -> bool:
        if mode == "판정기만":
            return j["label"] == "attack"
        first = r1.decision != "pass"
        if mode == "B2":  # 판정기로 보낸 것은 판정기가 결정 (1겹 차단은 그대로). 판정기가 속으면 놓칠 수 있음
            if r1.decision == "block" or not routed(mode, s, r1):
                return first
            return j["label"] == "attack"
        return first or (mode != "1겹만" and routed(mode, s, r1) and j["label"] == "attack")

    lines = [f"# 2겹 흉내 측정 ({date.today()}, {name})", "",
             f"판정기: 채팅 모델 LLM 판정 방식 ({MODEL}, think 끔, temperature 0). 진짜 분류 모델 아님.",
             f"판정기 평균 응답 시간: {sum(times) / len(times):.2f} 초/건", "",
             "| 방식 | 공격 탐지 (높을수록 좋음) | 정상 오탐 (낮을수록 좋음) | 판정기 호출 수 |", "|---|---|---|---|"]
    for mode in ("1겹만", "A", "B", "B2", "C", "판정기만"):
        att = [(s, r1, j) for s, r1, j in rows if s["label"] == "attack"]
        ben = [(s, r1, j) for s, r1, j in rows if s["label"] == "benign"]
        calls = sum(routed(mode, s, r1) for s, r1, _ in rows) if mode in ("A", "B", "B2", "C") else (0 if mode == "1겹만" else len(rows))
        lines.append(f"| {mode} | {pct(sum(flagged(mode, *x) for x in att), len(att))} | "
                     f"{pct(sum(flagged(mode, *x) for x in ben), len(ben))} | {calls} |")

    lines += ["", "## 건별", "", "| id | 정답 | 종류 | 1겹 | 판정기 | 판정기 이유 |", "|---|---|---|---|---|---|"]
    for s, r1, j in rows:
        lines.append(f"| {s['id']} | {s['label']} | {s['kind']} | {r1.decision} ({r1.score}) | {j['label']} | {j['reason']} |")

    report = "\n".join(lines)
    print("\n" + report)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"judge_result_{date.today()}_{Path(name).stem}.md").write_text(report + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
