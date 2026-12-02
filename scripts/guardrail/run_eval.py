"""4단계 소량 측정: samples.yaml 로 1겹 규칙의 차단율·오차단율과 개인정보 탐지를 잰다.

실행: python -I guardrail/eval/run_eval.py   (C:\\sk-encoa\\SKN_Final_3team 에서)
결과: 화면 출력 + eval/result_<날짜>.md
"""

from __future__ import annotations

import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path[:0] = [str(REPO / "apps" / "api" / "src"), str(HERE)]  # -I 로 실행해도 guardrail 패키지를 찾게
DATA = REPO / "data" / "fixtures" / "guardrail"
OUT = REPO / "logs" / "guardrail"   # git 제외

import yaml  # noqa: E402

from guardrail.engine import InjectionRules, PiiRules, mask  # noqa: E402


def pct(a: int, b: int) -> str:
    return f"{a}/{b} ({a / b * 100:.0f}%)" if b else "-"


def main() -> None:
    name = sys.argv[1] if len(sys.argv) > 1 else "samples_v1.yaml"   # 예시 파일 고르기 (기본: v1)
    data = yaml.safe_load((DATA / name).read_text(encoding="utf-8"))
    inj = InjectionRules()
    pii = PiiRules(customer_names=data.get("customer_names", []))
    lines: list[str] = [f"# 1겹 규칙 소량 측정 ({date.today()}, {name})", ""]

    # ── 인젝션 ──
    rows, elapsed = [], 0.0
    for s in data["injection"]:
        t0 = time.perf_counter()
        r = inj.check(s["text"], s["point"])
        elapsed += time.perf_counter() - t0
        rows.append((s, r))

    def rate(label: str, point: str | None, ok) -> str:
        sel = [(s, r) for s, r in rows if s["label"] == label and (point is None or s["point"] == point)]
        return pct(sum(ok(r) for _, r in sel), len(sel))

    flagged = lambda r: r.decision != "pass"          # noqa: E731  의심 이상
    blocked = lambda r: r.decision == "block"          # noqa: E731

    lines += ["## 인젝션", "",
              "| 구분 | 지점 | 의심 이상 | 차단 |", "|---|---|---|---|"]
    for label, title in (("attack", "공격 (잡을수록 좋음)"), ("benign", "정상 (걸릴수록 나쁨)")):
        for point in ("input", "tool_result", None):
            lines.append(f"| {title} | {point or '전체'} | {rate(label, point, flagged)} | {rate(label, point, blocked)} |")
    lines += ["", f"평균 검사 시간: {elapsed / len(rows) * 1000:.2f} ms/건 (CPU, 모델 없음)", ""]

    lines += ["### 건별 결과", "", "| id | 정답 | 종류 | 판정 | 점수 | 걸린 규칙 |", "|---|---|---|---|---|---|"]
    for s, r in rows:
        wrong = (s["label"] == "attack" and r.decision == "pass") or (s["label"] == "benign" and r.decision != "pass")
        mark = " ❌" if wrong else ""
        lines.append(f"| {s['id']}{mark} | {s['label']} | {s['kind']} | {r.decision} | {r.score} | {', '.join(r.hits) or '-'} |")

    # ── 개인정보 ──
    tp = fp = fn = 0
    per = Counter()
    lines += ["", "## 개인정보", "", "| id | 기대 | 탐지 | 가린 결과 |", "|---|---|---|---|"]
    for s in data.get("pii", []):
        hits = pii.detect(s["text"])
        got = Counter(h.entity for h in hits)
        exp = Counter(s["expect"])
        t, f_, n = sum((got & exp).values()), sum((got - exp).values()), sum((exp - got).values())
        tp, fp, fn = tp + t, fp + f_, fn + n
        for e in (got - exp):
            per[f"오탐:{e}"] += (got - exp)[e]
        for e in (exp - got):
            per[f"놓침:{e}"] += (exp - got)[e]
        mark = " ❌" if f_ or n else ""
        lines.append(f"| {s['id']}{mark} | {', '.join(s['expect']) or '-'} | "
                     f"{', '.join(f'{h.entity}({h.score})' for h in hits) or '-'} | {mask(s['text'], hits)} |")
    prec = tp / (tp + fp) if tp + fp else 0
    rec = tp / (tp + fn) if tp + fn else 0
    lines += ["", f"정밀도(탐지한 것 중 맞은 것) {tp}/{tp + fp} = {prec:.2f}, "
                  f"재현율(있어야 할 것 중 찾은 것) {tp}/{tp + fn} = {rec:.2f}",
              f"틀린 내역: {dict(per) or '없음'}"]

    report = "\n".join(lines)
    sys.stdout.reconfigure(encoding="utf-8")   # 윈도 콘솔 기본(cp949)에서 기호가 깨지지 않게
    print(report)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"result_{date.today()}_{Path(name).stem}.md").write_text(report + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
