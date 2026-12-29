import asyncio
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from agents.deep.builder import MissingTools
from agents.workflow.compiler import load_workflow_config
from app.routers import (admin, agents, attachments, auth, chat, collections, connections, documents, employees, inbox, knowledge,
                         memories, runs, screen_roles, templates, workflows)
from app.services.agent_execution import AgentExecution
from app.services.agent_sharing import ShareDenied, ShareError, ShareNotFound
from app.services.attachments import unreadable_docs
from app.services.documents import DocumentStore, load_forms
from app.services.file_forms import load_file_forms
from app.services.form_fills import FormFills
from app.services.inbox import DbInboxStore, InboxStore
from app.services.live_runs import LiveRuns
from app.services.mcp_servers import McpError, McpHub
from app.services.model_usage import DbUsageStore
from app.services.runs import DbApprovalStore, Runner
from app.services.workflow_triggers import scheduler
from core.tools.mcp_client import McpServer
from core.tools.scheduled_actions import scheduled_action_worker
from core.checkpoint import open_checkpointer
from core.config import config_path, load_yaml
from core.middleware.egress import EgressPolicy, EgressTexts
from core.middleware.injection_guard import InjectionGuard
from core.middleware.memory import UserMemoryBackend, memory_config
from core.middleware.stack import GuardDeps, load_middleware_config, middleware_factory, tool_middleware
from core.models import build_chat_model, load_catalog
from core.safeguard import ContentCheck, judge_for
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
    _app.state.publish_judge = judge_for("publish_check")  # 게시 때 지시문 판정 (Kanana Prompt). 꺼져 있으면 None
    _app.state.documents = DocumentStore(root / "data" / "documents.sqlite3", load_forms(config_path("document_forms")))
    _app.state.form_fills = FormFills(_app.state.documents, load_file_forms(config_path("file_forms")))
    _app.state.inbox = DbInboxStore(session_scope)
    _app.state.legacy_inbox = InboxStore(root / "data" / "inbox.sqlite3")
    try:
        if not os.environ.get("DATABASE_URL"):
            yield
            return
        wraps: list = []
        # 사내 문서 검색·첨부 판독: 임베딩 모델 경로가 있으면 팀 DB(pgvector). 없으면 문서 검색 없이 파일 첨부 판독만
        doc_tools, attachment_tool = doc_tools_from_env()
        tools = await build_tools(root / "data", documents=_app.state.documents, doc_tools=doc_tools,
                                  attachment_tool=attachment_tool, expose_wrap=wraps.append,
                                  form_fills=_app.state.form_fills)
        _app.state.mcp_hub = McpHub(tools, wrap=wraps[0])  # 관리자가 등록한 MCP 서버의 툴을 같은 목록에 넣고 뺀다
        await _app.state.mcp_hub.start()
        models = load_catalog()
        stores = build_permission_stores(load_permission_config(), unreadable=unreadable_docs)
        _app.state.policy_checker = stores.checker  # 관리자가 규칙을 바꾸면 캐시를 비운다
        middleware_config = load_middleware_config()
        # 외부 모델 권한·외부 MCP 반출 검사. 툴 → 서버 표는 McpHub 가 관리자 설정대로 그 자리에서 고친다
        egress = EgressPolicy(stores.checker, stores.audit, _app.state.mcp_hub.destinations,
                              EgressTexts(**middleware_config.always["egress"]))
        guards = GuardDeps(checker=stores.checker, audit=stores.audit, tools=tools, egress=egress,
                           injection_guard=InjectionGuard.from_env(), content_check=ContentCheck.from_config(),
                           doc_grades=stores.doc_grades,
                           memory=UserMemoryBackend(memory_config(middleware_config.memory, middleware_config.always["pii"]),
                                                    session_scope))
        async with open_checkpointer(min_size=1, max_size=5) as checkpointer:
            _app.state.agent_execution = AgentExecution(
                tools=tools,
                resolve_model=lambda model_id: build_chat_model(models.get(model_id)),
                middleware=middleware_factory(middleware_config, guards, models),
                checkpointer=checkpointer,
                runner=Runner(DbApprovalStore(), DbUsageStore()),
                tool_middleware=lambda: tool_middleware(middleware_config, guards, None),
                egress=egress,
            )
            _app.state.live_runs = LiveRuns(_app.state.agent_execution)
            if os.environ.get("CLOSE_INTERRUPTED_RUNS", "").strip().lower() == "true":
                await _app.state.live_runs.close_interrupted()
            background = [asyncio.create_task(_app.state.live_runs.sweep(load_workflow_config().sweep_seconds)),
                          asyncio.create_task(scheduler(_app.state.live_runs))]  # 멈춘 실행 정리, 예약 실행
            mail = load_yaml("tools.yaml")["platform_mail"]
            mail_server = McpServer.from_env("GMAIL_MCP") if mail["schedule"] in tools else None
            background.append(asyncio.create_task(scheduled_action_worker(
                mail_server, enabled_mail=lambda: mail["schedule"] in tools and mail["send"] in tools)))
            try:
                yield
            finally:
                for task in background:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
    finally:
        await dispose_engine()


app = FastAPI(title="Agent Argus API", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(auth.users_router)
app.include_router(connections.router)
app.include_router(screen_roles.router)
for router in (agents.router, admin.router, attachments.router, attachments.library_router, chat.router, collections.router, documents.router,
               employees.router, inbox.router, knowledge.router, knowledge.admin_router, knowledge.dept_router, knowledge.library_router,
               memories.router, runs.router, templates.router, workflows.router):
    app.include_router(router, dependencies=[Depends(screen_roles.enforce_screen)])


@app.get("/api/health", include_in_schema=False)
async def health():
    """컨테이너·배포가 서버가 다 떴는지 본다 (로그인 없이). 시작 준비(lifespan)가 끝나야 응답한다."""
    return {"status": "ok"}


@app.exception_handler(McpError)
async def mcp_error(_request: Request, error: McpError):
    return JSONResponse({"detail": str(error)}, status_code=error.status)


@app.exception_handler(ShareError)
async def share_error(_request: Request, error: ShareError):
    statuses = {ShareDenied: 403, ShareNotFound: 404}
    return JSONResponse({"detail": str(error)}, status_code=statuses.get(type(error), 409))


@app.exception_handler(MissingTools)
async def missing_tools(_request: Request, error: MissingTools):
    return JSONResponse({"detail": str(error)}, status_code=422)


def selector_loop():
    """psycopg needs the selector loop on Windows."""
    return asyncio.SelectorEventLoop()
