"""Authenticated access to generated documents saved by the agent tools."""

import asyncio
import base64
import re
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, Field

from app.routers.auth import CurrentUser
from app.services.document_render import render_docx, render_pdf
from app.services.documents import DocumentStore
from app.services.form_fills import Answer, FormFills

router = APIRouter(prefix="/api/documents", tags=["documents"])
DocumentId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]


class DocumentSummary(BaseModel):
    document_id: str
    kind: str
    title: str
    created_at: str
    has_customer_info: bool


class DocumentPage(BaseModel):
    items: list[DocumentSummary]
    total: int
    next_offset: int | None


class DocumentDetail(DocumentSummary):
    document: dict
    form_id: str | None = None


def get_store(request: Request) -> DocumentStore:
    store = getattr(request.app.state, "documents", None)
    if store is None:
        raise HTTPException(503, "문서 저장소가 준비되지 않았습니다.")
    return store


Store = Annotated[DocumentStore, Depends(get_store)]


def get_form_fills(request: Request) -> FormFills:
    fills = getattr(request.app.state, "form_fills", None)
    if fills is None:
        raise HTTPException(503, "양식 채우기가 준비되지 않았습니다.")
    return fills


Fills = Annotated[FormFills, Depends(get_form_fills)]


class FormAnswer(BaseModel):
    cells: list[str] = Field(min_length=1, max_length=200)
    answer: Answer


async def get_owned(document_id: DocumentId, user: CurrentUser, store: Store) -> DocumentDetail:
    record = await store.get(user.login_id, document_id)
    if record is None:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    document = record["document"]
    return DocumentDetail(document_id=document_id, kind=record["kind"],
                          title=document.get("title") or record.get("title") or "문서",
                          created_at=record["created_at"], has_customer_info=bool(record.get("has_customer_info")),
                          document=document, form_id=record.get("form_id"))


@router.get("", response_model=DocumentPage)
async def list_documents(user: CurrentUser, store: Store, response: Response,
                         q: Annotated[str, Query(max_length=200)] = "",
                         kind: Annotated[str | None, Query(max_length=30)] = None,
                         limit: Annotated[int, Query(ge=1, le=100)] = 20,
                         offset: Annotated[int, Query(ge=0, le=1000000)] = 0):
    items, total = await store.page(user.login_id, q.strip(), kind, limit, offset)
    response.headers["Cache-Control"] = "no-store"
    return {"items": items, "total": total, "next_offset": offset + len(items) if offset + len(items) < total else None}


@router.get("/{document_id}", response_model=DocumentDetail)
async def document_detail(document: Annotated[DocumentDetail, Depends(get_owned)], response: Response):
    response.headers["Cache-Control"] = "no-store"
    return document


@router.get("/{document_id}/download")
async def download(document_id: DocumentId, user: CurrentUser, store: Store,
                   format: Literal["pdf", "docx"] = "pdf"):
    """양식 문서·리포트는 고른 형식(PDF·DOCX)으로 만들어 주고, 에이전트가 만든 파일(엑셀 등, kind=file)은 받은 그대로 준다."""
    record = await store.get(user.login_id, document_id)
    if record is None:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    file = record.get("file")
    if file:
        content, mime = base64.b64decode(file["base64"]), file["mime"]
        stem, ext = (file["name"].rsplit(".", 1) + [""])[:2]
        title, fmt = record.get("title") or stem, ext
    else:
        try:
            content = await asyncio.to_thread(render_pdf if format == "pdf" else render_docx, record["document"])
        except FileNotFoundError as error:
            raise HTTPException(503, "PDF 변환에 필요한 서버 글꼴을 찾을 수 없습니다.") from error
        mime = ("application/pdf" if format == "pdf"
                else "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        title, fmt = record["document"].get("title") or record.get("title") or "document", format
    await store.log_download(user.login_id, document_id, fmt)
    filename = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]', "_", title)[:120].strip(" .") or "document"
    if filename.lower().endswith(f".{fmt}"):
        filename = filename[: -len(fmt) - 1]
    return Response(content, media_type=mime, headers={
        "Cache-Control": "no-store",
        "Content-Disposition": f"attachment; filename=document.{fmt}; filename*=UTF-8''{quote(filename, safe='')}.{fmt}",
    })


@router.get("/{document_id}/form")
async def form_state(document_id: DocumentId, user: CurrentUser, fills: Fills, response: Response) -> dict:
    """대화로 채우는 중인 양식: 물어볼 것, 맞는지 확인할 값, 미리보기 (본인 것만)."""
    view = await fills.view(user.login_id, document_id)
    if view is None:
        raise HTTPException(404, "채우는 중인 양식을 찾을 수 없습니다.")
    response.headers["Cache-Control"] = "no-store"
    return view


@router.post("/{document_id}/form")
async def answer_form(document_id: DocumentId, body: FormAnswer, user: CurrentUser, fills: Fills) -> dict:
    """카드의 단추로 답하기. 모델을 부르지 않고 바로 고친다."""
    view = await fills.answer(user.login_id, document_id, body.cells, body.answer)
    if view is None:
        raise HTTPException(404, "채우는 중인 양식을 찾을 수 없습니다.")
    return view


@router.delete("/{document_id}", status_code=204)
async def delete_document(document_id: DocumentId, user: CurrentUser, store: Store):
    if not await store.delete(user.login_id, document_id):
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
