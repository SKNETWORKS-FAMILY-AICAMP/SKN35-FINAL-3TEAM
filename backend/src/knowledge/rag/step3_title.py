# -*- coding: utf-8 -*-
"""3단계 경로 붙이기: 조각 앞에 '문서 제목 > 장 > 조' 한 줄을 붙인 글을 만든다.

chunk.content 는 본문 그대로 두고, 리랭커와 LLM 에 넘기는 글만 "경로\\n본문" 으로 한다 (청커 비교 실험과 같음).
임베딩은 청커가 만든 embed_text 를 쓴다(step2).
"""
from __future__ import annotations


def heading_line(heading: list[str] | None) -> str:
    return " > ".join(x for x in (heading or []) if x)


def display_text(heading: list[str] | None, content: str) -> str:
    line = heading_line(heading)
    return f"{line}\n{content}" if line else content
