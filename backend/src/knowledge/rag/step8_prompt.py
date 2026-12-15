# -*- coding: utf-8 -*-
"""8단계 LLM 에 넘기기: 조각 8개를 "[조각 1~8]"로 번호 붙여 질문과 함께 메시지로 만든다 (RAG 재실험 3-2·3-6과 같은 프롬프트).

LLM 은 8개를 모두 읽고 답한다 — 답이 되는 내용이 있으면 그 조각을 근거로, 없으면 "문서에서 찾을 수 없습니다."
실험 설정: 온도 0, 라온 생각 끔.
"""
from __future__ import annotations

from knowledge.rag.step3_title import display_text

SYSTEM = ("당신은 은행 직원의 질문에 답하는 도우미입니다. 아래 [문서 조각]에 있는 내용만 근거로 한국어로 짧게 답하세요. "
          "조각에 답이 없으면 추측하지 말고 \"문서에서 찾을 수 없습니다.\"라고만 답하세요.")
NOT_FOUND = "문서에서 찾을 수 없습니다."


def context_text(rows: list[dict]) -> str:
    return "\n\n".join(f"[조각 {i}] (문서: {r.get('title') or r.get('file_name') or ''})\n{display_text(r.get('heading_path'), r['content'])}"
                       for i, r in enumerate(rows, 1))


def build_messages(question: str, rows: list[dict]) -> list[dict]:
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": f"[문서 조각]\n{context_text(rows)}\n\n[질문]\n{question}"}]
