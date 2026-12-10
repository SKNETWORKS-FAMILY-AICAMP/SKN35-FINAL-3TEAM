"""앱이 쓰는 구현 묶음. 서버가 뜰 때 한 번 만들고, 테스트에서는 가짜로 바꿔 끼운다."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from openai import NotFoundError

from contracts.harness import LLMClient
from contracts.permission import AuditLogger, Decision, PermissionChecker
from harness.grounding import DEFAULT_RULES, LookupRule
from services.bundles import BundleRecordingTool, RecordBundleStore
from harness.llm import OpenAICompatLLM, with_options as llm_with_options
from harness.local_math import LocalMathClient
from permission import create_checker
from permission.approval import FutureApprovalHandler
from permission.audit import JsonlAuditLogger
from permission.customer_mail import CustomerMailRule
from permission.policy import load_approvers, load_policy
from services.agents import InMemoryAgentStore, InMemoryShareRequestStore
from services.tool_access import DbToolAccess, InMemoryToolAccess, ToolAccess, ToolAccessChecker
from services.customer_notices import DbNoticeLog, NoticeLog
from services.documents import DbDocumentStore, DocumentStore, load_forms
from services.inbox import DbInboxStore, InboxStore
from services.mail_accounts import GmailAccountResolver
from services.mail_dispatches import MailDispatchStore
from services.sessions import InMemorySessionStore
from services.templates import InMemoryTemplateStore, load_templates
from services.auth import AuthService
from services.users import UserDirectory
from services.uploads import UploadStore
from tools.arithmetic import arithmetic_tools
from tools.calculate import CalculateTool
from tools.parse_doc import DEFAULT_TIMEOUT as DEFAULT_PARSE_TIMEOUT
from tools.parse_doc import ParseDocTool
from tools.registry import SimpleToolRegistry
from tools.read_doc import ReadDocTool
from tools.get_review_case import GetReviewCaseTool
from tools.review_store import ReviewStore
from tools.search_doc import SearchDocsTool
from tools.submit_review_request import SubmitReviewRequestTool
from tools.today import TodayTool
from tools.gmail import build_gmail_tools
from tools.drive import build_drive_tools
from tools.fill_document import FillDocumentTool
from tools.loans import LoanStore, LoansMaturingTool
from tools.market import build_market_tools, report_service
from tools.extra_mcp import build_extra_mcp_tools  # 외부 MCP 범용 연결 (EXTRA_MCP_URLS, 로컬 시험용)
from tools.maturity_alert import SendMaturityAlertTool
from tools.maturity_notice import PrepareMaturityNoticesTool, SendMaturityNoticeTool

REPO_ROOT = Path(__file__).resolve().parents[4]
log = logging.getLogger("uvicorn.error")

# 모든 에이전트 앞에 붙는 공통 규칙. 에이전트별 역할 지시는 services/chat.py 에서 뒤에 붙인다.
DEFAULT_SYSTEM_PROMPT = """너는 은행 직원의 업무를 돕는 사내 AI 비서다. 답을 읽는 사람은 바쁜 일반 직원이다.

[답하는 방식]
- 질문에 바로 답한다. 첫 문장이 결론이다.
- 짧게 쓴다. 대부분 1~5문장이면 충분하다. 항목·단계가 여러 개일 때만 "- " 목록이나 번호 목록을 쓰고,
  표는 비교할 값이 여러 개일 때만 쓴다. 굵은 글씨는 꼭 필요한 한두 곳에만 쓴다.
- 쓰지 않는 것: 인사, 질문 되풀이, "~에 대해 알려 드리겠습니다" 같은 머리말, "도움이 되셨길 바랍니다" 같은 맺음말,
  "검색해 보겠습니다"·"도구를 실행한 결과" 같은 작업 과정 설명.
- 존댓말(~입니다, ~합니다)로, 한국어로 쓴다. 일본어·중국어 단어나 어미를 섞지 않는다 (번역 요청·원문 인용은 예외).
- 툴 이름, 함수 이름, 문서 ID, 문단 ID(chunk_id), JSON 같은 내부 값은 답에 절대 쓰지 않는다.

[사내 문서를 근거로 답할 때]
- 이번에 검색하거나 열어 본 원문에 있는 내용만 쓴다. 숫자·기간·금액은 원문에 적힌 그대로 옮긴다.
- 근거로 쓴 문서는 맨 마지막 줄에 한 번만 "근거: 문서명 조항" 형식으로 적는다. 화면이 이 줄을 원문 바로가기로 바꿔 보여 준다.
  예) 근거: 영업점 서류 처리 공통 지침 제2절 1항
- 문서를 확인하지 않았거나 심사 건 조회·날짜 계산처럼 문서가 아닌 결과로 답했으면 "근거:" 줄을 쓰지 않는다.
- 확인하지 않은 문서 이름이나 조항 번호는 절대 쓰지 않는다. 찾지 못했으면 찾지 못했다고 짧게 말한다.

[툴 쓰는 법]
- 사용자는 툴을 직접 쓸 수 없다. 더 확인할 게 있으면 네가 직접 툴을 불러 확인한 뒤 답한다.
  "검색해 드릴까요?"처럼 되묻지 않는다.
- 회사 제도(휴가·급여·여비·복무)나 예금·대출·외환 업무의 기준을 물으면 일반 상식·법령으로 답하지 말고 사내 문서부터 찾는다.
- 사내 문서를 검색했는데 결과에 본문이 없으면, 관련 있어 보이는 문단의 원문을 열어 읽고 나서 답한다.
- 권한이 없다는 결과를 받으면 다른 방법으로 우회하지 말고 이유를 알려 준다.
- 메일 초안을 요청하면 '제목: ...' 다음에 본문을 쓴다. 초안 작성만으로 메일을 보내지 않는다.
  받는 사람을 아직 정하지 않았다면 주소를 지어내거나 묻지 말고, 답 아래 '메일로 보내기'에서 직원을 고르도록 안내한다.

아래에 이 에이전트의 역할 지시가 이어질 수 있다. 역할 지시와 위 규칙이 부딪히면 위 규칙을 따른다."""


@dataclass
class AppServices:
    llm: LLMClient
    tools: SimpleToolRegistry
    checker: PermissionChecker
    approvals: FutureApprovalHandler
    audit: AuditLogger
    users: UserDirectory
    mail_dispatches: MailDispatchStore = field(default_factory=lambda: MailDispatchStore(REPO_ROOT / "data/mail_dispatches.sqlite3"))
    sessions: InMemorySessionStore = field(default_factory=InMemorySessionStore)
    agents: InMemoryAgentStore = field(default_factory=InMemoryAgentStore)
    share_requests: InMemoryShareRequestStore = field(default_factory=InMemoryShareRequestStore)
    uploads: UploadStore = field(default_factory=lambda: UploadStore(REPO_ROOT / "data/uploads"))
    templates: InMemoryTemplateStore = field(default_factory=InMemoryTemplateStore)
    inbox: InboxStore = field(default_factory=lambda: InboxStore(REPO_ROOT / "data/inbox.sqlite3"))
    documents: DocumentStore = field(default_factory=lambda: DocumentStore(REPO_ROOT / "data/documents.sqlite3"))
    draft_llm: LLMClient | None = None  # 에이전트 초안 전용 (더 큰 모델). 없으면 llm 을 쓴다
    max_turns: int = 10
    tool_timeout: float | None = 30.0
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    # 조회 규칙 (harness/grounding.py): 문서·만기 대출·금리·환율 질문은 조회 결과 없이 답하지 않는다. () 면 끔
    lookup_rules: tuple[LookupRule, ...] = DEFAULT_RULES
    require_review_lookup: bool = True  # 심사 건의 상태는 실제 조회 결과로만 안내
    # 플래너 하네스 (harness/plan_runner.py): 계획을 세우고 단계마다 툴 하나씩 붙여 실행. False 면 예전 루프
    use_planner: bool = False
    auth: AuthService | None = None  # AUTH_MODE=session 이면 로그인(쿠키·DB 세션). None 이면 개발용 X-User-Id
    tool_access: InMemoryToolAccess | DbToolAccess = field(default_factory=InMemoryToolAccess)
    # 에이전트에 고정할 수 있는 문서·문서 등급 (knowledge/catalog.py). None = 문서 고정을 쓰지 않음 (DOC_STORE=file)
    doc_catalog: Any = None

    def __post_init__(self) -> None:
        self.checker = ToolAccessChecker(self.tool_access, self.checker)

    async def pinned_doc_ids(self, agent_id: str | None) -> list[int] | None:
        """에이전트 고정 문서 (문서 검색 도구의 범위). 에이전트가 없거나 고정하지 않았으면 None = 볼 수 있는 문서 전체."""
        agent = await self.agents.get(agent_id) if agent_id else None
        if agent is None or not agent.doc_ids:
            return None
        return [int(d) for d in agent.doc_ids if str(d).isdigit()]

    async def available_tools(self) -> SimpleToolRegistry:
        policies = await self.tool_access.all()
        tools = []
        for spec in await self.tools.specs():
            if policies.get(spec.name, ToolAccess()).enabled:
                tool = await self.tools.get(spec.name)
                if tool is not None:
                    tools.append(tool)
        return SimpleToolRegistry(tools)


def llm_from_env() -> LLMClient:
    """LLM_PROVIDER=openai (기본, Ollama 등 OpenAI 호환) | local_math (LLM 없이 사칙연산 데모)."""
    provider = os.environ.get("LLM_PROVIDER", "openai")
    if provider == "local_math":
        return LocalMathClient()
    if provider != "openai":
        raise ValueError(f"알 수 없는 LLM_PROVIDER: {provider}")
    if os.environ.get("LLM_MODEL"):
        return OpenAICompatLLM.from_env()
    # 기본: 컨텍스트를 늘린 qwen3:8b-24k (config/ollama/README.md). 아직 안 만들었으면 qwen3:8b 로 대신한다
    return FallbackLLM(OpenAICompatLLM.from_env(model=CHAT_MODEL), OpenAICompatLLM.from_env(model=CHAT_MODEL_FALLBACK))


CHAT_MODEL = "qwen3:8b-24k"
CHAT_MODEL_FALLBACK = "qwen3:8b"


class FallbackLLM:
    """먼저 primary 를 부르고, 그 모델이 서버에 없으면(404) fallback 으로 대신한다.

    초안 전용 큰 모델(qwen3:14b)이나 컨텍스트를 늘린 채팅 모델(qwen3:8b-24k)을
    아직 만들지 않은 팀원도 그대로 돌릴 수 있게 하려는 것.
    연결 실패·타임아웃은 대신하지 않고 그대로 올린다 (느린 것과 없는 것은 다르다).
    """

    def __init__(self, primary: LLMClient, fallback: LLMClient) -> None:
        self.primary, self.fallback = primary, fallback
        self._missing = False

    def with_options(self, **extra) -> FallbackLLM:
        """두 모델 모두 요청 값(temperature 등)만 바꾼 FallbackLLM (harness/llm.planning_llm)."""
        clone = FallbackLLM(llm_with_options(self.primary, **extra), llm_with_options(self.fallback, **extra))
        clone._missing = self._missing
        return clone

    async def chat(self, messages, tools):
        if not self._missing:
            try:
                return await self.primary.chat(messages, tools)
            except NotFoundError:
                self._missing = True
                log.warning("모델 %s 이 없어 %s 로 대신합니다 (config/ollama/README.md 참고)",
                            getattr(self.primary, "model", "?"), getattr(self.fallback, "model", "?"))
        return await self.fallback.chat(messages, tools)

    async def chat_required_tool(self, messages, tool):
        """둘 다 툴 호출 강제를 지원할 때만 쓴다 (RequiredToolLLMClient)."""
        if not self._missing:
            try:
                return await self.primary.chat_required_tool(messages, tool)
            except NotFoundError:
                self._missing = True
        return await self.fallback.chat_required_tool(messages, tool)


def draft_llm_from_env(chat_llm: LLMClient) -> LLMClient:
    """DRAFT_LLM_MODEL (기본 qwen3:14b) 로 초안 전용 LLM 을 만든다. 비우면 채팅 모델을 그대로 쓴다."""
    env = os.environ.get
    model = env("DRAFT_LLM_MODEL", "qwen3:14b").strip()
    if env("LLM_PROVIDER", "openai") != "openai" or not model or model == env("LLM_MODEL", "qwen3:8b"):
        return chat_llm
    primary = OpenAICompatLLM(
        base_url=env("DRAFT_LLM_BASE_URL") or env("LLM_BASE_URL", "http://localhost:11434/v1"),
        model=model,
        api_key=env("DRAFT_LLM_API_KEY") or env("LLM_API_KEY", "ollama"),
        timeout=float(env("DRAFT_LLM_TIMEOUT_SECONDS", "300")),
    )
    return FallbackLLM(primary, chat_llm)


FIXTURES = REPO_ROOT / "data/fixtures"
DOCUMENT_FORMS = REPO_ROOT / "config/document_forms"
REPORT_TEMPLATES = REPO_ROOT / "config/report_templates"  # 시장 리포트 양식 (dy)


def build_tools(doc_path: str | Path = FIXTURES / "doc_chunks.json", upload_dir: str | Path | None = None,
                parse_timeout: float | None = DEFAULT_PARSE_TIMEOUT,
                holiday_path: str | Path | None = FIXTURES / "business_holidays_demo.json", review_store: ReviewStore | None = None,
                upload_store: UploadStore | None = None, doc_tools: list | None = None,
                loan_store: LoanStore | None = None, inbox: InboxStore | None = None,
                documents: DocumentStore | None = None, notices: NoticeLog | None = None,
                gmail_account_resolver: GmailAccountResolver | None = None) -> list:
    """로컬 도구와 환경변수로 활성화한 Gmail MCP 도구를 함께 등록한다.
    doc_tools 를 주면 파일 예시 대신 그 문서 검색·열람 도구를 쓴다 (DOC_STORE=db → tools/db_docs.py)."""
    doc = Path(doc_path)
    uploads = Path(upload_dir) if upload_dir else REPO_ROOT / "data/uploads"
    upload_store = upload_store or UploadStore(uploads)
    review_store = review_store or ReviewStore(
        REPO_ROOT / "data/fixtures/review_cases.json",
        Path(os.environ.get("REVIEW_REQUEST_DB_PATH", str(REPO_ROOT / "data/review_requests.sqlite3"))),
    )
    loan_store = loan_store or LoanStore(FIXTURES / "loans_demo.json")
    inbox = inbox or InboxStore(REPO_ROOT / "data/inbox.sqlite3")
    documents = documents or DocumentStore(REPO_ROOT / "data/documents.sqlite3", load_forms(DOCUMENT_FORMS))
    notices = notices or NoticeLog(REPO_ROOT / "data/customer_notices.sqlite3")
    # 양식(config/document_forms)의 source.provider 이름 → 조회 함수. 새 서류의 데이터는 여기에 한 줄 추가한다
    providers = {"loans_maturing": lambda principal, params: loan_store.maturing(principal, params["days"])}
    gmail = build_gmail_tools(account_resolver=gmail_account_resolver)
    mailer = next((tool for tool in gmail if tool.spec.name == "send_mail"), None)
    keep_original = os.environ.get("UPLOAD_KEEP_ORIGINAL", "0").lower() in ("1", "true", "on")
    parse_tool = ParseDocTool(uploads, timeout=parse_timeout, uploads=upload_store, keep_original=keep_original)
    # 데이터 묶음(contracts/data.py) 보관소. 조회 도구 결과가 묶음이면 보관하고, 양식 문서가 bundle_id 로 다시 읽는다
    bundles = RecordBundleStore(documents)
    fill = FillDocumentTool(documents, providers, bundles)
    tools = record_bundles(bundles, [
        *arithmetic_tools(), CalculateTool(), *(doc_tools or [SearchDocsTool(doc), ReadDocTool(doc)]),
        TodayTool(Path(holiday_path) if holiday_path is not None else None),
        parse_tool,
        GetReviewCaseTool(review_store), SubmitReviewRequestTool(review_store),
        LoansMaturingTool(loan_store), SendMaturityAlertTool(loan_store, inbox), PrepareMaturityNoticesTool(loan_store, notices),
        SendMaturityNoticeTool(loan_store, mailer, notices, inbox),
        fill,
        *gmail,
        *build_drive_tools(parse=parse_tool.parse_bytes),  # Drive 의 PDF·DOCX 등도 첨부와 같은 파서로 읽는다
        *build_market_tools(report_service(documents, Path(os.environ.get("REPORT_TEMPLATES_DIR", str(REPORT_TEMPLATES))))),
        *build_extra_mcp_tools(),  # EXTRA_MCP_URLS 가 비어 있으면 아무것도 등록하지 않는다
    ])
    fill.show_forms({tool.spec.name for tool in tools})  # 조회 도구가 붙은 업무의 양식만 보인다
    return tools


def record_bundles(bundles: RecordBundleStore, tools: list) -> list:
    """조회(read) 도구를 감싸 결과가 데이터 묶음이면 보관한다. 어느 업무의 도구인지 따로 적지 않는다 (묶음 형식이면 된다)."""
    return [BundleRecordingTool(tool, bundles) if tool.spec.effect == "read" else tool for tool in tools]


def db_doc_tools_from_env() -> list | None:
    """DOC_STORE=db 이면 팀 DB(pgvector) 문서 도구, 아니면 None (파일 예시를 읽는 기존 도구).
    필요한 값: DATABASE_URL, EMBEDDING_MODEL_PATH(KURE-v3 폴더). 모델은 서버가 뜰 때 미리 올린다.
    DOC_SEARCH_MODE: hybrid(기본, 벡터 + 낱말) 또는 vector(벡터만)."""
    if os.environ.get("DOC_STORE", "file").strip().lower() != "db":
        return None
    from knowledge.ingestion.embedders import KureEmbedder
    from tools.db_docs import BackgroundEmbedder, DbReadDocTool, DbSearchDocsTool

    mode = os.environ.get("DOC_SEARCH_MODE", "hybrid").strip().lower() or "hybrid"
    embedder = BackgroundEmbedder(lambda: KureEmbedder())
    log.info("문서 도구: 팀 DB(pgvector) 사용, 검색 방식 %s — KURE-v3 를 미리 불러오는 중", mode)
    return [DbSearchDocsTool(embedder, mode=mode), DbReadDocTool()]


def doc_catalog_from_env():
    """DOC_STORE=db 이면 에이전트 문서 고정에 쓰는 팀 DB 문서 목록, 아니면 None."""
    if os.environ.get("DOC_STORE", "file").strip().lower() != "db":
        return None
    from knowledge.catalog import DbDocCatalog
    return DbDocCatalog()


def users_from_env() -> tuple[UserDirectory, AuthService | None]:
    """AUTH_MODE=session: DB 사용자 + 로그인(쿠키 세션). dev(기본): config/dev_users.yaml + X-User-Id 헤더."""
    mode = os.environ.get("AUTH_MODE", "dev").strip().lower()
    if mode == "dev":
        return UserDirectory.from_yaml(os.environ.get("DEV_USERS_PATH", "config/dev_users.yaml")), None
    if mode != "session":
        raise ValueError(f"AUTH_MODE 는 dev 또는 session 이어야 합니다: {mode!r}")
    from db.engine import session_scope
    from services.auth import AuthSettings, DbUserDirectory

    users = DbUserDirectory(session_scope)
    return users, AuthService(session_scope, users, AuthSettings.from_env())


def stores_from_env() -> dict:
    """STORE=db: 에이전트·공유 요청·대화를 PostgreSQL 에 (서버를 껐다 켜도 남는다). memory(기본): 메모리."""
    store = os.environ.get("STORE", "memory").strip().lower()
    if store == "memory":
        return {}
    if store != "db":
        raise ValueError(f"STORE 는 memory 또는 db 여야 합니다: {store!r}")
    from db.engine import session_scope
    from services.db_stores import DbAgentStore, DbSessionStore, DbShareRequestStore

    log.info("저장소: 팀 DB (에이전트·공유 요청·대화)")
    return {"agents": DbAgentStore(session_scope), "share_requests": DbShareRequestStore(session_scope),
            "sessions": DbSessionStore(session_scope), "tool_access": DbToolAccess(session_scope)}


def mail_dispatches_from_env():
    """"메일로 보내기" 요청 키. STORE=db 면 PostgreSQL mail_dispatch(0026), 아니면 로컬 SQLite."""
    if os.environ.get("STORE", "memory").strip().lower() == "db":
        from db.engine import session_scope
        from services.mail_dispatches import DbMailDispatchStore

        return DbMailDispatchStore(session_scope)
    return MailDispatchStore(REPO_ROOT / "data/mail_dispatches.sqlite3")


def uploads_from_env(directory: Path):
    """대화 첨부의 연결 기록. STORE=db 면 PostgreSQL work_file, 아니면 로컬 SQLite. 실제 파일은 둘 다 directory 아래."""
    if os.environ.get("STORE", "memory").strip().lower() == "db":
        from db.engine import session_scope
        from services.uploads import DbUploadStore

        log.info("저장소: 팀 DB (대화 첨부 연결 기록 work_file)")
        return DbUploadStore(session_scope, directory)
    return UploadStore(directory)


def output_stores_from_env(forms: dict) -> tuple:
    """알림함·문서·고객 안내 발송 기록. STORE=db 면 PostgreSQL(0013) + 파일 저장소, 아니면 로컬 SQLite."""
    env = os.environ.get
    if os.environ.get("STORE", "memory").strip().lower() == "db":
        from db.engine import session_scope
        from storage import LocalStorage

        log.info("저장소: 팀 DB (알림함·문서·고객 안내 발송 기록)")
        return (DbInboxStore(session_scope), DbDocumentStore(session_scope, LocalStorage.from_env(), forms),
                DbNoticeLog(session_scope))
    return (InboxStore(Path(env("INBOX_DB_PATH", str(REPO_ROOT / "data" / "inbox.sqlite3")))),
            DocumentStore(Path(env("DOCUMENT_DB_PATH", str(REPO_ROOT / "data" / "documents.sqlite3"))), forms),
            NoticeLog(Path(env("NOTICE_DB_PATH", str(REPO_ROOT / "data" / "customer_notices.sqlite3")))))


def approval_route(approvers: dict[str, str], users):
    """정책의 approvers 대로 승인할 사람을 고른다. superior = 요청자의 상급자 (services/users.py superior_of)."""
    def route(call):
        if approvers.get(call.tool_name) == "superior":
            return users.superior_of(call.principal)
        return None

    return route


def build_from_env(*, gmail_account_resolver: GmailAccountResolver | None = None) -> AppServices:
    env = os.environ.get
    policy_path = env("PERMISSION_POLICY_PATH", "config/permissions.yaml")
    rules, default = load_policy(policy_path, default=Decision(env("PERMISSION_DEFAULT_DECISION", "ask")))
    approvers = load_approvers(policy_path)
    doc_path = env("DOC_CHUNKS_PATH", str(REPO_ROOT / "data/fixtures/doc_chunks.json"))
    holiday_path = Path(env("BUSINESS_HOLIDAYS_PATH", str(FIXTURES / "business_holidays_demo.json")))
    uploads = uploads_from_env(Path(env("UPLOAD_DIR", str(REPO_ROOT / "data/uploads"))))
    review_store = ReviewStore(
        Path(env("REVIEW_CASES_PATH", str(FIXTURES / "review_cases.json"))),
        Path(env("REVIEW_REQUEST_DB_PATH", str(REPO_ROOT / "data" / "review_requests.sqlite3"))),
    )
    # LOANS_AS_OF: 만기 계산 기준일. today(기본) = 한국 시간 오늘, file = 데이터 파일의 as_of, YYYY-MM-DD = 그 날짜로 고정
    loans_as_of = env("LOANS_AS_OF", "today").strip() or "today"
    loan_store = LoanStore(Path(env("LOANS_PATH", str(FIXTURES / "loans_demo.json"))),
                           as_of=None if loans_as_of in ("today", "file") else date.fromisoformat(loans_as_of),
                           follow_today=loans_as_of == "today")
    inbox, documents, notices = output_stores_from_env(load_forms(Path(env("DOCUMENT_FORMS_DIR", str(DOCUMENT_FORMS)))))
    llm = llm_from_env()
    users, auth = users_from_env()
    stores = stores_from_env()
    doc_tools = db_doc_tools_from_env()
    svc = AppServices(
        **stores,
        llm=llm,
        draft_llm=draft_llm_from_env(llm),
        tools=SimpleToolRegistry(build_tools(
            doc_path, upload_dir=env("UPLOAD_DIR"),
            parse_timeout=float(env("PARSE_TOOL_TIMEOUT_SECONDS", str(DEFAULT_PARSE_TIMEOUT))),
            holiday_path=holiday_path, review_store=review_store, upload_store=uploads,
            doc_tools=doc_tools, loan_store=loan_store, inbox=inbox, documents=documents, notices=notices,
            gmail_account_resolver=gmail_account_resolver,
        )),
        inbox=inbox,
        documents=documents,
        uploads=uploads,
        mail_dispatches=mail_dispatches_from_env(),
        checker=CustomerMailRule(create_checker(rules=rules, default=default), loan_store, notices),
        approvals=FutureApprovalHandler(
            float(env("PERMISSION_APPROVAL_TIMEOUT_SECONDS", "120")),
            route=approval_route(approvers, users),
            routed_timeout_seconds=float(env("PERMISSION_SUPERIOR_APPROVAL_TIMEOUT_SECONDS", "1800")),
        ),
        audit=JsonlAuditLogger(env("PERMISSION_AUDIT_LOG_PATH", "logs/permission_audit.jsonl")),
        users=users,
        auth=auth,
        templates=InMemoryTemplateStore(load_templates(env("AGENT_TEMPLATES_PATH", "config/agent_templates.yaml"))),
        max_turns=int(env("HARNESS_MAX_TURNS", "10")),
        tool_timeout=float(env("HARNESS_TOOL_TIMEOUT_SECONDS", "30")),
        use_planner=env("HARNESS_PLANNER", "1").lower() not in ("0", "false", "off", ""),
        doc_catalog=doc_catalog_from_env(),
    )
    for tool in doc_tools or ():   # 문서 검색·열람은 에이전트 고정 문서 안에서만 (tools/db_docs.py)
        tool.pinned_docs = svc.pinned_doc_ids
    return svc
