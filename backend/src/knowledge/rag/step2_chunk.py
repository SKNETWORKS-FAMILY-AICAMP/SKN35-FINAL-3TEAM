# -*- coding: utf-8 -*-
"""2단계 청킹: 파서 구조 JSON(elements) → 팀 저장소 구조 청커(knowledge.ingestion.chunkers, 종원) 조각.

- 조 하나 = 한 조각이 기본. 512 토큰을 넘으면 나누고, 64 토큰보다 짧으면 이웃과 합친다.
- 표는 행 묶음으로 나누고 머리행을 반복한다. 각주는 해당 조각에 붙인다.
- 조각마다 '문서 제목 > 장 > 조' 경로(heading)와 임베딩용 글(embed_text = 경로 + 본문, 표는 행을 풀어 쓴 글)이 같이 나온다.

12/15 청커 비교(개발 705, 리랭커 8, 라온 생각 끔)로 실험 구조 512 청커에서 바꿈:
  정답 74.5 vs 72.0 · 위험한 답 35 vs 44 · LLM 에 넘기는 글 2584 vs 3377 토큰 (차이는 우연 범위, 규칙상 '나쁘지 않으면 저장소 것').
"""
from __future__ import annotations

from dataclasses import dataclass

from knowledge.rag import settings


@dataclass
class Piece:
    index: int
    content: str          # 조각 본문 → chunk.content
    heading: list[str]    # [문서 제목, 장, 조 …] → chunk.heading_path
    embed_text: str       # 임베딩에 넣는 글 (청커가 만든 경로 + 본문)
    page: int | None      # → chunk.page (HWP/HWPX 는 쪽이 없어 None)
    tokens: int
    kind: str             # text / list / mixed / table


def chunk_parsed(parsed: dict) -> list[Piece]:
    """parsed = ParseResult.to_dict(include_docling=False) (doc_file 'parsed' 에 보관하는 JSON)."""
    from knowledge.ingestion.chunkers import Config, chunk_document
    out = []
    for c in chunk_document(parsed, Config(max_tokens=settings.CHUNK_TOKENS, min_tokens=settings.CHUNK_MIN_TOKENS)):
        heading = [t for t in [c["doc_title"], *c["heading_path"]] if t]
        out.append(Piece(c["chunk_index"], c["content"], heading, c["embed_text"], c["page"], c["tokens"], c["kind"]))
    return out
