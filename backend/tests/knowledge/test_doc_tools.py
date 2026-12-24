"""에이전트 문서 검색 툴: 고정 문서(RunContext.knowledge)가 검색 범위가 되고, 리랭커가 있으면 후보를 다시 줄 세운다."""

import json

from langchain.tools import ToolRuntime

from core.run_context import RunContext, knowledge_of
from core.tools import db_docs
from core.tools.db_docs import DbSearchDocsTool
from core.tools.registry import as_langchain_tool
from permission.contracts import Principal, ToolCall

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


async def test_named_document_that_is_missing_is_said_so(monkeypatch):
    """직원이 말한 이름의 문서가 없으면 결과에 적는다. 모델이 짐작해 채운 이름은 쓰지 않는다."""
    import knowledge.retrieval as retrieval
    asked = []

    async def search_chunks(session, qvec, **scope):
        return _rows(2)

    async def has_document(session, name, **scope):
        asked.append(name)
        return name == "여비지급규정"

    class Session:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(retrieval, "search_chunks", search_chunks)
    monkeypatch.setattr(retrieval, "has_document", has_document)
    tool = DbSearchDocsTool(Embedder(), session_factory=Session, top_k=2)

    async def run(question, document, query="적을 내용"):
        call = ToolCall("c", "search_doc", {"document": document, "query": query}, PRINCIPAL, "s",
                        context={"question": question})
        return (await tool.run(call)).data

    missing = await run("'예외 승인 기록' 문서에 뭘 적어?", "예외 승인 기록")
    assert "'예외 승인 기록'" in missing["note"] and missing["query"] == "예외 승인 기록 적을 내용" and missing["matches"]
    only_name = await run("'여비지급규정' 내용 알려줘", "여비지급규정", query="")  # 문서 이름만 말하면 이름으로 찾는다
    assert only_name["query"] == "여비지급규정" and only_name["matches"] and "note" not in only_name
    asked.remove("여비지급규정")
    assert "note" not in await run("여비지급규정에서 일비가 얼마야?", "여비지급규정")
    guessed = await run("출장 가면 얼마 줘?", "출장비규정")
    assert "note" not in guessed and guessed["query"] == "적을 내용"
    assert asked == ["예외 승인 기록", "여비지급규정"]
