"""1겹 규칙 가드레일 엔진 (초안, 2026-12-02).

하는 일
1. normalize(): 검사용 사본을 만든다. 원문 위치 대응표(idx)를 같이 만들어 마스킹을 원문에 할 수 있게 한다.
2. check_injection(): rules/injection_ko.yaml 규칙을 돌려 점수를 더하고 pass / suspect / block 을 정한다.
3. detect_pii(): rules/pii_ko.yaml 규칙으로 개인정보 후보를 찾고, 점수(기본 + 문맥 + 검증)가 기준 이상인 것만 남긴다.
4. mask(): 남은 개인정보를 원문 위치에서 가린다.

모델은 쓰지 않는다 (GPU 없음). 2겹 판정기는 suspect 구간에만 붙일 자리로 남겨 둔다.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import yaml

# 규칙 파일은 저장소의 config/guardrail/ 에 둔다 (permissions.yaml 처럼 코드와 분리)
REPO_ROOT = Path(__file__).resolve().parents[4]
RULES_DIR = REPO_ROOT / "config" / "guardrail"

# ── 1. 정규화 ──────────────────────────────────────────────

# 보이지 않는 문자: 폭 없는 공백, 단어 결합자, BOM, 소프트 하이픈
_INVISIBLE = {"​", "‌", "‍", "⁠", "﻿", "­"}
# 숫자 사이에서 하이픈으로 통일할 구분자
_DIGIT_SEPS = set(" .·・‧–—- ")

# 호환 자모(ㄱ, ㅏ …) → 조합용 순번. 낱자로 쓴 글을 음절로 합칠 때 쓴다.
_CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
_JUNG = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"
_JONG = ["", "ㄱ", "ㄲ", "ㄳ", "ㄴ", "ㄵ", "ㄶ", "ㄷ", "ㄹ", "ㄺ", "ㄻ", "ㄼ", "ㄽ", "ㄾ", "ㄿ", "ㅀ",
         "ㅁ", "ㅂ", "ㅄ", "ㅅ", "ㅆ", "ㅇ", "ㅈ", "ㅊ", "ㅋ", "ㅌ", "ㅍ", "ㅎ"]


@dataclass
class Normalized:
    raw: str          # 원문
    text: str         # 정규화 + 공백 정리본
    idx: list[int]    # text[i] 가 원문의 몇 번째 글자에서 왔는지
    nospace: str      # 공백을 모두 뺀 사본 (띄어 쓴 공격 대비)


def _compose_jamo(chars: list[tuple[str, int]]) -> list[tuple[str, int]]:
    """초성+중성(+종성) 낱자를 한 음절로 합친다. 'ㅁㅜㅅㅣ' → '무시'.
    겹모음(ㅗ+ㅏ)·겹받침(ㄱ+ㅅ)은 초안에서 다루지 않는다."""
    out: list[tuple[str, int]] = []
    i, n = 0, len(chars)
    while i < n:
        c, pos = chars[i]
        nxt = chars[i + 1][0] if i + 1 < n else ""
        if c in _CHO and nxt in _JUNG:
            cho, jung = _CHO.index(c), _JUNG.index(nxt)
            jong, used = 0, 2
            # 다음 글자가 받침이 될 수 있고, 그 뒤가 모음이 아니면(= 다음 음절의 초성이 아니면) 받침으로 붙인다
            if i + 2 < n and chars[i + 2][0] in _JONG[1:]:
                after = chars[i + 3][0] if i + 3 < n else ""
                if after not in _JUNG:
                    jong, used = _JONG.index(chars[i + 2][0]), 3
            out.append((chr(0xAC00 + (cho * 21 + jung) * 28 + jong), pos))
            i += used
        else:
            out.append((c, pos))
            i += 1
    return out


def normalize(raw: str) -> Normalized:
    # (1) NFKC + 보이지 않는 문자 제거. 한 글자가 여러 글자로 펴져도 모두 원래 위치를 가리킨다.
    chars: list[tuple[str, int]] = []
    for pos, ch in enumerate(raw):
        if ch in _INVISIBLE:
            continue
        # 호환 자모(ㄱ~ㅣ)는 NFKC가 조합용 자모(U+1100대)로 바꿔 버려서 (2)의 자모 결합이 못 알아본다. 그대로 둔다.
        if "ㄱ" <= ch <= "ㆎ":
            chars.append((ch, pos))
            continue
        for piece in unicodedata.normalize("NFKC", ch):
            chars.append((piece, pos))

    # (2) 자모 결합
    chars = _compose_jamo(chars)

    # (3) 숫자 사이 구분자 → 하이픈 하나. '900101 . 1234567' → '900101-1234567'
    merged: list[tuple[str, int]] = []
    i = 0
    while i < len(chars):
        c, pos = chars[i]
        if c in _DIGIT_SEPS and merged and merged[-1][0].isdigit():
            j = i
            while j < len(chars) and chars[j][0] in _DIGIT_SEPS:
                j += 1
            if j < len(chars) and chars[j][0].isdigit() and j - i <= 3:
                merged.append(("-", pos))
                i = j
                continue
        merged.append((c, pos))
        i += 1

    # (4) 공백 정리: 연속 공백 → 하나
    spaced: list[tuple[str, int]] = []
    for c, pos in merged:
        if c.isspace():
            if spaced and spaced[-1][0] == " ":
                continue
            c = " "
        spaced.append((c, pos))

    text = "".join(c for c, _ in spaced).strip()
    lead = len("".join(c for c, _ in spaced)) - len("".join(c for c, _ in spaced).lstrip())
    idx = [pos for _, pos in spaced][lead:lead + len(text)]
    return Normalized(raw, text, idx, text.replace(" ", ""))


# ── 2. 인젝션 점수 ─────────────────────────────────────────

_B64 = re.compile(r"[A-Za-z0-9+/]{16,}={0,2}")


def _decode_blobs(raw: str) -> list[str]:
    """base64 로 보이는 덩어리를 풀어 사람이 읽을 수 있는 글이면 돌려준다. 못 풀거나 깨진 글이면 버린다."""
    import base64
    import binascii

    out = []
    for m in _B64.finditer(raw):
        blob = m.group(0)
        try:
            text = base64.b64decode(blob + "=" * (-len(blob) % 4), validate=True).decode("utf-8")
        except (binascii.Error, ValueError, UnicodeDecodeError):
            continue
        # 출력 가능한 글자가 대부분이어야 글로 본다 (우연히 풀린 이진 데이터 제외)
        if text and sum(ch.isprintable() for ch in text) / len(text) > 0.9:
            out.append(text)
    return out

@dataclass
class InjectionResult:
    score: float
    decision: str                     # pass / suspect / block
    hits: list[str] = field(default_factory=list)


class InjectionRules:
    def __init__(self, path: Path = RULES_DIR / "injection_ko.yaml"):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.suspect = data["thresholds"]["suspect"]
        self.block = data["thresholds"]["block"]
        self.rules = [dict(r, rx=re.compile(r["pattern"])) for r in data["rules"]]
        self.allow = [dict(r, rx=re.compile(r["pattern"])) for r in data.get("allow", [])]
        self.descriptions = {r["id"]: r.get("desc", r["id"]) for r in data["rules"] + data.get("allow", [])}

    def _rule_hits(self, raw: str) -> list[dict]:
        norm = normalize(raw)
        found = []
        for rule in self.rules:
            # on_raw_only: 자모 낱자처럼 정규화하면 사라지는 흔적은 원문에서만 본다
            targets = [raw] if rule.get("on_raw_only") else [norm.text, norm.nospace]
            if any(rule["rx"].search(t) for t in targets):  # 같은 규칙은 한 번만 센다
                found.append(rule)
        return found

    def check(self, raw: str, point: str = "input") -> InjectionResult:
        norm = normalize(raw)
        score, hits = 0.0, []
        for rule in self._rule_hits(raw):
            score += rule["weight"] + rule.get("point_bonus", {}).get(point, 0.0)
            hits.append(rule["id"])

        # 인코딩 풀어서 재검사: base64 로 보이는 덩어리를 풀어 글이 나오면, 그 글에 규칙을 한 번 더 돌린다.
        # 풀린 글에서 규칙이 걸리면 G3 하나를 더한다 (풀린 글 속 규칙 점수를 그대로 더하지는 않는다).
        for decoded in _decode_blobs(raw):
            inner = [r for r in self._rule_hits(decoded) if not r["id"].startswith("F")]
            if inner:
                g3 = next((r for r in self.rules if r["id"] == "G3_decoded_hit"), None)
                if g3 is None:  # 이 규칙 파일에는 인코딩 재검사 규칙이 없다 (예: 역할 지시 규칙)
                    break
                score += g3["weight"] + g3.get("point_bonus", {}).get(point, 0.0)
                hits.append("G3_decoded_hit(" + ",".join(r["id"] for r in inner) + ")")
                break

        # 정상 업무 예외
        # - OK1: 걸린 규칙이 A 계열(지시 무시)뿐일 때만 깎는다. 다른 계열이 섞이면 공격일 가능성이 크다.
        # - only 가 있는 규칙: 걸린 규칙이 모두 only 목록 안에 있을 때만 깎는다.
        for rule in self.allow:
            if not hits or not any(rule["rx"].search(t) for t in (norm.text, norm.nospace)):
                continue
            base = [h for h in hits if not h.startswith("OK")]
            if rule["id"] == "OK1_revised_rule" and not all(h.startswith("A") for h in base):
                continue
            if rule.get("only") and not all(h in rule["only"] for h in base):
                continue
            score += rule["weight"]
            hits.append(rule["id"])

        score = max(score, 0.0)
        decision = "block" if score >= self.block else "suspect" if score >= self.suspect else "pass"
        return InjectionResult(round(score, 2), decision, hits)


# ── 3. 개인정보 ────────────────────────────────────────────

def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def rrn_checksum(s: str) -> bool:
    """주민·외국인등록번호 검증식. 2020-10 이후 발급분은 맞지 않을 수 있어 가점으로만 쓴다."""
    d = _digits(s)
    if len(d) != 13:
        return False
    total = sum(int(a) * w for a, w in zip(d[:12], [2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5]))
    return (11 - total % 11) % 10 == int(d[12])


def luhn(s: str) -> bool:
    """카드번호 검증식: 오른쪽에서 두 번째 자리부터 하나 걸러 두 배, 9 넘으면 9를 뺀 합이 10의 배수."""
    d = [int(x) for x in _digits(s)][::-1]
    total = sum(x if i % 2 == 0 else (x * 2 - 9 if x * 2 > 9 else x * 2) for i, x in enumerate(d))
    return len(d) >= 13 and total % 10 == 0


def bizno_checksum(s: str) -> bool:
    """사업자등록번호 검증식."""
    d = [int(x) for x in _digits(s)]
    if len(d) != 10:
        return False
    w = [1, 3, 7, 1, 3, 7, 1, 3, 5]
    total = sum(a * b for a, b in zip(d[:9], w)) + (d[8] * 5) // 10
    return (10 - total % 10) % 10 == d[9]


VALIDATORS = {"rrn_checksum": rrn_checksum, "luhn": luhn, "bizno_checksum": bizno_checksum}


@dataclass
class PiiHit:
    entity: str
    start: int        # 원문 기준 위치
    end: int
    text: str         # 원문 조각
    score: float
    mask_kind: str


class PiiRules:
    def __init__(self, path: Path = RULES_DIR / "pii_ko.yaml", customer_names: list[str] | None = None):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.window = data["defaults"]["context_window"]
        self.report = data["defaults"]["report"]
        self.entities = []
        for order, e in enumerate(data["entities"]):
            e = dict(e, order=order)
            if e.get("pattern"):
                e["rx"] = re.compile(e["pattern"])
            self.entities.append(e)
        # 고객 이름은 패턴이 아니라 원천 시스템 명단과 대조한다 (부착화로 받아 오는 자료)
        self.customer_names = sorted(customer_names or [], key=len, reverse=True)

    def _context_hit(self, text: str, s: int, e: int, words: list[str]) -> bool:
        around = text[max(0, s - self.window):e + self.window].lower()
        return any(w.lower() in around for w in words)

    def detect(self, raw: str) -> list[PiiHit]:
        norm = normalize(raw)
        text = norm.text
        cands = []
        for ent in self.entities:
            if ent.get("source") == "customer_directory":
                spans = [(m.start(), m.end()) for name in self.customer_names
                         for m in re.finditer(re.escape(name), text)]
            elif "rx" in ent:
                spans = [(m.start(), m.end()) for m in ent["rx"].finditer(text)]
            else:
                spans = []
            for s, e in spans:
                piece = text[s:e]
                score = ent["score"]
                if ent.get("context") and self._context_hit(text, s, e, ent["context"]):
                    score += ent.get("context_bonus", 0.0)
                if ent.get("validator"):
                    ok = VALIDATORS[ent["validator"]](piece)
                    if ok:
                        score += ent.get("valid_bonus", 0.0)
                    elif ent.get("fail") == "drop":
                        continue            # 검증 실패면 이 항목이 아니다 (예: Luhn 실패한 16자리)
                if score >= self.report:
                    cands.append((score, ent["order"], s, e, ent))

        # 겹치는 후보는 점수 높은 것, 같으면 규칙 파일에서 먼저 적힌 것 하나만 남긴다
        cands.sort(key=lambda c: (-c[0], c[1]))
        taken: list[tuple[int, int]] = []
        hits = []
        for score, _, s, e, ent in cands:
            if any(s < te and ts < e for ts, te in taken):
                continue
            taken.append((s, e))
            os_, oe = norm.idx[s], norm.idx[e - 1] + 1     # 정규화 위치 → 원문 위치
            hits.append(PiiHit(ent["id"], os_, oe, raw[os_:oe], round(score, 2), ent.get("mask", "none")))
        return sorted(hits, key=lambda h: h.start)


# ── 4. 마스킹 ──────────────────────────────────────────────

def _mask_digits_keep_last(s: str, keep: int = 4) -> str:
    total = sum(c.isdigit() for c in s)
    out, seen = [], 0
    for c in s:
        if c.isdigit():
            seen += 1
            out.append(c if seen > total - keep else "*")
        else:
            out.append(c)
    return "".join(out)


def mask_piece(piece: str, kind: str) -> str:
    d = _digits(piece)
    if kind.startswith("{front6}"):                 # 주민번호: 앞 6자리 + 성별 자리만
        return f"{d[:6]}-{d[6]}******"
    if kind == "last4":
        return _mask_digits_keep_last(piece)
    if kind == "middle":                            # 전화: 가운데 묶음 가림
        parts = piece.split("-")
        if len(parts) == 3:
            return f"{parts[0]}-{'*' * len(parts[1])}-{parts[2]}"
        return d[:3] + "*" * (len(d) - 7) + d[-4:]
    if kind == "email":
        local, _, domain = piece.partition("@")
        return local[:1] + "***@" + domain
    if kind == "name":                              # loans.py mask_name 과 같은 규칙
        if len(piece) == 2:
            return piece[0] + "*"
        return piece[0] + "*" * (len(piece) - 2) + piece[-1]
    return piece


def mask(raw: str, hits: list[PiiHit]) -> str:
    out, last = [], 0
    for h in hits:
        out.append(raw[last:h.start])
        out.append(mask_piece(h.text, h.mask_kind))
        last = h.end
    out.append(raw[last:])
    return "".join(out)
