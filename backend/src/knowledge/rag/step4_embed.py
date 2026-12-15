# -*- coding: utf-8 -*-
"""4단계 임베딩: KURE-v3 로 벡터 만들기 (RAG 재실험 2-1, 실험과 같은 방식).

조각 = 'passage: ' + 청커의 embed_text(경로 + 본문), 질문 = 'query: ' + 질문. 마지막 층 평균 풀링 → L2 정규화. 차원 2048 (chunk.embedding halfvec(2048)).
core.tools.db_docs.DbSearchDocsTool 의 embedder 로도 쓸 수 있다 (embed_query).
"""
from __future__ import annotations

from knowledge.rag import settings


class KureEmbedder:
    def __init__(self, model_path=None, device: str | None = None):
        import torch
        from transformers import AutoModel, AutoTokenizer
        path = model_path or settings.embedding_model_path()
        self.device = device or settings.device()
        self.torch = torch
        self.tok = AutoTokenizer.from_pretrained(path)
        dtype = torch.bfloat16 if self.device.startswith("cuda") else torch.float32
        self.model = AutoModel.from_pretrained(path, dtype=dtype).to(self.device).eval()

    def _embed(self, texts: list[str], prefix: str, max_len: int, batch: int = 16) -> list[list[float]]:
        torch = self.torch
        order = sorted(range(len(texts)), key=lambda i: -len(texts[i]))
        out: list = [None] * len(texts)
        with torch.no_grad():
            for s in range(0, len(order), batch):
                idx = order[s:s + batch]
                enc = self.tok([prefix + texts[i] for i in idx], padding=True, truncation=True,
                               max_length=max_len, return_tensors="pt").to(self.device)
                h = self.model(**enc).last_hidden_state.float()
                m = enc["attention_mask"].unsqueeze(-1).float()
                v = torch.nn.functional.normalize((h * m).sum(1) / m.sum(1), dim=-1).cpu().tolist()
                for j, i in enumerate(idx):
                    out[i] = v[j]
        return out

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return self._embed(texts, "passage: ", settings.EMBED_MAX_LEN)

    def embed_query(self, text: str) -> list[float]:
        return self._embed([text], "query: ", settings.QUERY_MAX_LEN, batch=1)[0]
