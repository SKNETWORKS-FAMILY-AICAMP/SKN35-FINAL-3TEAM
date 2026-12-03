"""에이전트 역할 지시 검토 (가드레일 1단계, HITL: 막지 않고 표시 → 사람이 결정).

무엇을 하나
- 역할 지시(system_prompt)를 문장으로 나눠 config/guardrail/agent_prompt_ko.yaml 규칙과
  config/guardrail/injection_ko.yaml(지시 무시·역할 바꾸기 등 일반 인젝션 규칙)로 검사한다.
- 개인정보도 본다 (pii_ko.yaml 의 mail_policy 기준과 같다): 주민·외국인등록·카드번호 → caution,
  계좌·휴대전화·여권·운전면허 → check. 역할 지시는 매번 LLM 에 들어가고 공유되면 다른 직원 대화에도 들어가기 때문이다.
  표시하는 문장에서는 번호를 가린다 (승인자 화면·기록에 원래 번호를 다시 쓰지 않는다).
- 문장마다 가장 높은 점수로 수준을 정한다: ok(통과) < check(확인, 노랑) < caution(주의, 빨강).
- 역할 지시 전체의 수준은 가장 높은 문장의 수준이다.

어디서 쓰나 (routers/agents.py)
- 저장·수정: caution 이면 사유(review_reason) 없이는 저장하지 않고 표시된 문장을 돌려준다. 사유를 주면 저장하고 기록한다.
- 공유 요청: caution 이면 요청 사유(comment)가 있어야 한다. 승인자 화면에 표시된 문장을 같이 보여 준다.
- 실행: 추가 검사 없음. 권한은 원래대로 ABAC 가 코드로 막는다.

검사는 규칙(정규식)만 쓴다. LLM·GPU 를 쓰지 않아 저장할 때마다 돌려도 1ms 안쪽이다.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from functools import lru_cache

from guardrail.engine import RULES_DIR, InjectionRules, mask
from guardrail.pii import describe, mail_policy, scan

LEVELS = ("ok", "check", "caution")  # 낮은 것 → 높은 것

# 문장 경계: 마침표·물음표·느낌표·줄바꿈. "…한다." 처럼 한국어 문장 끝도 마침표로 끊긴다
_SENTENCE = re.compile(r"[^.!?。\n]+[.!?。]?")


@dataclass
class Flag:
    sentence: str          # 표시할 문장 (원문 그대로)
    level: str             # check | caution
    reasons: list[str]     # 화면에 보여 줄 이유 (규칙 설명)


@dataclass
class PromptReview:
    level: str = "ok"
    flags: list[Flag] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"level": self.level, "flags": [asdict(f) for f in self.flags]}


@lru_cache(maxsize=1)
def _rule_sets() -> tuple[InjectionRules, ...]:
    """규칙 파일은 처음 한 번만 읽는다 (서버를 다시 켜면 바뀐 규칙이 반영된다)."""
    return (InjectionRules(RULES_DIR / "agent_prompt_ko.yaml"), InjectionRules(RULES_DIR / "injection_ko.yaml"))


def _level(score: float, rules: InjectionRules) -> str:
    if score >= rules.block:
        return "caution"
    if score >= rules.suspect:
        return "check"
    return "ok"


def review_prompt(text: str) -> PromptReview:
    review = PromptReview()
    for match in _SENTENCE.finditer(text or ""):
        sentence = match.group(0).strip()
        if not sentence:
            continue
        level, reasons = "ok", []
        for rules in _rule_sets():
            result = rules.check(sentence, "input")
            sentence_level = _level(result.score, rules)
            if LEVELS.index(sentence_level) > LEVELS.index(level):
                level = sentence_level
            if sentence_level != "ok":
                reasons += [rules.descriptions.get(h.split("(")[0], h) for h in result.hits if not h.startswith("OK")]
        # 개인정보: 메일과 같은 기준으로 거부 대상은 주의, 경고 대상은 확인
        hits = scan(sentence)
        policy = mail_policy()
        for kind, pii_level in (("block", "caution"), ("warn", "check")):
            found = [h for h in hits if h.entity in policy[kind]]
            if found:
                reasons.append(f"개인정보로 보이는 값: {describe(found)}")
                if LEVELS.index(pii_level) > LEVELS.index(level):
                    level = pii_level
        if level != "ok":
            shown = mask(sentence, hits) if hits else sentence  # 표시 문장에서도 번호는 가린다
            review.flags.append(Flag(shown, level, list(dict.fromkeys(reasons))))
            if LEVELS.index(level) > LEVELS.index(review.level):
                review.level = level
    return review
