# -*- coding: utf-8 -*-
"""7단계 리랭커: KURE-Reranker-nano 가 질문과 후보 10개를 하나씩 같이 읽고 점수를 매겨 다시 줄 세운 뒤 위에서 8개 (RAG 재실험 3-3).

입력 = (질문, "문서 제목 > 장 > 조\\n조각 본문"). 벡터 검색과 달리 질문과 조각을 함께 읽어 1등 정확도가 오른다(개발 Hit@1 68.8 → 74.8).
CPU 에서 질문당 약 2.7초(후보 10개, 실험 측정).
"""
from __future__ import annotations

from knowledge.rag import settings
from knowledge.rag.step3_title import display_text
from knowledge.retrieval import plain_name


def path_of(row: dict) -> list[str]:
    """[문서 제목, 장, 조 …]. 내규는 heading_path 가 제목으로 시작하지만 화면에서 올린 문서는 제목이 없어 앞에 붙인다."""
    title, path = row.get("title") or "", list(row.get("heading_path") or [])
    names = [plain_name(title), plain_name(path[0])] if path else []
    if names and all(names) and (names[0] in names[1] or names[1] in names[0]):
        return path
    return [title, *path]


class KureReranker:
    def __init__(self, model_path=None, device: str | None = None):
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer
        path = model_path or settings.reranker_model_path()
        self.device = device or settings.device()
        self.torch = torch
        self.tok = AutoTokenizer.from_pretrained(path)
        dtype = torch.bfloat16 if self.device.startswith("cuda") else torch.float32
        self.model = AutoModelForSequenceClassification.from_pretrained(path, dtype=dtype).to(self.device).eval()

    def scores(self, question: str, texts: list[str]) -> list[float]:
        if not texts:
            return []
        with self.torch.no_grad():
            enc = self.tok([question] * len(texts), texts, padding=True, truncation="only_second",
                           max_length=settings.RERANK_MAX_LEN, return_tensors="pt").to(self.device)
            return self.model(**enc).logits.view(-1).float().cpu().tolist()

    def rerank(self, question: str, rows: list[dict], keep: int = settings.KEEP_K) -> list[dict]:
        """rows: step6 결과(title·content 있음). 점수 높은 순으로 keep 개, 각 행에 rerank_score 를 붙여 돌려준다."""
        s = self.scores(question, [display_text(path_of(r), r["content"]) for r in rows])
        order = sorted(range(len(rows)), key=lambda i: -s[i])[:keep]
        return [{**rows[i], "rerank_score": s[i]} for i in order]
