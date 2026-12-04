# -*- coding: utf-8 -*-
"""낱말 검색(BM25)과 순위 합치기(RRF). 하이브리드 검색에서 벡터 검색이 놓치는 정확한 낱말을 찾는다.

벡터 검색은 뜻이 비슷한 글을 잘 찾지만, 서식 이름("유언서검인조서")·조 번호("제14조")·약어("AML")처럼
글자가 그대로 맞아야 하는 질문에서 엉뚱한 조항을 앞에 둘 때가 있다. 그래서 낱말이 겹치는 순위를 따로 만들어 합친다.

- 낱말 나누기: 한국어는 조사가 붙어 띄어쓰기로 자르면 안 맞으므로 한글은 두 글자 묶음(바이그램)으로,
  영문·숫자는 그대로, 조 번호는 "제14조"·"14조"·"제37조의 4" 모두 한 낱말("제14조", "제37조의4")로 만든다.
  형태소 분석기 없이 표준 라이브러리만 쓴다.
- 점수: BM25 (k1 = 1.2, b = 0.75). 질문에만 있는 말투("알려줘")는 문서에 없어서 점수에 안 들어간다.
- 합치기: RRF (각 순위에서 가중치 / (60 + 순위)를 더한다). 점수 단위가 다른 두 검색을 합칠 때 흔히 쓰는 방법.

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

    def __init__(self, entries: Iterable[tuple[int, int, str]]) -> None:
        self.chunk_ids: list[int] = []
        self.doc_ids: list[int] = []
        self.lengths: list[int] = []
        self.postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for pos, (chunk_id, doc_id, text) in enumerate(entries):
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


def rrf(*rankings: list[int], weights: list[float] | None = None, k: int = RRF_K) -> list[int]:
    """여러 순위(앞이 1등) → 합친 순위. weights = 순위마다 곱할 값 (없으면 모두 1).
    점수가 같으면 앞 순위(먼저 준 목록)의 순서를 따른다."""
    weights = weights or [1.0] * len(rankings)
    score: dict[int, float] = {}
    for ranking, weight in zip(rankings, weights, strict=True):
        for rank, item in enumerate(ranking, start=1):
            score[item] = score.get(item, 0.0) + weight / (k + rank)
    return sorted(score, key=lambda item: -score[item])
