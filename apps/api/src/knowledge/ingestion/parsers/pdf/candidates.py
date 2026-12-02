# -*- coding: utf-8 -*-
"""후보 층: 표 후보의 공통 모양 (설계: 파서 구조 정리 2단계, 2026-12-01).

후보 생성기는 근거(읽기 층 evidence)만 보고 표 후보를 낸다 — DoclingDocument 를 고치지 않는다.
  칸 클립      clip_tables.clip_candidates      (근거 순위 1: 원본 칸 경계)
  엄격 선 격자 line_tables.line_candidates      (2: 그려진 선)          source="line"
  규칙선       rule_tables.rule_candidates      (2: 그려진 괘선)        source="rule"
  늘려 만들기  line_tables.line_candidates      (3: 선 + 추정)          source="line_greedy"
  모델 보정    table_spans.model_candidates     (4: 모델 추정 + 선으로 병합 되살리기) source="model_spans"
지금(2단계)은 고르기·반영이 예전 apply_* 함수 안에 그대로 있다 — 후보를 받아 예전과 같은 순서·규칙으로 쓴다.
4단계에서 고르기(arbiter)가 순위표로 후보를 고른다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

RANK = {"clip": 1, "line": 2, "rule": 2, "line_greedy": 3, "model_spans": 4, "model": 4}


@dataclass
class TableCandidate:
    source: str                      # clip · line · line_greedy · rule · model_spans
    page: int                        # 첫 쪽
    box: tuple | None                # 첫 쪽 자리 (l, t, r, b) 왼쪽 위 원점. kordoc 원본처럼 모르면 None
    data: object | None              # TableData. 만들 수 없었으면 None (이유는 why)
    pages: list = field(default_factory=list)   # 여러 쪽 후보(칸 클립 조각 잇기)의 쪽 목록. 한 쪽이면 빈 목록
    flags: dict = field(default_factory=dict)   # virtual_edges · continues · unframed …
    why: str = ""                    # data 가 None 인 이유 (기록용)
    raw: dict = field(default_factory=dict, repr=False)  # 생성기 고유 정보 (선 묶음 등) — 지금 고르기 규칙이 쓴다
    model: object | None = field(default=None, repr=False)  # 모델 후보면 그 Docling 표 객체
    build: object | None = field(default=None, repr=False)  # data 를 처음 쓸 때 만드는 함수 (선 격자처럼 계산이 큰 후보)

    @property
    def rank(self) -> int:
        return RANK.get(self.source, 9)

    def get_data(self):
        """칸 구조. build 가 있으면 처음 부를 때 한 번 만든다 — 예전처럼 '필요할 때만' 계산해 동작·비용을 같게 둔다."""
        if self.data is None and self.build is not None:
            self.data, self.build = self.build(), None
        return self.data

    @classmethod
    def from_dict(cls, d: dict, source: str = "clip") -> "TableCandidate":
        """예전 사전 모양 {page, box, data, pages, continues, unframed} → 후보 (실험 코드·테스트 호환)."""
        flags = {k: d[k] for k in ("continues", "unframed") if k in d}
        return cls(source=source, page=d["page"], box=d.get("box"), data=d.get("data"), pages=list(d.get("pages") or []),
                   flags=flags)
