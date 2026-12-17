"""Assemble the practice tools using paths and services owned by the backend."""

from collections.abc import Callable, Iterable
from datetime import date
from pathlib import Path

import yaml
from langchain_core.tools import BaseTool

from app.services.bundles import BundleRecordingTool, RecordBundleStore
from app.services.customer_notices import NoticeLog
from app.services.documents import DocumentStore, load_forms
from app.services.inbox import DbInboxStore, InboxStore
from app.services.mail_accounts import GmailAccountResolver
from app.services.uploads import UploadStore
from core.tools.arithmetic import arithmetic_tools
from core.tools.calculate import CalculateTool
from core.tools.contracts import Tool
from core.tools.drive import build_drive_tools
from core.tools.extra_mcp import build_extra_mcp_tools
from core.tools.fill_document import FillDocumentTool
from core.tools.get_review_case import GetReviewCaseTool
from core.tools.gmail import build_gmail_tools
from core.tools.loans import LoanStore, LoansMaturingTool
from core.tools.market import build_market_tools, report_service
from core.tools.maturity_alert import SendMaturityAlertTool
from core.tools.maturity_notice import PrepareMaturityNoticesTool, SendMaturityNoticeTool
from core.tools.parse_doc import ParseDocTool
from core.tools.read_doc import ReadDocTool
from core.tools.registry import tool_registry
from core.tools.review_store import ReviewStore
from core.tools.search_doc import SearchDocsTool
from core.tools.submit_review_request import SubmitReviewRequestTool
from core.tools.today import TodayTool
from knowledge.ingestion.parser_process import ParserProcess

CONFIG = Path(__file__).resolve().parents[3] / "config"


async def build_tools(
    data_dir: Path,
    *,
    doc_tools: Iterable[Tool] | None = None,
    attachment_tool: Tool | None = None,
    config_dir: Path = CONFIG,
    gmail_accounts: GmailAccountResolver | None = None,
    loan_as_of: date | None = None,
    expose_wrap: Callable[[Callable[[Tool], Tool]], None] | None = None,
    documents: DocumentStore | None = None,
    inbox: InboxStore | DbInboxStore | None = None,
) -> dict[str, BaseTool]:
    """Build once at app startup. Business datasets are supplied by the caller.
    expose_wrap: 서버가 도는 중에 붙이는 툴(관리자가 등록한 MCP)도 같은 감싸기를 쓰도록 넘겨받는다."""
    registry_path = config_dir / "tools.yaml"
    if not registry_path.is_file():
        registry_path = CONFIG / "tools.yaml"
    registry_config = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    tool_settings = registry_config["tools"]
    mcp_settings = registry_config["mcp_servers"]

    def enabled(tool: Tool) -> bool:
        entry = tool_settings.get(tool.spec.name)
        if entry is None:
            return tool.spec.domain == "외부 MCP"
        server = entry.get("mcp_server")
        return entry["enabled"] and (server is None or mcp_settings[server]["enabled"])

    fixtures = data_dir / "fixtures"
    upload_dir = data_dir / "uploads"
    attachments = attachment_tool or ParseDocTool(upload_dir, uploads=UploadStore(upload_dir), keep_original=True)
    loans = LoanStore(fixtures / "loans_demo.json", as_of=loan_as_of, follow_today=True)
    reviews = ReviewStore(fixtures / "review_cases.json", data_dir / "review_requests.sqlite3")
    notices = NoticeLog(data_dir / "customer_notices.sqlite3")
    if inbox is None:
        inbox = InboxStore(data_dir / "inbox.sqlite3")
    if documents is None:
        documents = DocumentStore(data_dir / "documents.sqlite3", load_forms(config_dir / "document_forms"))
    bundles = RecordBundleStore(documents)
    fill = FillDocumentTool(
        documents, {"loans_maturing": lambda principal, params: loans.maturing(principal, params["days"])}, bundles
    )

    gmail = build_gmail_tools(account_resolver=gmail_accounts) if mcp_settings["gmail"]["enabled"] else []
    mailer = next((tool for tool in gmail if tool.spec.name == "send_mail"), None)
    docs = list(doc_tools) if doc_tools is not None else [
        SearchDocsTool(fixtures / "doc_chunks.json"),
        ReadDocTool(fixtures / "doc_chunks.json"),
    ]
    tools: list[Tool] = [
        *arithmetic_tools(), CalculateTool(), TodayTool(fixtures / "business_holidays_demo.json"),
        *docs, attachments, GetReviewCaseTool(reviews), SubmitReviewRequestTool(reviews),
        LoansMaturingTool(loans), SendMaturityAlertTool(loans, inbox),
        PrepareMaturityNoticesTool(loans, notices), fill,
        *gmail, *(build_drive_tools(parse=ParserProcess().parse) if mcp_settings["drive"]["enabled"] else []),
        *build_market_tools(report_service(documents, config_dir / "report_templates")),
        *(await build_extra_mcp_tools() if mcp_settings["extra"]["enabled"] else []),
    ]
    if mailer is not None and enabled(mailer):
        tools.append(SendMaturityNoticeTool(loans, mailer, notices, inbox))
    tools = [tool for tool in tools if enabled(tool)]
    fill.show_forms({tool.spec.name for tool in tools})
    def wrap(tool: Tool) -> Tool:
        return BundleRecordingTool(tool, bundles) if tool.spec.effect == "read" else tool

    if expose_wrap is not None:
        expose_wrap(wrap)
    return tool_registry(wrap(tool) for tool in tools)
