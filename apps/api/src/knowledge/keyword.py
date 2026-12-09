# -*- coding: utf-8 -*-
"""낱말 검색(BM25)과 순위 합치기(RRF). 하이브리드 검색에서 벡터 검색이 놓치는 정확한 낱말을 찾는다.

벡터 검색은 뜻이 비슷한 글을 잘 찾지만, 서식 이름("유언서검인조서")·조 번호("제14조")·약어("AML")처럼
글자가 그대로 맞아야 하는 질문에서 엉뚱한 조항을 앞에 둘 때가 있다. 그래서 낱말이 겹치는 순위를 따로 만들어 합친다.

- 낱말 나누기: 한국어는 조사가 붙어 띄어쓰기로 자르면 안 맞으므로 한글은 두 글자 묶음(바이그램)으로,
  영문·숫자는 그대로, 조 번호는 "제14조"·"14조"·"제37조의 4" 모두 한 낱말("제14조", "제37조의4")로 만든다.
  형태소 분석기 없이 표준 라이브러리만 쓴다.
- 점수: BM25 (k1 = 1.2, b = 0.75). 질문에만 있는 말투("알려줘")는 문서에 없어서 점수에 안 들어간다.
- 합치기: RRF (각 순위에서 가중치 / (60 + 순위)를 더한다). 점수 단위가 다른 두 검색을 합칠 때 흔히 쓰는 방법.
- 드문 낱말 (2026-12-09): 질문의 긴 한글 낱말(서식 이름 등)이 글자 그대로 든 청크가 몇 개뿐이면 그 청크를 꼭 후보에 넣는다
  (rare_exact). 바이그램 BM25 는 "금융거래목적확인서" 같은 말을 "금융·거래·확인" 같은 흔한 조각으로도 세어서,
  그 말이 든 유일한 조항이 다른 조항들에 밀려 5위 밖으로 나갈 때가 있었다.
- 문서 이름 + 조 번호 (2026-12-09): "예금규정 제37조가 뭐야?" 처럼 물으면 그 문서의 그 조를 꼭 후보에 넣는다 (article_exact).
  낱말 순위를 합치지 않게 되면서(retrieval.KEYWORD_WEIGHT = 0) 이런 질문은 벡터 검색만으로는 5위 밖으로 나갔다.

색인은 서버 메모리에 둔다 (청크 수백~수천 개 규모). 문서가 수십만 청크로 늘면 PostgreSQL 쪽 검색(pg_bigm 등)으로 옮긴다.
"""
from __future__ import annotations

import heapq
import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable

_ARTICLE = re.compile(r"제?\s*(\d{1,3})\s*조(?!\s*원)(?:\s*의\s*(\d{1,2}))?")
_HANGUL = re.compile(r"[가-힣]+")
_ALNUM = re.compile(r"[A-Za-z]+|\d+")
K1, B = 1.2, 0.75
RRF_K = 60
RARE_MIN_LEN = 5    # 이 글자 수 이상인 한글 낱말만 본다 ("고객정보" 같은 짧은 말은 흔하다)
RARE_MAX_DF = 3     # 이 수 이하의 청크에만 든 낱말을 드문 낱말로 본다
_TAIL = ("에서는", "으로는", "에서", "으로", "에는", "은", "는", "이", "가", "을", "를", "에", "의", "도", "로", "와", "과", "만")


def rare_terms(query: str) -> list[str]:
    """질문의 긴 한글 낱말 (끝에 붙은 조사는 뗀 것도 함께)."""
    out = []
    for run in _HANGUL.findall(query):
        forms = [run] + [run[: -len(t)] for t in _TAIL if run.endswith(t)]
        out.extend(f for f in forms if len(f) >= RARE_MIN_LEN and f not in out)
    return out


def tokens(text: str) -> list[str]:
    """글 → 낱말 목록 (같은 낱말이 여러 번 나오면 여러 번)."""
    out = [f"제{m[1]}조" + (f"의{m[2]}" if m[2] else "") for m in _ARTICLE.finditer(text)]
    for run in _HANGUL.findall(text):
        out.extend(run[i:i + 2] for i in range(len(run) - 1))
        if len(run) > 2:
            out.append(run)   # 붙은 글 전체도 한 낱말로: "예금규정"이 "입출금이자유로운예금규정"보다 정확히 맞으면 점수를 더 받게
    out.extend(w.lower() for w in _ALNUM.findall(text) if len(w) > 1 or w.isdigit())
    return out


class KeywordIndex:
    """청크 글 → BM25 색인. entries = (chunk_id, doc_id, 글)."""

    def __init__(self, entries: Iterable[tuple]) -> None:
        """entries = (chunk_id, doc_id, 글) 또는 (chunk_id, doc_id, 글, 문서 제목, 조 경로[목록]).
        제목·조 경로를 주면 "예금규정 제37조" 처럼 문서와 조 번호로 묻는 질문에 그 조를 찾는다 (article_exact)."""
        self.chunk_ids: list[int] = []
        self.doc_ids: list[int] = []
        self.lengths: list[int] = []
        self.postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
        self.texts: list[str] = []   # 드문 낱말을 글자 그대로 찾을 때 (띄어쓰기는 뺀 글)
        self.names: list[list[str]] = []   # 문서를 부르는 이름들 (제목 뒤쪽 낱말 묶음, 띄어쓰기 뺌)
        self.articles: list[str] = []      # 청크가 속한 조 ("제37조", 없으면 "")
        for pos, entry in enumerate(entries):
            chunk_id, doc_id, text = entry[:3]
            title, heading = (entry[3], entry[4]) if len(entry) >= 5 else ("", [])
            self.names.append(doc_names(title or ""))
            self.articles.append(own_article(heading or []))
            self.texts.append("".join(text.split()))
            counts = Counter(tokens(text))
            self.chunk_ids.append(chunk_id)
            self.doc_ids.append(doc_id)
            self.lengths.append(sum(counts.values()))
            for term, tf in counts.items():
                self.postings[term].append((pos, tf))
        n = len(self.chunk_ids)
        self.average = sum(self.lengths) / n if n else 0.0
        self.idf = {t: math.log(1 + (n - len(p) + 0.5) / (len(p) + 0.5)) for t, p in self.postings.items()}

    def __len__(self) -> int:
        return len(self.chunk_ids)

    def search(self, query: str, n: int, doc_ids: Iterable[int] | None = None) -> list[tuple[int, float]]:
        """질문과 낱말이 겹치는 청크 상위 n개 (chunk_id, 점수). doc_ids 를 주면 그 문서 안에서만."""
        allowed = set(doc_ids) if doc_ids is not None else None
        scores: dict[int, float] = defaultdict(float)
        for term in set(tokens(query)):
            idf = self.idf.get(term)
            if idf is None:
                continue
            for pos, tf in self.postings[term]:
                if allowed is not None and self.doc_ids[pos] not in allowed:
                    continue
                norm = tf + K1 * (1 - B + B * self.lengths[pos] / self.average)
                scores[pos] += idf * tf * (K1 + 1) / norm
        top = heapq.nlargest(n, scores.items(), key=lambda item: item[1])
        return [(self.chunk_ids[pos], score) for pos, score in top]


    def rare_exact(self, query: str, doc_ids: Iterable[int] | None = None) -> list[int]:
        """질문의 긴 낱말이 글자 그대로 든 청크가 1~RARE_MAX_DF 개뿐이면 그 청크들 (chunk_id). 없으면 []."""
        allowed = set(doc_ids) if doc_ids is not None else None
        found: list[int] = []
        for term in rare_terms(query):
            hits = [pos for pos, text in enumerate(self.texts) if term in text]   # 전체 청크 기준으로 드문지 본다
            if not 1 <= len(hits) <= RARE_MAX_DF:
                continue
            for pos in hits:
                cid = self.chunk_ids[pos]
                if (allowed is None or self.doc_ids[pos] in allowed) and cid not in found:
                    found.append(cid)
        return found

    def article_exact(self, query: str, doc_ids: Iterable[int] | None = None) -> list[int]:
        """질문이 문서 이름과 조 번호를 함께 말하면 ("예금규정 제37조가 뭐야?") 그 문서의 그 조 청크들. 없으면 [].
        문서 이름 없이 조 번호만 있으면 문서마다 같은 번호가 있어 고르지 않는다.
        이름이 여럿 맞으면 가장 길게 맞은 문서만 ("외화예금규정 제13조"는 외화예금규정, 예금규정 아님)."""
        wanted = {f"제{m[1]}조" + (f"의{m[2]}" if m[2] else "") for m in _ARTICLE.finditer(query)}
        if not wanted:
            return []
        allowed = set(doc_ids) if doc_ids is not None else None
        q = "".join(query.split())
        matched = {pos: max((len(n) for n in self.names[pos] if n in q), default=0)
                   for pos in range(len(self.chunk_ids)) if self.articles[pos] in wanted}
        best = max(matched.values(), default=0)
        return [self.chunk_ids[pos] for pos, size in matched.items()
                if size and size == best and (allowed is None or self.doc_ids[pos] in allowed)]


def doc_names(title: str) -> list[str]:
    """문서 제목 → 질문에서 그 문서를 부를 수 있는 이름들: 뒤쪽 낱말 1개, 2개, … 를 붙인 것 (띄어쓰기 뺌).
    "기업은행 예금규정" → ["예금규정", "기업은행예금규정"]. 세 글자 미만 이름은 뺀다 (흔한 말과 겹친다)."""
    words = title.split()
    names = ["".join(words[-n:]) for n in range(1, len(words) + 1)]
    return [n for n in names if len(n) >= 3]


def own_article(heading: Iterable[str]) -> str:
    """조 경로(장 > 절 > 조)에서 청크가 속한 조 ("제37조(사고신고의 철회)" → "제37조"). 없으면 ""."""
    for part in reversed(list(heading)):
        m = re.match(r"\s*제\s*(\d{1,3})\s*조(?:\s*의\s*(\d{1,2}))?", part)
        if m:
            return f"제{m[1]}조" + (f"의{m[2]}" if m[2] else "")
    return ""


def rrf(*rankings: list[int], weights: list[float] | None = None, k: int = RRF_K) -> list[int]:
    """여러 순위(앞이 1등) → 합친 순위. weights = 순위마다 곱할 값 (없으면 모두 1).
    점수가 같으면 앞 순위(먼저 준 목록)의 순서를 따른다."""
    weights = weights or [1.0] * len(rankings)
    score: dict[int, float] = {}
    for ranking, weight in zip(rankings, weights, strict=True):
        for rank, item in enumerate(ranking, start=1):
            score[item] = score.get(item, 0.0) + weight / (k + rank)
    return sorted(score, key=lambda item: -score[item])
