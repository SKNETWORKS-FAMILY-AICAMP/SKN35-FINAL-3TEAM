"""채팅: 게시된 에이전트와의 대화. 메시지는 뒤에서 돌고 답·승인 요청은 /api/threads/:id/events 로 받는다."""

from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.routers.auth import CurrentUser, Database
from app.routers.runs import Live
from app.services.agent_sharing import can_use_agent
from app.services.live_runs import chat_history, reopen_chat
from app.services.uploads import MAX_ATTACHMENTS, MAX_UPLOAD_BYTES, store_call
from db.models import Agent, AgentVersion, ChatSession

router = APIRouter(prefix="/api/chat", tags=["chat"])

TITLE_MAX = 40  # 첫 메시지로 만드는 대화 제목 길이


class SessionIn(BaseModel):
    agent_id: int = Field(gt=0)


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=20000)
    file_ids: list[str] = Field(default_factory=list, max_length=MAX_ATTACHMENTS)


def session_out(chat: ChatSession, agent_name: str | None) -> dict:
    return {"id": str(chat.id), "agent_id": chat.agent_id, "agent_name": agent_name,
            "agent_version_no": chat.agent_version_no, "title": chat.title, "updated_at": chat.updated_at,
            "agent_removed": chat.agent_removed}


async def owned(session_id: UUID, user: CurrentUser, session: Database) -> ChatSession:
    chat = await session.get(ChatSession, session_id)
    if chat is None or chat.user_id != user.id:
        raise HTTPException(404, "대화를 찾을 수 없습니다.")
    return chat


Owned = Annotated[ChatSession, Depends(owned)]


def upload_store(request: Request):
    store = getattr(request.app.state, "uploads", None)
    if store is None:
        raise HTTPException(503, "첨부 저장소가 준비되지 않았습니다.")
    return store


@router.post("/sessions/{session_id}/attachments", status_code=201)
async def upload_attachment(chat: Owned, user: CurrentUser, request: Request, file: Annotated[UploadFile, File()]):
    if chat.agent_removed:
        raise HTTPException(409, "삭제된 에이전트의 대화에는 첨부할 수 없습니다.")
    try:
        return await store_call(upload_store(request).create, user.login_id, file.filename or "",
                                await file.read(MAX_UPLOAD_BYTES + 1))
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    finally:
        await file.close()


@router.get("/sessions")
async def list_sessions(user: CurrentUser, session: Database, q: Annotated[str, Query(max_length=200)] = ""):
    query = (select(ChatSession, Agent.name).outerjoin(Agent, Agent.id == ChatSession.agent_id)
             .where(ChatSession.user_id == user.id))
    if search := q.strip():
        query = query.where(or_(ChatSession.title.icontains(search, autoescape=True),
                                Agent.name.icontains(search, autoescape=True)))
    rows = await session.execute(query.order_by(ChatSession.updated_at.desc(), ChatSession.id.desc()).limit(100))
    return [session_out(chat, name) for chat, name in rows]


@router.post("/sessions", status_code=201)
async def create_session(body: SessionIn, user: CurrentUser, session: Database):
    if not await can_use_agent(session, body.agent_id, user.login_id):
        raise HTTPException(404, "쓸 수 있는 에이전트가 없습니다.")
    version = await session.scalar(select(func.max(AgentVersion.version_no)).where(AgentVersion.agent_id == body.agent_id))
    if version is None:
        raise HTTPException(409, "배포된 버전이 필요합니다.")
    chat = ChatSession(user_id=user.id, agent_id=body.agent_id, agent_version_no=version)
    session.add(chat)
    await session.flush()
    await session.refresh(chat)
    result = session_out(chat, await session.scalar(select(Agent.name).where(Agent.id == body.agent_id)))
    await session.commit()
    return result


async def chat_graph(chat: ChatSession, live: Live):
    """대화에 고정한 게시 버전의 그래프와 실행 정보. 대화 상태(체크포인터)도 이 그래프로 읽는다."""
    try:
        return await reopen_chat(str(chat.id), live.execution, sessions=live.sessions)
    except (KeyError, ValueError) as error:
        raise HTTPException(422, "게시된 에이전트의 모델·도구·설정을 확인해 주세요.") from error
    except RuntimeError as error:
        raise HTTPException(503, "에이전트 모델의 서버 설정을 확인해 주세요.") from error


@router.get("/sessions/{session_id}/messages")
async def messages(chat: Owned, live: Live):
    graph, _ = await chat_graph(chat, live)
    return await chat_history(graph, str(chat.id))


@router.post("/sessions/{session_id}/messages", status_code=202)
async def send(body: MessageIn, chat: Owned, user: CurrentUser, session: Database, live: Live, request: Request):
    if chat.agent_removed or chat.agent_id is None:
        raise HTTPException(409, "에이전트가 지워져 이어서 대화할 수 없습니다.")
    session_id = str(chat.id)
    graph, ctx = await chat_graph(chat, live)
    text = body.text
    if body.file_ids:
        store = upload_store(request)
        attachments = []
        for file_id in dict.fromkeys(body.file_ids):
            attachment = await store_call(store.get_owned, file_id, user.login_id)
            if attachment is None:
                raise HTTPException(404, "첨부 파일을 찾을 수 없습니다.")
            attachments.append(file_id)
        text += "\n\n첨부 파일 ID (parse_doc): " + ", ".join(attachments)
    chat.title = chat.title or body.text.strip()[:TITLE_MAX]
    chat.updated_at = datetime.now(timezone.utc)
    await session.commit()
    live.start_chat(session_id, graph, ctx, text)
    return {"thread_id": session_id}
