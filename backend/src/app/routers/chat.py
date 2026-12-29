"""채팅: 게시된 에이전트와의 대화. 메시지는 뒤에서 돌고 답·승인 요청은 /api/threads/:id/events 로 받는다."""

from datetime import datetime, timezone
from functools import cache
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select

from agents.deep.subagents import load_subagents
from app.routers.auth import CurrentUser, Database
from app.routers.runs import Live
from app.services.agent_sharing import can_use_agent
from app.services.attachments import for_message
from app.services.live_runs import chat_history, removed_agent_graph, reopen_chat
from app.services.uploads import MAX_ATTACHMENTS, attachment_context
from db.models import Agent, AgentVersion, ApprovalRequest, ChatSession

router = APIRouter(prefix="/api/chat", tags=["chat"])

TITLE_MAX = 40  # 첫 메시지로 만드는 대화 제목 길이
SESSION_LIST_MAX = 100  # 대화 목록이 한 번에 보여 주는 수. 한 번에 지울 수 있는 수도 같다


class SessionIn(BaseModel):
    agent_id: int = Field(gt=0)


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=20000)
    attachment_ids: list[int] = Field(default=[], max_length=MAX_ATTACHMENTS)  # 다 읽은(ready) 첨부만 보낼 수 있다


AGENT_TOOLS = (AgentVersion.spec["tools"], AgentVersion.spec["subagents"])  # 고정한 버전이 쓰는 도구·서브에이전트


@cache
def _subagent_tools() -> dict[str, tuple[str, ...]]:
    return {name: entry.spec.tools for name, entry in load_subagents().items()}


def session_out(chat: ChatSession, agent_name: str | None, tools: list | None, subagents: list | None) -> dict:
    """tools: 메인·서브에이전트가 쓰는 도구 id. 화면이 계정 연결이 필요한 도구를 대화 전에 알려 준다."""
    used = {*(tools or []), *(tool for name in subagents or [] if isinstance(name, str) for tool in _subagent_tools().get(name, ()))}
    return {"id": str(chat.id), "agent_id": chat.agent_id, "agent_name": agent_name,
            "agent_version_no": chat.agent_version_no, "title": chat.title, "updated_at": chat.updated_at,
            "agent_removed": chat.agent_removed, "tools": sorted(used)}


async def owned(session_id: UUID, user: CurrentUser, session: Database) -> ChatSession:
    chat = await session.get(ChatSession, session_id)
    if chat is None or chat.user_id != user.id:
        raise HTTPException(404, "대화를 찾을 수 없습니다.")
    return chat


Owned = Annotated[ChatSession, Depends(owned)]


async def _forget(chats: list[ChatSession], session: Database, live: Live) -> None:
    """대화와 그 승인 요청·대화 기록(checkpoint)을 지운다. 실행 중인지는 부르는 쪽이 먼저 본다."""
    thread_ids = [str(chat.id) for chat in chats]
    await session.execute(delete(ApprovalRequest).where(ApprovalRequest.thread_id.in_(thread_ids)))
    for chat in chats:
        await session.delete(chat)
    await session.flush()
    for thread_id in thread_ids:
        await live.execution.checkpointer.adelete_thread(thread_id)
    await session.commit()


@router.delete("/sessions/{session_id}", status_code=204)
async def delete_session(chat: Owned, session: Database, live: Live):
    await session.refresh(chat, with_for_update=True)
    if live.running(str(chat.id)):
        raise HTTPException(409, "실행을 멈춘 뒤 대화를 지워 주세요.")
    await _forget([chat], session, live)


class SessionIdsIn(BaseModel):
    ids: list[UUID] = Field(min_length=1, max_length=SESSION_LIST_MAX)


@router.post("/sessions/delete")
async def delete_sessions(body: SessionIdsIn, user: CurrentUser, session: Database, live: Live):
    """대화 목록에서 고른 대화를 한 번에 지운다. 내 대화가 아닌 id 는 건너뛰고,
    답을 만드는 중인 대화는 남긴 뒤 running 으로 알려 준다 (하나씩 지울 때의 409 와 같은 규칙)."""
    chats = (await session.scalars(select(ChatSession).where(
        ChatSession.id.in_(set(body.ids)), ChatSession.user_id == user.id).with_for_update())).all()
    running = [chat for chat in chats if live.running(str(chat.id))]
    gone = [chat for chat in chats if chat not in running]
    deleted = [str(chat.id) for chat in gone]
    if gone:
        await _forget(gone, session, live)
    return {"deleted": deleted, "running": [str(chat.id) for chat in running]}


@router.post("/sessions/{session_id}/stop", status_code=204)
async def stop_session(chat: Owned, live: Live):
    thread_id = str(chat.id)
    if not live.running(thread_id):
        raise HTTPException(409, "현재 실행 중인 대화가 없습니다.")
    await live.stop(thread_id)


@router.get("/sessions")
async def list_sessions(user: CurrentUser, session: Database, q: Annotated[str, Query(max_length=200)] = ""):
    query = (select(ChatSession, Agent.name, *AGENT_TOOLS).outerjoin(Agent, Agent.id == ChatSession.agent_id)
             .outerjoin(AgentVersion, (AgentVersion.agent_id == ChatSession.agent_id)
                        & (AgentVersion.version_no == ChatSession.agent_version_no))
             .where(ChatSession.user_id == user.id))
    if search := q.strip():
        query = query.where(or_(ChatSession.title.icontains(search, autoescape=True),
                                Agent.name.icontains(search, autoescape=True)))
    rows = await session.execute(query.order_by(ChatSession.updated_at.desc(), ChatSession.id.desc()).limit(SESSION_LIST_MAX))
    return [session_out(*row) for row in rows]


@router.post("/sessions", status_code=201)
async def create_session(body: SessionIn, user: CurrentUser, session: Database):
    if not await can_use_agent(session, body.agent_id, user.login_id):
        raise HTTPException(404, "쓸 수 있는 에이전트가 없습니다.")
    version = await session.scalar(select(func.max(AgentVersion.version_no)).where(AgentVersion.agent_id == body.agent_id))
    if version is None:
        raise HTTPException(409, "배포된 버전이 필요합니다.")
    # 아직 한 마디도 보내지 않은(제목 없는) 같은 에이전트 대화가 있으면 그것을 다시 쓴다.
    # 새 대화를 열었다가 보내지 않고 떠날 때마다 빈 대화가 목록에 쌓이던 것. 보낼 때 제목이 붙는다 (send).
    chat = await session.scalar(select(ChatSession).where(
        ChatSession.user_id == user.id, ChatSession.agent_id == body.agent_id, ChatSession.title.is_(None),
        ChatSession.agent_removed.is_(False)).order_by(ChatSession.created_at.desc()).limit(1).with_for_update())
    if chat is None:
        chat = ChatSession(user_id=user.id, agent_id=body.agent_id, agent_version_no=version)
        session.add(chat)
    else:  # 메시지가 없으니 최신 게시 버전으로 다시 고정하고 목록 맨 위로 올린다
        chat.agent_version_no, chat.updated_at = version, datetime.now(timezone.utc)
    await session.flush()
    await session.refresh(chat)
    about = (await session.execute(select(Agent.name, *AGENT_TOOLS).join(AgentVersion, AgentVersion.agent_id == Agent.id)
                                   .where(Agent.id == body.agent_id, AgentVersion.version_no == version))).one()
    result = session_out(chat, *about)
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
async def messages(chat: Owned, user: CurrentUser, live: Live, request: Request):
    running = live.running(str(chat.id))
    if chat.agent_removed or chat.agent_id is None:  # 에이전트가 지워진 대화는 저장된 기록만 보여 준다 (보내기는 send 가 막는다)
        graph = removed_agent_graph(live.execution)
    else:
        graph, _ = await chat_graph(chat, live)
    history = await chat_history(graph, str(chat.id), live.step_labels(), running=running)
    return await with_document_kinds(history, getattr(request.app.state, "documents", None), user.login_id)


async def with_document_kinds(history: list[dict], store, owner: str) -> list[dict]:
    """답 아래 문서 카드에 내 문서함의 종류(kind)를 붙인다. 내 문서함에서 지운 문서는 카드에서 뺀다.
    (예전 대화의 파일 저장 결과에는 file_name 이 없어, 원본 파일인지 kind 로 알아본다)
    store: 문서 저장소(app.state.documents). 없으면 카드를 그대로 둔다."""
    if store is None or not any(m.get("documents") for m in history):
        return history
    kinds = {d["document_id"]: d["kind"] for d in await store.list(owner)}
    for message in history:
        if docs := message.pop("documents", None):
            kept = [{**d, "kind": kinds[d["document_id"]]} for d in docs if d["document_id"] in kinds]
            if kept:
                message["documents"] = kept
    return history


@router.post("/sessions/{session_id}/messages", status_code=202)
async def send(body: MessageIn, chat: Owned, user: CurrentUser, session: Database, live: Live):
    await session.refresh(chat, with_for_update=True)
    if live.running(str(chat.id)):
        raise HTTPException(409, "이 대화에서 이미 실행 중인 메시지가 있습니다.")
    if chat.agent_removed or chat.agent_id is None:
        raise HTTPException(409, "에이전트가 지워져 이어서 대화할 수 없습니다.")
    if not await can_use_agent(session, chat.agent_id, user.login_id):  # 공유가 끝났거나 부서를 옮겼다. 지난 대화는 읽을 수 있다
        raise HTTPException(403, "이 에이전트의 공유가 끝나 이어서 대화할 수 없습니다.")
    files = await for_message(session, body.attachment_ids, user)
    session_id = str(chat.id)
    graph, ctx = await chat_graph(chat, live)
    chat.title = chat.title or body.text.strip()[:TITLE_MAX]
    chat.updated_at = datetime.now(timezone.utc)
    await session.commit()
    live.start_chat(session_id, graph, ctx, attachment_context(body.text, files))
    return {"thread_id": session_id}
