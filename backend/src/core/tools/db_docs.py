"""사내 문서 검색·원문 열람·목록을 팀 DB(PostgreSQL + pgvector)에서 하는 도구 (search_doc, get_doc_chunk, find_documents).

- 검색: 질문 → KURE-v3 질문 벡터 → 볼 수 있는 청크만 뜻이 가까운 순 (knowledge.retrieval)
  mode="hybrid" 이면 낱말(BM25) 순위도 합친다 — 서식 이름·조 번호처럼 글자가 맞아야 하는 질문용 (DOC_SEARCH_MODE)
- 권한: 하네스 can_read_chunk 와 같은 규칙을 SQL 에서 먼저 건다
  (보안등급 사용자 ≥ 청크, scope 'company' 는 누구나, 'dept' 는 같은 dept_id 만)
- 에이전트 고정 문서: 에이전트에 문서를 고정했으면 그 문서 안에서만 찾고 읽는다 (고정 ∩ 볼 수 있는 문서).
  고정 목록은 서버에서 연결한 pinned_docs(agent_id)로 받는다.
- 개인 문서(내가 '내 문서'에 올린 것·나에게 공유된 것)는 실행자가 볼 수 있을 때만 찾는다 (attachments.knowledge_docs).
  고정했으면 고정한 것 안에서, 고정하지 않았으면 사내 문서와 함께 찾는다. 결과의 source 로 둘을 구분한다.
- 목록(find_documents)은 내용이 아니라 제목·부서·등록일로 찾는다. 볼 수 있는 범위는 검색과 같다.
- 서버가 뜰 때 doc_tools_from_env() 로 만들어 build_tools(doc_tools=...) 에 넘긴다.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
from datetime import date, datetime, time, timedelta

from core.tools.contracts import ToolResult, ToolSpec
from permission.contracts import ToolCall

log = logging.getLogger(__name__)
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
        "검색어와 관련된 내규·지침 조문과 사용자의 문서함 문서(직접 올린 것·공유받은 것)를 찾아 "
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

# 칸을 모두 필수로 둔다: 선택 칸이면 라온이 채우지 않는다. 기본값이 있어 워크플로 화면에서는 비워도 된다
_BLANK = "조건이 없으면 빈 글(\"\")"
FIND_DOCS_SPEC = ToolSpec(
    name="find_documents",
    display_name="문서 찾기",
    effect="read",
    domain="문서",
    description=(
        "사용자가 볼 수 있는 문서의 목록을 제목·부서·등록일로 찾습니다. 어떤 문서가 있는지, 언제 등록됐는지, 어느 부서 문서인지 물을 때 씁니다. "
        "사내 문서와 사용자의 문서함에 올라온 문서(직접 올린 것·공유받은 것)가 나오고, 에이전트가 만든 문서는 나오지 않습니다. "
        "문서에 적힌 내용은 주지 않습니다. 내용을 물으면 문서 검색 도구를 씁니다. "
        "total 은 조건에 맞는 전체 개수이고 documents 는 최근 등록한 순서로 앞부분만 줍니다. "
        "doc_id 는 시스템이 쓰는 번호이니 답에 적지 않습니다."
    ),
    parameters={
        "type": "object",
        "properties": {
            "title": {"type": "string", "default": "", "description": f"제목이나 분류에 들어 있는 낱말 (예: 여비). {_BLANK}"},
            "department": {"type": "string", "default": "", "description": f"문서를 맡은 부서 이름 (예: 여신심사부). {_BLANK}"},
            "from_date": {"type": "string", "default": "", "description": f"등록일이 이 날부터 (YYYY-MM-DD). {_BLANK}"},
            "to_date": {"type": "string", "default": "", "description": f"등록일이 이 날까지 (YYYY-MM-DD). {_BLANK}"},
        },
        "required": ["title", "department", "from_date", "to_date"],
    },
)


class BackgroundModel:
    """모델(KURE-v3 임베더·리랭커)을 서버가 뜰 때 다른 스레드에서 미리 올린다
    (CPU 로딩 약 24초 → 첫 검색이 툴 시간 제한에 걸리지 않게).

    factory 는 실제 모델을 만드는 함수 (예: lambda: KureEmbedder()). 메서드는 로딩이 끝날 때까지 기다린 뒤 그대로 부른다.
    모델이 여럿이면 하나씩 차례로 올린다: 두 스레드가 transformers 를 동시에 처음 불러오면 한쪽이 import 오류로 죽고,
    그 모델을 쓰는 검색은 서버를 다시 켤 때까지 모두 실패한다 (12-29 임베더·리랭커를 같이 올렸을 때).
    """

    _loading = threading.Lock()  # 모든 모델이 같이 쓴다

    def __init__(self, factory) -> None:
        self._factory = factory
        self._ready = threading.Event()
        self._embedder = None
        self._error: BaseException | None = None
        threading.Thread(target=self._load, name="embedder-load", daemon=True).start()

    def _load(self) -> None:
        try:
            with self._loading:
                self._embedder = self._factory()
        except BaseException as e:  # 로딩 실패는 검색 때 알린다
            self._error = e
            log.exception("검색 모델을 불러오지 못했습니다")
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


async def rerank_rows(reranker, query: str, rows: list[dict], keep: int) -> list[dict]:
    """벡터 검색 후보를 리랭커로 다시 줄 세워 위에서 keep 개 (내규 검색과 첨부 판독이 같이 쓴다).
    리랭커가 없거나 실패하면 벡터 순서 그대로: 다시 줄 세우지 못해도 이미 찾은 결과는 쓸 수 있다."""
    if reranker is None or not rows:
        return rows[:keep]
    try:
        return await asyncio.to_thread(reranker.rerank, query, rows, keep)
    except Exception:
        log.exception("리랭커를 쓰지 못해 벡터 순서로 돌려줍니다")
        return rows[:keep]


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
        document = call.arguments.get("document")
        query = query.strip() or (document.strip() if isinstance(document, str) else "")  # 문서 이름만 말한 질문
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
                rows = [{**r, "score": r.get("rerank_score", r["score"])}
                        for r in await rerank_rows(self.reranker, query, rows, self.top_k)]
            except Exception:
                log.exception("문서 검색 실패")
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
        reranked = self.reranker is not None and all("rerank_score" in r for r in rows)
        backend = f"db_{self.mode}" + ("_rerank" if reranked else "")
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
                log.exception("문단 열람 실패: %s", chunk_id)
                return ToolResult(call.call_id, False, "문서를 열 수 없습니다. 잠시 뒤 다시 시도해 주세요.")
        if row is None:  # 없는 문단과 권한 없는 문단을 같은 문구로 (존재 여부를 숨김)
            return ToolResult(call.call_id, False, "문단을 찾을 수 없습니다. 이 도구는 문서 검색 결과에 있는 chunk_id 로만 문단을 찾습니다. doc_id 로는 찾지 못합니다.")

        payload = {
            "doc_id": str(row["doc_id"]),
            "chunk_id": str(row["chunk_id"]),
            "title": row["title"],
            "location": _location(row),
            "text": row["content"],
        }
        return ToolResult(call.call_id, True, json.dumps(payload, ensure_ascii=False), data=payload)


class DbFindDocsTool(_PinnedScope):
    """볼 수 있는 문서의 목록. 검색과 같은 권한 조건에 제목·부서·등록일 조건을 더한다."""
    spec = FIND_DOCS_SPEC
    KINDS = {"company": "전사 문서", "dept": "부서 문서", "personal": "개인 문서"}

    def __init__(self, limit: int, *, session_factory=_session_factory, pinned_docs=None) -> None:
        self.limit, self.session_factory = limit, session_factory
        if pinned_docs is not None:
            self.pinned_docs = pinned_docs

    @staticmethod
    def _day(value: str) -> datetime | None:
        """YYYY-MM-DD → 그날 0시(서버 시간대). 비면 None, 날짜가 아니면 ValueError."""
        from app.settings import settings
        return datetime.combine(date.fromisoformat(value), time.min, settings().timezone) if value else None

    async def run(self, call: ToolCall) -> ToolResult:
        from sqlalchemy import func, or_, select

        from db.models import Dept, Doc, DocVersion
        from knowledge.retrieval import doc_conditions, plain_name, principal_access

        title, department, since, until = (
            value.strip() if isinstance(value := (call.arguments or {}).get(key), str) else ""
            for key in ("title", "department", "from_date", "to_date"))
        try:
            start, end = self._day(since), self._day(until)
        except ValueError:
            return ToolResult(call.call_id, False, "날짜는 YYYY-MM-DD 로 적어 주세요 (예: 2026-12-01).")
        if start and end and start > end:
            return ToolResult(call.call_id, False, "from_date 가 to_date 보다 늦어 조회할 기간이 없습니다.")

        access = principal_access(call.principal)
        found, total, pinned = [], 0, False
        if access is not None:
            def has(column, words: str):
                """띄어쓰기·기호를 빼고 견준다. 낱말이 여럿이면 모두 들어 있어야 한다."""
                text = func.regexp_replace(func.lower(column), "[^0-9a-z가-힣]", "", "g")
                return [text.contains(word, autoescape=True) for word in map(plain_name, words.split()) if word]

            try:
                doc_ids = await self._scope(call)
                pinned = doc_ids is not None
                where = [*doc_conditions(**access._asdict(), doc_ids=doc_ids, personal=self._personal(call, access)),
                         *(or_(*pair) for pair in zip(has(Doc.title, title), has(Doc.category, title))),
                         *has(Dept.name, department),
                         *([DocVersion.registered_at >= start] if start else []),
                         *([DocVersion.registered_at < end + timedelta(days=1)] if end else [])]
                query = (select(Doc.id, Doc.title, Doc.category, Doc.scope, Dept.name.label("department"),
                                DocVersion.registered_at, func.count().over().label("total"))
                         .join(DocVersion, DocVersion.doc_id == Doc.id).join(Dept, Dept.id == Doc.owner_dept_id)
                         .where(*where).order_by(DocVersion.registered_at.desc(), Doc.id.desc()).limit(self.limit))
                async with self.session_factory() as session:
                    rows = (await session.execute(query)).all()
            except Exception:
                log.exception("문서 목록 조회 실패")
                return ToolResult(call.call_id, False, "문서 목록을 볼 수 없습니다. 잠시 뒤 다시 시도해 주세요.")
            from app.settings import settings
            total = rows[0].total if rows else 0
            found = [{"doc_id": str(r.id), "title": r.title, "kind": self.KINDS[r.scope],
                      **({} if r.scope == "personal" else {"category": r.category, "department": r.department}),
                      "registered_on": r.registered_at.astimezone(settings().timezone).date().isoformat()} for r in rows]
        notes = [text for text, on in (
            ("이 에이전트에 연결한 문서 안에서만 찾았습니다.", pinned),
            ("조건에 맞는 문서가 없습니다 (없거나 볼 수 없는 문서).", not found),
            (f"{total}개 가운데 최근 {len(found)}개만 있습니다. 더 좁히려면 조건을 더하세요.", total > len(found))) if on]
        payload = {"total": total, "documents": found, **({"note": " ".join(notes)} if notes else {})}
        return ToolResult(call.call_id, True, json.dumps(payload, ensure_ascii=False), data=payload)


def doc_tools_from_env() -> tuple[list, object] | tuple[None, None]:
    """서버가 뜰 때: EMBEDDING_MODEL_PATH 가 있으면 팀 DB 툴을 만든다 → (문서 검색·열람·목록·표 조회 툴, 첨부 판독 툴).
    없으면 (None, None) → 문서 검색 툴 없이 파일 첨부 판독만.

    임베더와 리랭커를 문서 검색과 첨부 판독이 같이 쓴다 (다른 스레드에서 미리 올린다). 그래서 두 도구의 검색 순서가 같다.
    RERANKER_MODEL_PATH 가 있으면 SEARCH_K 개를 찾아 리랭커로 KEEP_K 개만 (knowledge.rag.settings, RAG 재실험 값).
    없으면 벡터 검색 KEEP_K 개. 검색 방식은 DOC_SEARCH_MODE (vector 기본 · hybrid).
    """
    import os

    from core.config import load_yaml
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
              DbReadDocTool(), DbFindDocsTool(int(load_yaml("tools.yaml")["document_list_max"])), TableQueryTool()]
    return search, DbAttachmentTool(embed, reranker=rerank, candidates=settings.SEARCH_K)
