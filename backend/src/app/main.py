import asyncio
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from app.routers import admin, agents, auth, chat, connections, documents, runs, screen_roles, templates, workflows
from app.services.agent_execution import AgentExecution
from app.services.agent_sharing import ShareDenied, ShareError, ShareNotFound
from app.services.documents import DocumentStore, load_forms
from app.services.live_runs import LiveRuns
from app.services.mcp_registry import load_registered_tools
from app.services.runs import DbApprovalStore, Runner
from app.services.uploads import UploadStore
from app.services.workflow_triggers import scheduler
from core.checkpoint import open_checkpointer
from core.middleware.injection_guard import InjectionGuard
from core.middleware.stack import GuardDeps, load_middleware_config, middleware_factory
from core.models import build_chat_model, load_catalog
from core.tools.catalog import CONFIG, build_tools
from db.engine import dispose_engine, session_scope
from permission.store import build_permission_stores, load_permission_config


@asynccontextmanager
async def lifespan(_app: FastAPI):
    root = Path(__file__).resolve().parents[3]
    load_dotenv(root / ".env")
    _app.state.agent_execution = None
    _app.state.live_runs = None
    _app.state.documents = DocumentStore(root / "data" / "documents.sqlite3", load_forms(CONFIG / "document_forms"))
    try:
        if not os.environ.get("DATABASE_URL"):
            yield
            return
        tools = await build_tools(root / "data", documents=_app.state.documents)
        async with session_scope() as session:
            registered = await load_registered_tools(session)
        if tools.keys() & registered.keys():
            raise RuntimeError("MCP tool names overlap with the built-in registry")
        tools.update(registered)
        _app.state.uploads = UploadStore(root / "data" / "uploads")
        models = load_catalog()
        stores = build_permission_stores(load_permission_config())
        guards = GuardDeps(checker=stores.checker, audit=stores.audit, tools=tools,
                           injection_guard=InjectionGuard.from_env(), doc_grades=stores.doc_grades)
        async with open_checkpointer(min_size=1, max_size=5) as checkpointer:
            _app.state.agent_execution = AgentExecution(
                tools=tools,
                resolve_model=lambda model_id: build_chat_model(models.get(model_id)),
                middleware=middleware_factory(load_middleware_config(), guards, models),
                checkpointer=checkpointer,
                runner=Runner(DbApprovalStore()),
            )
            _app.state.live_runs = LiveRuns(_app.state.agent_execution)
            cron = asyncio.create_task(scheduler(_app.state.live_runs))
            try:
                yield
            finally:
                cron.cancel()
                with suppress(asyncio.CancelledError):
                    await cron
    finally:
        await dispose_engine()


app = FastAPI(title="Agent Argus API", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(connections.router)
app.include_router(screen_roles.router)
app.include_router(workflows.integration_router)
for router in (agents.router, admin.router, chat.router, documents.router, runs.router, templates.router, workflows.router):
    app.include_router(router, dependencies=[Depends(screen_roles.enforce_screen)])


@app.exception_handler(ShareError)
async def share_error(_request: Request, error: ShareError):
    statuses = {ShareDenied: 403, ShareNotFound: 404}
    return JSONResponse({"detail": str(error)}, status_code=statuses.get(type(error), 409))


def selector_loop():
    """psycopg needs the selector loop on Windows."""
    return asyncio.SelectorEventLoop()
