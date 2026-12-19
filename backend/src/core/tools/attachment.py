"""첨부서류 판독(parse_doc)의 DB 판. 파일을 올릴 때 이미 파싱·적재가 끝나 있어, 여기서는 DB 의 청크만 읽는다.

이름·권한 규칙은 파일 판(core/tools/parse_doc.py)과 같다 → 이미 만든 에이전트와 서브에이전트가 그대로 쓴다.
볼 수 있는지는 부를 때마다 확인하고(올린 사람, 또는 열려 있는 공유), 읽으면 보관 기간을 다시 30일로 센다.
"""

from __future__ import annotations

import asyncio
import json
import logging

from sqlalchemy import select

from core.tools.contracts import ToolResult, ToolSpec
from core.tools.db_docs import _location, _session_factory
from db.models import User
from permission.contracts import ToolCall

log = logging.getLogger(__name__)
PAGE_SIZE = 8  # 한 번에 돌려줄 문단 수 (문단 하나가 최대 512토큰)
NOT_FOUND = "열람 가능한 첨부 파일을 찾을 수 없습니다. 첨부 목록의 file_id 를 그대로 사용해 주세요."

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
        "요약처럼 전체가 필요한 일은 offset=0부터 next_offset이 null이 될 때까지 이어 읽으세요. "
        "일부만 읽고 서류 전체에 없다고 단정하지 마세요. missing_pages가 있으면 그 쪽은 읽지 못했다고 답에 밝히세요."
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

    def __init__(self, embedder, *, session_factory=_session_factory) -> None:
        self.embedder = embedder
        self.session_factory = session_factory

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
            async with self.session_factory() as session:
                user = await session.scalar(select(User).where(User.login_id == call.principal.user_id, User.is_active))
                found = await read_chunks(session, doc_id, user, qvec=qvec, offset=offset, limit=PAGE_SIZE) if user else None
                # query 없이 처음 부른 긴 서류: 앞 몇 문단보다 이번 사용자 말과 가까운 문단이 쓸모 있다 (서류 안 검색을 그대로 쓴다)
                if found and not query and first_call and question and found["total"] > PAGE_SIZE:
                    qvec = await asyncio.to_thread(self.embedder.embed_query, question)
                    found = await read_chunks(session, doc_id, user, qvec=qvec, offset=0, limit=PAGE_SIZE)
                    by_question = found is not None
                await session.commit()
        except Exception:
            log.exception("첨부 읽기 실패: %s", doc_id)
            return ToolResult(call.call_id, False, "첨부 서류를 열 수 없습니다. 잠시 뒤 다시 시도해 주세요.")
        if found is None:  # 없는 첨부와 권한 없는 첨부를 같은 문구로
            return ToolResult(call.call_id, False, NOT_FOUND)
        end = offset + len(found["rows"])
        payload = {"doc_id": str(doc_id), "file_id": str(doc_id), "filename": found["filename"]}
        if by_question:
            payload["hint"] = (f"이번 질문과 가까운 문단 {len(found['rows'])}개입니다 (전체 {found['total']}개). "
                               "다른 내용을 찾으려면 query를, 서류를 앞에서부터 차례로 읽으려면 offset=0을 넣어 부르세요.")
        elif not query and end < found["total"]:  # 긴 서류를 처음부터 넘겨 읽으면 모델 호출 한도를 먼저 다 쓴다 → 결과 맨 앞에 알린다
            left = -(-(found["total"] - end) // PAGE_SIZE)
            payload["hint"] = (f"앞에서부터 {offset + 1}~{end}번째 문단입니다 (전체 {found['total']}개). "
                               f"끝까지 읽으려면 {left}번 더 불러야 합니다. 특정 내용을 찾는 중이면 query에 찾을 내용을 넣어 다시 부르세요.")
        payload |= {
            "total_passages": found["total"], "missing_pages": found["missing_pages"],
            "next_offset": 0 if by_question else (end if end < found["total"] else None),
            "passages": [{"chunk_id": str(r["id"]), "location": _location(r), "text": r["content"]} for r in found["rows"]],
        }
        return ToolResult(call.call_id, True, json.dumps(payload, ensure_ascii=False), data=payload)
