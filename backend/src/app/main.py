import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.routers import admin, agents, auth, chat, lookups, memories, runs, templates, workflows
from app.services.agent_execution import AgentExecution
from app.services.agent_sharing import ShareDenied, ShareError, ShareNotFound
from app.services.mcp_servers import McpError, McpHub
from app.services.live_runs import LiveRuns
from app.services.runs import DbApprovalStore, Runner
from core.checkpoint import open_checkpointer
from core.middleware.injection_guard import InjectionGuard
from core.middleware.memory import UserMemoryBackend, memory_config
from agents.workflow.compiler import load_workflow_config
from core.middleware.stack import GuardDeps, load_middleware_config, middleware_factory, tool_middleware
from core.models import build_chat_model, load_catalog
from core.tools.catalog import build_tools
from core.tools.db_docs import doc_tools_from_env
from db.engine import dispose_engine, session_scope
from permission.store import build_permission_stores, load_permission_config


@asynccontextmanager
async def lifespan(_app: FastAPI):
    root = Path(__file__).resolve().parents[3]
    load_dotenv(root / ".env")
    _app.state.agent_execution = None
    _app.state.live_runs = None
    _app.state.mcp_hub = None
    try:
        if not os.environ.get("DATABASE_URL"):
            yield
            return
        wraps: list = []
        # 사내 문서 검색: 임베딩 모델 경로가 있으면 팀 DB(pgvector), 없으면 예시 파일
        tools = await build_tools(root / "data", doc_tools=doc_tools_from_env(), expose_wrap=wraps.append)
        _app.state.mcp_hub = McpHub(tools, wrap=wraps[0])  # 관리자가 등록한 MCP 서버의 툴을 같은 목록에 넣고 뺀다
        await _app.state.mcp_hub.start()
        models = load_catalog()
        stores = build_permission_stores(load_permission_config())
        _app.state.policy_checker = stores.checker  # 관리자가 규칙을 바꾸면 캐시를 비운다
        middleware_config = load_middleware_config()
        guards = GuardDeps(checker=stores.checker, audit=stores.audit, tools=tools,
                           injection_guard=InjectionGuard.from_env(), doc_grades=stores.doc_grades,
                           memory=UserMemoryBackend(memory_config(middleware_config.memory, middleware_config.always["pii"]),
                                                    session_scope))
        async with open_checkpointer(min_size=1, max_size=5) as checkpointer:
            _app.state.agent_execution = AgentExecution(
                tools=tools,
                resolve_model=lambda model_id: build_chat_model(models.get(model_id)),
                middleware=middleware_factory(middleware_config, guards, models),
                checkpointer=checkpointer,
                runner=Runner(DbApprovalStore()),
                tool_middleware=lambda: tool_middleware(middleware_config, guards, None),
            )
            _app.state.live_runs = LiveRuns(_app.state.agent_execution)
            sweeper = asyncio.create_task(_app.state.live_runs.sweep(load_workflow_config().sweep_seconds))
            try:
                yield
            finally:
                sweeper.cancel()
    finally:
        await dispose_engine()


app = FastAPI(title="Agent Argus API", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(agents.router)
app.include_router(admin.router)
app.include_router(chat.router)
app.include_router(lookups.router)
app.include_router(memories.router)
app.include_router(runs.router)
app.include_router(templates.router)
app.include_router(workflows.router)


@app.exception_handler(McpError)
async def mcp_error(_request: Request, error: McpError):
    return JSONResponse({"detail": str(error)}, status_code=error.status)


@app.exception_handler(ShareError)
async def share_error(_request: Request, error: ShareError):
    statuses = {ShareDenied: 403, ShareNotFound: 404}
    return JSONResponse({"detail": str(error)}, status_code=statuses.get(type(error), 409))


def selector_loop():
    """psycopg needs the selector loop on Windows."""
    return asyncio.SelectorEventLoop()
