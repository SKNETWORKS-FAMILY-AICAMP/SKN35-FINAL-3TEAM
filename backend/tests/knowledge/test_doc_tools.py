"""에이전트 문서 검색 툴: 고정 문서(RunContext.knowledge)가 검색 범위가 되고, 리랭커가 있으면 후보를 다시 줄 세운다."""

import json

from langchain.tools import ToolRuntime

from core.run_context import RunContext, knowledge_of
from core.tools import db_docs
from core.tools.db_docs import DbSearchDocsTool
from core.tools.registry import as_langchain_tool
from permission.contracts import Principal

PRINCIPAL = Principal(user_id="u1", roles=("member",), attributes={"security_grade": 2, "dept_id": 1})


class Embedder:
    def embed_query(self, text):
        return [0.0]


class Reverse:
    """후보를 거꾸로 줄 세우는 가짜 리랭커."""

    def rerank(self, question, rows, keep):
        return [{**r, "rerank_score": float(i)} for i, r in enumerate(reversed(rows))][:keep]


def _rows(k):
    return [{"chunk_id": i, "doc_id": 10 + i, "title": f"문서{i}", "content": "본문", "heading_path": [],
             "chunk_index": 0, "page": None, "score": 1 - i / 10} for i in range(k)]


async def _search(tool, knowledge):
    runtime = ToolRuntime(state={}, context=RunContext(PRINCIPAL, session_id="s", knowledge=knowledge), config={},
                          stream_writer=None, tool_call_id="c1", store=None)
    message = await as_langchain_tool(tool).coroutine(runtime=runtime, query="연차")
    return json.loads(message.content)


async def test_pinned_knowledge_limits_search_and_reranker_reorders(monkeypatch):
    seen = []

    async def search_chunks(session, qvec, *, k, doc_ids, **access):
        seen.append((k, doc_ids))
        return _rows(k)

    class Session:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *exc):
            return False

    import knowledge.retrieval as retrieval
    monkeypatch.setattr(retrieval, "search_chunks", search_chunks)
    plain = DbSearchDocsTool(Embedder(), session_factory=Session, top_k=3)
    reranked = DbSearchDocsTool(Embedder(), session_factory=Session, top_k=3, candidates=5, reranker=Reverse())

    assert len((await _search(plain, None))["matches"]) == 3
    data = await _search(reranked, knowledge_of({"knowledge": [12, 13]}))
    assert seen == [(3, None), (5, [12, 13])]
    assert [m["chunk_id"] for m in data["matches"]] == ["4", "3", "2"] and data["search_backend"] == "db_vector_rerank"


def test_doc_tools_need_embedding_model_path(monkeypatch):
    monkeypatch.delenv("EMBEDDING_MODEL_PATH", raising=False)
    assert db_docs.doc_tools_from_env() == (None, None)
    assert knowledge_of({"knowledge": []}) is None and knowledge_of({}) is None
