"""Assemble the practice tools using paths and services owned by the backend."""

from collections.abc import Iterable
from datetime import date
from pathlib import Path

from langchain_core.tools import BaseTool

from app.services.bundles import BundleRecordingTool, RecordBundleStore
from app.services.customer_notices import NoticeLog
from app.services.documents import DocumentStore, load_forms
from app.services.inbox import InboxStore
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

CONFIG = Path(__file__).resolve().parents[3] / "config"


async def build_tools(
    data_dir: Path,
    *,
    doc_tools: Iterable[Tool] | None = None,
    config_dir: Path = CONFIG,
    gmail_accounts: GmailAccountResolver | None = None,
    loan_as_of: date | None = None,
) -> dict[str, BaseTool]:
    """Build once at app startup. Business datasets are supplied by the caller."""
    fixtures = data_dir / "fixtures"
    upload_dir = data_dir / "uploads"
    parser = ParseDocTool(upload_dir, uploads=UploadStore(upload_dir), keep_original=True)
    loans = LoanStore(fixtures / "loans_demo.json", as_of=loan_as_of, follow_today=True)
    reviews = ReviewStore(fixtures / "review_cases.json", data_dir / "review_requests.sqlite3")
    notices = NoticeLog(data_dir / "customer_notices.sqlite3")
    inbox = InboxStore(data_dir / "inbox.sqlite3")
    documents = DocumentStore(data_dir / "documents.sqlite3", load_forms(config_dir / "document_forms"))
    bundles = RecordBundleStore(documents)
    fill = FillDocumentTool(
        documents, {"loans_maturing": lambda principal, params: loans.maturing(principal, params["days"])}, bundles
    )

    gmail = build_gmail_tools(account_resolver=gmail_accounts)
    mailer = next((tool for tool in gmail if tool.spec.name == "send_mail"), None)
    docs = list(doc_tools) if doc_tools is not None else [
        SearchDocsTool(fixtures / "doc_chunks.json"),
        ReadDocTool(fixtures / "doc_chunks.json"),
    ]
    tools: list[Tool] = [
        *arithmetic_tools(), CalculateTool(), TodayTool(fixtures / "business_holidays_demo.json"),
        *docs, parser, GetReviewCaseTool(reviews), SubmitReviewRequestTool(reviews),
        LoansMaturingTool(loans), SendMaturityAlertTool(loans, inbox),
        PrepareMaturityNoticesTool(loans, notices), fill,
        *gmail, *build_drive_tools(parse=parser.parse_bytes),
        *build_market_tools(report_service(documents, config_dir / "report_templates")),
        *await build_extra_mcp_tools(),
    ]
    if mailer is not None:
        tools.append(SendMaturityNoticeTool(loans, mailer, notices, inbox))
    fill.show_forms({tool.spec.name for tool in tools})
    return tool_registry(
        BundleRecordingTool(tool, bundles) if tool.spec.effect == "read" else tool for tool in tools
    )
