# -*- coding: utf-8 -*-
"""6단계 벡터 검색: 질문 벡터 → 사용자가 볼 수 있는 조각 중 코사인 거리가 가까운 10개 (RAG 재실험 2-5).

권한(보안등급·공개 범위·에이전트 고정 문서)과 문서 상태 조건은 knowledge.retrieval.search_chunks 를 그대로 쓴다.
질문은 원문 그대로(다시 쓰기·HyDE 안 씀), 낱말 검색·하이브리드 안 씀.
"""
from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy.ext.asyncio import AsyncSession

from knowledge.rag import settings
from knowledge.retrieval import search_chunks


async def vector_search(session: AsyncSession, qvec: list[float], *, dept_id: int | None, security_grade: int,
                        job: str | None = None, doc_ids: Iterable[int] | None = None,
                        k: int = settings.SEARCH_K) -> list[dict]:
    return await search_chunks(session, qvec, dept_id=dept_id, security_grade=security_grade, k=k, job=job, doc_ids=doc_ids)
