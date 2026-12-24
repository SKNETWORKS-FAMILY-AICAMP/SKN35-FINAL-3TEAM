"""사내 문서 검색·원문 열람을 팀 DB(PostgreSQL + pgvector)에서 하는 도구 (search_doc, get_doc_chunk).

- 검색: 질문 → KURE-v3 질문 벡터 → 볼 수 있는 청크만 뜻이 가까운 순 (knowledge.retrieval)
  mode="hybrid" 이면 낱말(BM25) 순위도 합친다 — 서식 이름·조 번호처럼 글자가 맞아야 하는 질문용 (DOC_SEARCH_MODE)
- 권한: 하네스 can_read_chunk 와 같은 규칙을 SQL 에서 먼저 건다
  (보안등급 사용자 ≥ 청크, scope 'company' 는 누구나, 'dept' 는 같은 dept_id 만)
- 에이전트 고정 문서: 에이전트에 문서를 고정했으면 그 문서 안에서만 찾고 읽는다 (고정 ∩ 볼 수 있는 문서).
  고정 목록은 서버에서 연결한 pinned_docs(agent_id)로 받는다.
- 개인 문서(내가 '내 문서'에 올린 것·나에게 공유된 것)는 실행자가 볼 수 있을 때만 찾는다 (attachments.knowledge_docs).
  고정했으면 고정한 것 안에서, 고정하지 않았으면 사내 문서와 함께 찾는다. 결과의 source 로 둘을 구분한다.
- 서버가 뜰 때 doc_tools_from_env() 로 만들어 build_tools(doc_tools=...) 에 넘긴다.
"""
from __future__ import annotations

import asyncio
import json
import threading

from core.tools.contracts import ToolResult, ToolSpec
from permission.contracts import ToolCall

DEFAULT_TOP_K = 5  # 검색 실험: 정답이 99% 이상 들어오는 가장 작은 k
SEARCH_MODES = ("vector", "hybrid")
PREVIEW_LENGTH = 500

# 직원이 이름을 말한 문서가 없을 때 결과에 붙이는 말. 없으면 모델이 뜻이 가까운 다른 문서의 내용을 그 문서의 내용이라고 답한다
NO_DOCUMENT_NOTE = ("'{name}'이라는 이름의 문서는 찾지 못했습니다(없거나 볼 수 없는 문서). matches는 이름이 다른 문서이고 '{name}'의 내용이 아닙니다. "
                    "'{name}'에 무엇이 적혀 있는지 물은 것이면 찾지 못했다고 답하고, 내용을 물은 것이면 matches로 답하세요.")

SEARCH_DOC_SPEC = ToolSpec(
    name="search_doc",
    display_name="내규·지침 검색",
    effect="read",
    domain="문서",
    description=(
        "검색어와 관련된 내규·지침 조문과 사용자의 내 문서함 문서(직접 올린 것·공유받은 것)를 찾아 "
        "문단 앞부분(preview, 최대 500자)을 반환합니다. source 가 '개인 문서'이면 사내 규정이 아니라 사용자 문서입니다. "
        "환율·금리 같은 시장 수치나 고객·대출 데이터는 없고, 문서와 내규 문장만 찾습니다. "
        "is_truncated가 false이면 preview는 해당 문단 전체입니다. "
        "미리보기로 답할 수 있으면 제목과 위치를 내부 근거로 사용해 바로 답하세요. 위치의 내부 조각 식별자(예: S-20)나 별표·부록 표기는 답변에 그대로 복사하지 말고, 사용자가 정확한 위치를 요청한 경우에만 자연어 인용으로 정리하세요. "
        "긴 문단의 나머지 내용이 필요하면 chunk_id로 get_doc_chunk를 호출하세요."
    ),
    parameters={
        "type": "object",
        "properties": {
            # 필수로 둔다: 선택 칸이면 라온이 채우지 않는다. 기본값이 있어 워크플로 화면에서는 비워도 된다
            "document": {"type": "string", "default": "", "description": "사용자가 말한 문서 이름 그대로. "
                                                          "문서 이름을 말하지 않았으면 빈 글(\"\")"},
            "query": {"type": "string", "description": "예시 : 서류 반려"},
        },
        "required": ["document", "query"],
    },
)

READ_DOC_SPEC = ToolSpec(
    name="get_doc_chunk",
    display_name="내규 조문 열람",
    effect="read",
    domain="문서",
    description="검색에서 찾은 조문의 원문 전체를 열람합니다. 검색 결과의 chunk_id를 넘기세요.",
    parameters={
        "type": "object",
        "properties": {"chunk_id": {"type": "string", "description": "검색 결과에 포함된 문단 ID"}},
        "required": ["chunk_id"],
    },
)


class BackgroundModel:
    """모델(KURE-v3 임베더·리랭커)을 서버가 뜰 때 다른 스레드에서 미리 올린다
    (CPU 로딩 약 24초 → 첫 검색이 툴 시간 제한에 걸리지 않게).

    factory 는 실제 모델을 만드는 함수 (예: lambda: KureEmbedder()). 메서드는 로딩이 끝날 때까지 기다린 뒤 그대로 부른다.
    """

    def __init__(self, factory) -> None:
        self._factory = factory
        self._ready = threading.Event()
        self._embedder = None
        self._error: BaseException | None = None
        threading.Thread(target=self._load, name="embedder-load", daemon=True).start()

    def _load(self) -> None:
        try:
            self._embedder = self._factory()
        except BaseException as e:  # 로딩 실패는 검색 때 알린다
            self._error = e
        finally:
            self._ready.set()

    def _model(self):
        self._ready.wait()
        if self._error is not None:
            raise RuntimeError(f"모델을 불러오지 못했습니다: {self._error}")
        return self._embedder

    def embed_query(self, text: str) -> list[float]:
        return self._model().embed_query(text)

    def rerank(self, question: str, rows: list[dict], keep: int) -> list[dict]:
        return self._model().rerank(question, rows, keep)


BackgroundEmbedder = BackgroundModel  # 예전 이름


def _location(row: dict) -> str:
    """하네스 결과의 location: 문서 안 위치 ("제2장 … > 제12조 …"), 없으면 쪽, 그것도 없으면 몇 번째 문단."""
    # 파서가 FAQ 본문 전체를 제목으로 오인한 경우, 이를 조항/위치처럼 인용하지 않는다.
    path = [p for p in row.get("heading_path") or []
            if isinstance(p, str) and p and len(p) <= 100 and "\n" not in p and p != row.get("title")]
    if path:
        return " > ".join(path)
    if row.get("page"):
        return f"{row['page']}쪽"
    return f"{row['chunk_index'] + 1}번째 문단" if row.get("chunk_index") is not None else ""


def _source(row: dict) -> str:
    """검색 결과가 사내 문서인지 개인 문서인지 (모델이 사내 규정과 개인 문서를 섞어 말하지 않게)."""
    return "개인 문서" if row.get("scope") == "personal" else "사내 문서"


def _said_name(call: ToolCall) -> str:
    """직원이 실제로 말한 문서 이름. 모델이 짐작해 채운 이름(직원의 말에 없는 것)은 쓰지 않는다."""
    from knowledge.retrieval import plain_name

    name = call.arguments.get("document")
    if not isinstance(name, str) or not plain_name(name):
        return ""
    words = [call.context.get("question") or "", *(call.context.get("earlier") or [])]
    return name.strip() if any(plain_name(name) in plain_name(said) for said in words) else ""


def _session_factory():
    from db.engine import session_scope
    return session_scope()


async def _no_pins(agent_id: str | None) -> list[int] | None:
    return None


class _PinnedScope:
    """에이전트 고정 문서 → 검색 범위. None = 고정 안 함(볼 수 있는 문서 전체).
    실행 중인 spec 의 고정 문서(RunContext.knowledge → call.context['knowledge'])가 있으면 그것을 쓴다."""
    pinned_docs = staticmethod(_no_pins)

    async def _scope(self, call: ToolCall) -> list[int] | None:
        if "knowledge" in call.context:
            return list(call.context["knowledge"])
        return await self.pinned_docs(call.agent_id)

    @staticmethod
    def _personal(call: ToolCall, access):
        """실행자가 볼 수 있는 개인 문서 조건 (내 문서 + 나에게 공유된 것. 내 채팅 첨부는 빼고 parse_doc 으로만 읽는다)."""
        from app.services.attachments import knowledge_docs
        return knowledge_docs(call.principal.user_id, access.dept_id, access.security_grade, access.dept_ids,
                              dict(access.dept_grades))


class DbSearchDocsTool(_PinnedScope):
    spec = SEARCH_DOC_SPEC

    def __init__(self, embedder, *, session_factory=_session_factory, top_k: int = DEFAULT_TOP_K,
                 pinned_docs=None, mode: str = "vector", reranker=None, candidates: int | None = None) -> None:
        """reranker 를 주면 candidates 개를 찾아 질문과 함께 다시 읽혀 위에서 top_k 개만 돌려준다 (RAG 7단계)."""
        if mode not in SEARCH_MODES:
            raise ValueError(f"검색 방식은 {SEARCH_MODES} 중 하나여야 합니다: {mode!r}")
        self.embedder = embedder
        self.reranker = reranker
        self.candidates = max(candidates or top_k, top_k)
        self.session_factory = session_factory
        self.top_k = top_k
        self.mode = mode
        if pinned_docs is not None:
            self.pinned_docs = pinned_docs

    async def run(self, call: ToolCall) -> ToolResult:
        from knowledge.retrieval import has_document, hybrid_search, plain_name, principal_access, search_chunks

        query = call.arguments.get("query")
        if not isinstance(query, str):
            return ToolResult(call.call_id, False, "검색어를 문자열로 입력해 주세요.")
        query = query.strip()
        if not query:
            return ToolResult(call.call_id, False, "검색어를 입력해 주세요.")

        name = _said_name(call)
        if name and plain_name(name) not in plain_name(query):  # 문서 이름을 따로 넘기면 검색어에서 빠진다
            query = f"{name} {query}"
        access = principal_access(call.principal)
        rows: list[dict] = []
        named = True
        if access is not None:
            try:
                doc_ids = await self._scope(call)
                personal = self._personal(call, access)
                qvec = await asyncio.to_thread(self.embedder.embed_query, query)
                k = self.candidates if self.reranker is not None else self.top_k
                async with self.session_factory() as session:
                    scope = dict(**access._asdict(), k=k, doc_ids=doc_ids, personal=personal)
                    if self.mode == "hybrid":
                        rows = await hybrid_search(session, query, qvec, **scope)
                    else:
                        rows = await search_chunks(session, qvec, **scope)
                    if name:
                        named = await has_document(session, name, **access._asdict(), doc_ids=doc_ids, personal=personal)
                if self.reranker is not None and rows:
                    rows = [{**r, "score": r["rerank_score"]} for r in
                            await asyncio.to_thread(self.reranker.rerank, query, rows, self.top_k)]
            except Exception:
                return ToolResult(call.call_id, False, "문서 검색을 할 수 없습니다. 잠시 뒤 다시 시도해 주세요.")

        matches = [{
            "doc_id": str(r["doc_id"]),
            "chunk_id": str(r["chunk_id"]),
            "title": r["title"],
            "source": _source(r),
            "location": _location(r),
            "preview": r["content"][:PREVIEW_LENGTH],
            "is_truncated": len(r["content"]) > PREVIEW_LENGTH,
            "score": r["score"],
        } for r in rows]
        backend = f"db_{self.mode}" + ("_rerank" if self.reranker is not None else "")
        payload = {"query": query, **({} if named else {"note": NO_DOCUMENT_NOTE.format(name=name)}),
                   "matches": matches, "search_backend": backend}
        return ToolResult(call.call_id, True, json.dumps(payload, ensure_ascii=False), data=payload)


class DbReadDocTool(_PinnedScope):
    spec = READ_DOC_SPEC

    def __init__(self, *, session_factory=_session_factory, pinned_docs=None) -> None:
        self.session_factory = session_factory
        if pinned_docs is not None:
            self.pinned_docs = pinned_docs

    async def run(self, call: ToolCall) -> ToolResult:
        from knowledge.retrieval import get_chunk, principal_access

        chunk_id = call.arguments.get("chunk_id")
        if not isinstance(chunk_id, str):
            return ToolResult(call.call_id, False, "문단 ID를 문자열로 입력해 주세요.")
        chunk_id = chunk_id.strip()
        if not chunk_id:
            return ToolResult(call.call_id, False, "문단 ID를 입력해 주세요.")

        access = principal_access(call.principal)
        row = None
        if access is not None and chunk_id.isdigit():
            try:
                doc_ids = await self._scope(call)
                async with self.session_factory() as session:
                    row = await get_chunk(session, int(chunk_id), **access._asdict(), doc_ids=doc_ids,
                                          personal=self._personal(call, access))
            except Exception:
                return ToolResult(call.call_id, False, "문서를 열 수 없습니다. 잠시 뒤 다시 시도해 주세요.")
        if row is None:  # 없는 문단과 권한 없는 문단을 같은 문구로 (존재 여부를 숨김)
            return ToolResult(call.call_id, False, "문단을 찾을 수 없습니다.")

        payload = {
            "doc_id": str(row["doc_id"]),
            "chunk_id": str(row["chunk_id"]),
            "title": row["title"],
            "location": _location(row),
            "text": row["content"],
        }
        return ToolResult(call.call_id, True, json.dumps(payload, ensure_ascii=False), data=payload)


def doc_tools_from_env() -> tuple[list, object] | tuple[None, None]:
    """서버가 뜰 때: EMBEDDING_MODEL_PATH 가 있으면 팀 DB 툴을 만든다 → (문서 검색·열람·표 조회 툴, 첨부 판독 툴).
    없으면 (None, None) → 문서 검색 툴 없이 파일 첨부 판독만.

    임베더 하나를 문서 검색과 첨부 판독이 같이 쓴다 (다른 스레드에서 미리 올린다).
    RERANKER_MODEL_PATH 가 있으면 SEARCH_K 개를 찾아 리랭커로 KEEP_K 개만 (knowledge.rag.settings, RAG 재실험 값).
    없으면 벡터 검색 KEEP_K 개. 검색 방식은 DOC_SEARCH_MODE (vector 기본 · hybrid).
    """
    import os

    from core.tools.attachment import DbAttachmentTool
    from core.tools.table_query import TableQueryTool
    from knowledge.rag import settings

    if not os.environ.get("EMBEDDING_MODEL_PATH", "").strip():
        return None, None

    def embedder():
        from knowledge.rag.step4_embed import KureEmbedder
        return KureEmbedder()

    def reranker():
        from knowledge.rag.step7_rerank import KureReranker
        return KureReranker()

    embed = BackgroundModel(embedder)
    rerank = BackgroundModel(reranker) if os.environ.get("RERANKER_MODEL_PATH", "").strip() else None
    mode = os.environ.get("DOC_SEARCH_MODE", "vector").strip() or "vector"
    search = [DbSearchDocsTool(embed, top_k=settings.KEEP_K, candidates=settings.SEARCH_K, reranker=rerank, mode=mode),
              DbReadDocTool(), TableQueryTool()]
    return search, DbAttachmentTool(embed)
