"""Assemble the practice tools using paths and services owned by the backend."""

from collections.abc import Callable, Iterable
from pathlib import Path

from langchain_core.tools import BaseTool

from app.services.bundles import BundleRecordingTool, RecordBundleStore
from app.services.documents import DocumentStore, load_forms
from app.services.form_fills import FormFills
from app.services.mail_accounts import GmailAccountResolver
from app.services.uploads import UploadStore
from core.config import config_path, load_yaml
from core.tools.calculate import CalculateTool
from core.tools.contracts import Tool
from core.tools.drive import build_drive_tools
from core.tools.extra_mcp import build_extra_mcp_tools
from core.tools.fill_document import FillDocumentTool
from core.tools.fill_form import FillFormTool
from core.tools.gmail import build_gmail_tools
from core.tools.market import build_market_tools, report_service
from core.tools.parse_doc import ParseDocTool
from core.tools.scheduled_actions import build_scheduled_action_tools
from core.tools.registry import tool_registry
from core.tools.save_document import SaveDocumentTool
from core.config import config_dir
from core.tools.today import TodayTool
from core.tools.user_files import SaveFileTool, user_folders, wrap_user_folder
from knowledge.ingestion.parser_process import ParserProcess


async def build_tools(
    data_dir: Path,
    *,
    doc_tools: Iterable[Tool] | None = None,
    attachment_tool: Tool | None = None,
    gmail_accounts: GmailAccountResolver | None = None,
    expose_wrap: Callable[[Callable[[Tool], Tool]], None] | None = None,
    documents: DocumentStore | None = None,
    form_fills: FormFills | None = None,
) -> dict[str, BaseTool]:
    """Build once at app startup. Business datasets are supplied by the caller.
    expose_wrap: 서버가 도는 중에 붙이는 툴(관리자가 등록한 MCP)도 같은 감싸기를 쓰도록 넘겨받는다."""
    registry_config = load_yaml("tools.yaml")
    tool_settings = registry_config["tools"]
    mcp_settings = registry_config["mcp_servers"]

    def enabled(tool: Tool) -> bool:
        entry = tool_settings.get(tool.spec.name)
        if entry is None:
            return tool.spec.domain == "외부 MCP"
        server = entry.get("mcp_server")
        return entry["enabled"] and (server is None or mcp_settings[server]["enabled"])

    upload_dir = data_dir / "uploads"
    attachments = attachment_tool or ParseDocTool(upload_dir, uploads=UploadStore(upload_dir), keep_original=True)
    if documents is None:
        documents = DocumentStore(data_dir / "documents.sqlite3", load_forms(config_path("document_forms")))
    bundles = RecordBundleStore(documents)
    fill = FillDocumentTool(documents, {}, bundles)
    # 직원별 폴더를 쓰는 외부 MCP(엑셀 등): 파일 경로를 직원 폴더로 고정하고, 만든 파일을 내 문서에 저장하는 도구를 붙인다
    folders = user_folders(registry_config.get("user_folders") or {}, base=data_dir.parent) if mcp_settings["extra"]["enabled"] else {}

    tools: list[Tool] = [
        CalculateTool(), TodayTool(holiday_path=config_dir() / "holidays.json"),
        *(doc_tools or ()), attachments, fill,
        SaveDocumentTool(documents, int(registry_config["saved_document_max_chars"]),
                         lambda name: any(f.makes_file(name) for f in folders.values())),
        *([FillFormTool(form_fills)] if form_fills and form_fills.forms else []),
        *(build_gmail_tools(account_resolver=gmail_accounts) if mcp_settings["gmail"]["enabled"] else []),
        *build_scheduled_action_tools(account_resolver=gmail_accounts),
        *(build_drive_tools(parse=ParserProcess().parse) if mcp_settings["drive"]["enabled"] else []),
        *build_market_tools(report_service(documents, config_path("report_templates"))),
        *(await build_extra_mcp_tools() if mcp_settings["extra"]["enabled"] else []),
    ]
    if folders:
        tools.append(SaveFileTool(folders, documents, int(registry_config["saved_file_max_mb"]) * 1024 * 1024))
    tools = [tool for tool in tools if enabled(tool)]
    fill.show_forms({tool.spec.name for tool in tools})
    def wrap(tool: Tool) -> Tool:
        tool = wrap_user_folder(tool, folders)
        return BundleRecordingTool(tool, bundles) if tool.spec.effect == "read" else tool

    if expose_wrap is not None:
        expose_wrap(wrap)
    registry = tool_registry(wrap(tool) for tool in tools)
    for name, tool in registry.items():  # 화면에 보일 한 줄. 도구 설명(description)은 모델에게 하는 지시라 직원이 읽기 어렵다
        if summary := (tool_settings.get(name) or {}).get("summary"):
            tool.metadata = {**(tool.metadata or {}), "summary": summary}
    return registry
