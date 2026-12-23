"""모델 사용량 저장 (model_usage). 에이전트·워크플로 실행은 services/runs.py 의 Runner 가, 그 밖에 모델을 부르는 곳은 직접 연다.

    async with measure(store, "draft", login_id):
        await model.ainvoke(...)

기록하지 못해도 하던 일은 그대로 이어 간다.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import asdict, dataclass
from typing import Literal, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.usage import Failure, Meter, failure_of, measuring
from db.engine import session_scope
from db.models import ModelUsage, User

logger = logging.getLogger(__name__)

Kind = Literal["chat", "test", "workflow", "draft", "share_check", "icon"]


@dataclass
class Measured:
    """잰 결과. 안에서 status·failure 를 바꿀 수 있다. 예외로 끝나면 measure() 가 채운다."""

    status: Literal["completed", "waiting", "failed", "cancelled"] = "completed"
    failure: Failure | None = None


@dataclass(frozen=True)
class UsageRecord:
    kind: Kind
    login_id: str
    thread_id: str | None
    agent_id: str | None  # RunContext.agent_id
    result: Measured
    meter: Meter
    elapsed_ms: int


class UsageStore(Protocol):
    async def save(self, record: UsageRecord) -> None: ...


class DbUsageStore:
    def __init__(self, sessions: Callable[[], AbstractAsyncContextManager[AsyncSession]] = session_scope) -> None:
        self.sessions = sessions

    async def save(self, record: UsageRecord) -> None:
        async with self.sessions() as session:
            user = (await session.execute(select(User.id, User.dept_id).where(User.login_id == record.login_id))).first()
            failure = record.result.failure
            common = {
                "run_id": uuid.uuid4(), "kind": record.kind, "thread_id": record.thread_id,
                "agent_id": int(record.agent_id) if record.agent_id is not None else None,
                "user_id": user.id if user else None, "dept_id": user.dept_id if user else None,
                "status": record.result.status, "elapsed_ms": record.elapsed_ms,
                "failure_kind": failure.kind if failure else None, "failure_type": failure.type if failure else None,
            }
            # 모델을 한 번도 부르지 않은 실행도 시간·실패를 알 수 있게 모델 없이 한 줄 남긴다
            rows = [{"model_id": model_id, "model_name": name, **asdict(calls)}
                    for (model_id, name), calls in record.meter.models.items()] or [{}]
            session.add_all(ModelUsage(**common, **row) for row in rows)
            await session.commit()


@asynccontextmanager
async def measure(store: UsageStore | None, kind: Kind, login_id: str, *, thread_id: str | None = None,
                  agent_id: str | None = None) -> AsyncIterator[Measured]:
    """이 안에서 부른 모델을 모두 모아 끝날 때(실패·중지 포함) 저장한다. store 가 없으면 재기만 한다."""
    result, started = Measured(), time.monotonic()
    with measuring() as meter:
        try:
            yield result
            if meter.all_failed and result.failure is None:  # 부른 쪽이 모델 오류를 삼키고 넘어간 것
                result.status, result.failure = "failed", meter.last_failure
        except asyncio.CancelledError:
            result.status = "cancelled"
            raise
        except Exception as error:
            result.status, result.failure = "failed", failure_of(error)
            raise
        finally:
            if store is not None:
                record = UsageRecord(kind, login_id, thread_id, agent_id, result, meter,
                                     round((time.monotonic() - started) * 1000))
                try:
                    await store.save(record)
                except Exception:
                    logger.exception("모델 사용량을 저장하지 못했습니다: %s", kind)
