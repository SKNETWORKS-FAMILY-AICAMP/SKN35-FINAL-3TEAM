"""첨부서류 판독(parse_doc)의 DB 판. 파일을 올릴 때 이미 파싱·적재가 끝나 있어, 여기서는 DB 의 청크만 읽는다.

이름·권한 규칙은 파일 판(core/tools/parse_doc.py)과 같다 → 이미 만든 에이전트와 서브에이전트가 그대로 쓴다.
서류 안 검색은 내규 검색(db_docs)과 같은 흐름이다: 질문 벡터 → 가까운 후보 → 리랭커가 다시 줄 세움.
볼 수 있는지는 부를 때마다 확인하고(올린 사람, 또는 열려 있는 공유), 읽으면 보관 기간을 다시 30일로 센다.
"""

from __future__ import annotations

import asyncio
import json
import logging

from sqlalchemy import select

from core.tools.contracts import ToolResult, ToolSpec
from core.tools.db_docs import _location, _session_factory, rerank_rows
from db.models import User
from permission.contracts import ToolCall

log = logging.getLogger(__name__)
PAGE_SIZE = 8  # 한 번에 돌려줄 문단 수 (문단 하나가 최대 512토큰)
NOT_FOUND = "열람 가능한 첨부 파일을 찾을 수 없습니다. 이 도구는 첨부 목록에 적힌 file_id 로만 파일을 찾습니다."

ATTACHMENT_SPEC = ToolSpec(
    name="parse_doc",
    display_name="첨부서류 판독",
    effect="read",
    domain="문서",
    description=(
        "직원이 첨부한 서류의 본문과 표를 읽어 옵니다. 첨부 목록의 file_id를 넘기세요. "
        "서류 안의 특정 내용을 묻는 질문이면 query에 찾을 내용을 넣으세요. 그 서류 안에서 질문과 가까운 문단부터 돌려줍니다. "
        "찾은 문단에 답이 없으면 낱말을 바꿔 query로 다시 찾으세요. "
        "query 없이 처음 부르면 사용자의 이번 말과 가까운 문단부터, offset을 주면 앞에서부터 차례로 돌려줍니다. "
        "요약처럼 전체가 필요한 일은 query 없이 offset=0부터 next_offset이 null이 될 때까지 이어 읽으세요. "
        "일부만 읽고 서류 전체에 없다고 단정하지 마세요. missing_pages나 hidden_note가 있으면 그 부분은 읽지 못했다고 답에 밝히세요."
    ),
    parameters={
        "type": "object",
        "properties": {
            "file_id": {"type": "string", "description": "첨부 목록의 file_id"},
            "query": {"type": "string", "maxLength": 2000, "description": "이 서류 안에서 찾을 질문. 내규·지침 검색과 별개입니다."},
            "offset": {"type": "integer", "minimum": 0, "description": "이전 결과의 next_offset으로 이어 읽기 (0 = 처음부터 차례로)"},
        },
        "required": ["file_id"],
    },
)


class DbAttachmentTool:
    spec = ATTACHMENT_SPEC

    def __init__(self, embedder, *, session_factory=_session_factory, reranker=None, candidates: int = PAGE_SIZE) -> None:
        """reranker 를 주면 가까운 문단 candidates 개를 질문과 함께 다시 읽혀 순서를 정한다 (DbSearchDocsTool 과 같음)."""
        self.embedder = embedder
        self.reranker = reranker
        self.candidates = candidates
        self.session_factory = session_factory

    def _window(self, offset: int) -> tuple[int, int]:
        """뜻이 가까운 순서에서 읽을 (시작, 개수). 리랭커가 다시 줄 세우는 앞쪽 후보에 걸치면 후보를 처음부터 다 읽는다
        → 이어 읽을 때 같은 문단이 또 나오거나 빠지지 않는다."""
        if self.reranker is None or offset >= self.candidates:
            return offset, PAGE_SIZE
        return 0, max(self.candidates, offset + PAGE_SIZE)

    async def _rerank(self, text: str, found: dict, offset: int) -> list[dict]:
        """_window(offset) 로 읽은 문단의 앞쪽 후보를 다시 줄 세우고 이번에 돌려줄 만큼 자른다."""
        if self.reranker is None or offset >= self.candidates:
            return found["rows"]
        head = [{**r, "title": found["filename"]} for r in found["rows"][:self.candidates]]
        rows = await rerank_rows(self.reranker, text, head, len(head)) + found["rows"][self.candidates:]
        return rows[offset:offset + PAGE_SIZE]

    async def run(self, call: ToolCall) -> ToolResult:
        from app.services.attachments import read_chunks

        file_id, query, offset = (call.arguments.get(k) for k in ("file_id", "query", "offset"))
        first_call = offset is None  # offset 을 안 주면 첫 읽기, offset=0 은 '처음부터 차례로'
        offset = 0 if offset is None else offset
        if not isinstance(file_id, str) or not file_id.strip().isdecimal() or len(file_id.strip()) > 18:
            return ToolResult(call.call_id, False, NOT_FOUND)
        if (query is not None and (not isinstance(query, str) or len(query) > 2000)) or type(offset) is not int or offset < 0:
            return ToolResult(call.call_id, False, "검색어와 읽기 위치를 확인해 주세요.")
        doc_id, query = int(file_id), (query or "").strip()
        question = str(call.context.get("question") or "").strip()[:2000]
        by_question = False
        try:
            qvec = await asyncio.to_thread(self.embedder.embed_query, query) if query else None
            start, limit = self._window(offset) if query else (offset, PAGE_SIZE)
            async with self.session_factory() as session:
                user = await session.scalar(select(User).where(User.login_id == call.principal.user_id, User.is_active))
                found = await read_chunks(session, doc_id, user, qvec=qvec, offset=start, limit=limit) if user else None
                # query 없이 처음 부른 긴 서류: 앞 몇 문단보다 이번 사용자 말과 가까운 문단이 쓸모 있다 (서류 안 검색을 그대로 쓴다)
                if found and not query and first_call and question and found["total"] > PAGE_SIZE:
                    qvec = await asyncio.to_thread(self.embedder.embed_query, question)
                    start, limit = self._window(0)
                    found = await read_chunks(session, doc_id, user, qvec=qvec, offset=start, limit=limit)
                    by_question = found is not None
                await session.commit()
            if found and (query or by_question):
                found["rows"] = await self._rerank(query or question, found, offset)
        except Exception:
            log.exception("첨부 읽기 실패: %s", doc_id)
            return ToolResult(call.call_id, False, "첨부 서류를 열 수 없습니다. 잠시 뒤 다시 시도해 주세요.")
        if found is None:  # 없는 첨부와 권한 없는 첨부를 같은 문구로
            return ToolResult(call.call_id, False, NOT_FOUND)
        end = offset + len(found["rows"])
        payload = {"doc_id": str(doc_id), "file_id": str(doc_id), "filename": found["filename"]}
        if found["hidden"]:  # 알리지 않으면 모델이 "비어 있다", "그런 내용이 없다"고 답한다
            payload["hidden_note"] = (f"이 서류의 문단 {found['hidden']}개는 AI를 속이려는 글로 의심되어 보안 검사가 숨겼습니다. "
                                      + ("숨긴 문단의 내용은 이 결과에 들어 있지 않습니다." if found["total"] else
                                         "읽을 수 있는 문단이 남지 않았을 뿐, 서류가 비어 있는 것은 아닙니다."))
        if by_question:
            payload["hint"] = (f"이번 질문과 가까운 문단 {len(found['rows'])}개입니다 (전체 {found['total']}개). "
                               "다른 내용을 찾으려면 query를, 서류를 앞에서부터 차례로 읽으려면 offset=0을 넣어 부르세요.")
        elif not query and end < found["total"]:  # 긴 서류를 처음부터 넘겨 읽으면 모델 호출 한도를 먼저 다 쓴다 → 결과 맨 앞에 알린다
            left = -(-(found["total"] - end) // PAGE_SIZE)
            payload["hint"] = (f"앞에서부터 {offset + 1}~{end}번째 문단입니다 (전체 {found['total']}개). "
                               f"끝까지 읽으려면 {left}번 더 불러야 합니다. 특정 내용을 찾는 중이면 query에 찾을 내용을 넣어 다시 부르세요.")
        elif query and end < found["total"]:
            payload["hint"] = (f"query 와 가까운 순서로 {offset + 1}~{end}번째 문단입니다 (전체 {found['total']}개, 문서 순서가 아닙니다). "
                               f"더 찾으려면 같은 query 와 offset={end}을 함께, 서류를 빠짐없이 읽으려면 query 없이 offset=0부터 부르세요.")
        # 표를 글로 읽어 고르거나 계산하면 일부만 보고 '전체 확인'이라고 답한다 (12-23 실측: 평균·최대·최소·비율 질문)
        if any("|---" in r["content"] for r in found["rows"]):
            payload["table_hint"] = ("이 서류에는 표가 있습니다. 줄을 고르거나 세거나 합계·평균·최대·최소·비율을 내는 질문이면 여기서 눈으로 계산하지 말고 "
                                     "query_table 도구에 같은 file_id 를 넣어 부르세요.")
        # query 결과의 다음 위치를 next_offset 으로 주면 모델이 query 를 빼고 이어 불러, 문서 순서의 앞 문단을 건너뛴다
        # (12-23 실측: 100줄 표에서 매번 20줄이 빠졌는데 전체를 확인했다고 답함) → 처음부터 차례로 읽을 위치만 준다
        payload |= {
            "total_passages": found["total"], "missing_pages": found["missing_pages"],
            "next_offset": None if end >= found["total"] else (0 if by_question or query else end),
            "passages": [{"chunk_id": str(r["id"]), "location": _location(r), "text": r["content"]} for r in found["rows"]],
        }
        if "table_hint" in payload and len(found["rows"]) < found["total"]:  # 긴 본문 뒤, 답을 쓰기 직전에 한 번 더
            payload["before_answer"] = (f"지금 본 것은 전체 {found['total']}개 문단 중 {len(found['rows'])}개뿐이라 표의 나머지 줄은 보이지 않습니다. "
                                        "몇 건인지, 모두 찾기, 가장 크거나 작은 것, 합계·평균은 이것만 보고 답하면 틀립니다. query_table 로 구하세요.")
        return ToolResult(call.call_id, True, json.dumps(payload, ensure_ascii=False), data=payload)
