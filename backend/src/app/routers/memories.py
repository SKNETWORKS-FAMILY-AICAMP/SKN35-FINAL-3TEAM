"""내 기억: 에이전트가 적어 둔 사용자 기억(user_memory)을 본인이 보고 고치고 지운다.

common = 모든 에이전트가 읽는 공통 메모, agents/{id} = 그 에이전트 전용 메모.
저장 검사(개인정보·길이)와 감사 로그는 에이전트가 쓸 때와 같다 (core/middleware/memory.py).
"""

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy import select

from app.routers.auth import CurrentUser, Database
from app.services.agent_sharing import can_use_agent
from core.middleware.memory import memory_config, save_memory
from core.middleware.stack import load_middleware_config
from db.models import Agent, UserMemory

router = APIRouter(prefix="/api/me/memories", tags=["memories"])


class MemoryIn(BaseModel):
    content: str


def _out(row: UserMemory, agent_name: str | None) -> dict:
    return {"id": row.id, "agent": {"id": row.agent_id, "name": agent_name} if row.agent_id else None,
            "content": row.content, "updated_via": row.updated_via, "updated_at": row.updated_at}


@router.get("")
async def list_memories(user: CurrentUser, session: Database):
    """공통 메모가 먼저, 그다음 에이전트별 메모 (최근 고친 순)."""
    rows = await session.execute(select(UserMemory, Agent.name).outerjoin(Agent, Agent.id == UserMemory.agent_id)
                                 .where(UserMemory.user_id == user.id)
                                 .order_by(UserMemory.agent_id.is_not(None), UserMemory.updated_at.desc()))
    return [_out(row, name) for row, name in rows]


async def _row(session: Database, user_id: int, agent_id: int | None) -> UserMemory | None:
    agent = UserMemory.agent_id.is_(None) if agent_id is None else UserMemory.agent_id == agent_id
    return await session.scalar(select(UserMemory).where(UserMemory.user_id == user_id, agent))


async def _put(session: Database, user_id: int, agent_id: int | None, content: str) -> dict:
    config = load_middleware_config()
    row = await _row(session, user_id, agent_id)
    problem = await save_memory(session, memory_config(config.memory, config.always["pii"]), (user_id, agent_id), row,
                                content, via="user")
    await session.commit()
    if problem:
        raise HTTPException(422, problem)
    row = await _row(session, user_id, agent_id)
    return _out(row, await session.scalar(select(Agent.name).where(Agent.id == agent_id)) if agent_id else None)


async def _delete(session: Database, user_id: int, agent_id: int | None) -> Response:
    if (row := await _row(session, user_id, agent_id)) is not None:
        await session.delete(row)
        await session.commit()
    return Response(status_code=204)


@router.put("/common")
async def put_common(body: MemoryIn, user: CurrentUser, session: Database):
    return await _put(session, user.id, None, body.content)


@router.delete("/common", status_code=204)
async def delete_common(user: CurrentUser, session: Database):
    return await _delete(session, user.id, None)


@router.put("/agents/{agent_id}")
async def put_agent(agent_id: int, body: MemoryIn, user: CurrentUser, session: Database):
    if await _row(session, user.id, agent_id) is None and not await can_use_agent(session, agent_id, user.login_id):
        raise HTTPException(404, "쓸 수 있는 에이전트가 아닙니다.")
    return await _put(session, user.id, agent_id, body.content)


@router.delete("/agents/{agent_id}", status_code=204)
async def delete_agent(agent_id: int, user: CurrentUser, session: Database):
    return await _delete(session, user.id, agent_id)
