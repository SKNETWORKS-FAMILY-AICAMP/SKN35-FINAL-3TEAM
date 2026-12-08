"""FastAPI 앱.

실행 (저장소 루트에서):
    uv run python -m uvicorn main:app --app-dir apps/api/src --reload
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from routers import activity_logs, agents, approvals, auth, chat, documents, inbox, mail, market, schedules, templates, users, uploads, workflows
from services.container import AppServices, build_from_env
from services.db_stores import UnknownUser
from services.scheduler import scheduler_from_env
from routers.knowledge_docs import router as knowledge_docs_router
from routers.page_permissions import router as page_permissions_router


def create_app(build: Callable[[], AppServices] = build_from_env) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.services = build()
        if app.state.services.auth is not None:  # 로그인 모드: DB 연결 확인 + 사용자 목록 읽기
            await app.state.services.auth.startup()
        # 예약 실행 (config/schedules.yaml). SCHEDULER_ENABLED=true 일 때만 시각에 맞춰 돈다
        app.state.scheduler = scheduler_from_env(app.state.services)
        if app.state.scheduler and os.environ.get("SCHEDULER_ENABLED", "false").strip().lower() == "true":
            app.state.scheduler.start()
        yield
        if app.state.scheduler:
            await app.state.scheduler.stop()

    app = FastAPI(title="Team Agent API", lifespan=lifespan)
    app.include_router(auth.router)
    app.include_router(activity_logs.router)
    app.include_router(knowledge_docs_router)  # 사내 문서 목록
    app.include_router(page_permissions_router)
    app.include_router(chat.router)
    app.include_router(mail.router)
    app.include_router(approvals.router)
    app.include_router(agents.router)
    app.include_router(users.router)
    app.include_router(uploads.router)
    app.include_router(templates.router)
    app.include_router(inbox.router)
    app.include_router(documents.router)
    app.include_router(schedules.router)
    app.include_router(market.router)  # 금리·환율 조회·관리 (UC-02)
    app.include_router(workflows.router)

    @app.exception_handler(UnknownUser)
    async def unknown_user(_: Request, error: UnknownUser) -> JSONResponse:
        # STORE=db 인데 요청한 사람이 DB users 표에 없음 (개발 모드에서 seed_users.py 를 안 돌린 경우)
        return JSONResponse(status_code=409, content={"detail": str(error)})

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
