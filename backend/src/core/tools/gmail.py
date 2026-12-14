"""Gmail MCP tools exposed through the platform harness and its approval policy."""

import json
import logging
import os
import re
from typing import Callable

from mcp import Client
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.tools.contracts import ToolResult, ToolSpec
from core.tools.mcp_session import mcp_session, validate_mcp_url
from permission.contracts import Principal, ToolCall
from app.services.mail_accounts import GmailAccountLink, GmailAccountResolver

log = logging.getLogger(__name__)


class MailInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class SearchMailInput(MailInput):
    query: str = Field(default="", max_length=200, description="제목·보낸 사람·본문 검색어. 비우면 최근 메일")
    max_results: int = Field(default=10, ge=1, le=20, description="최대 검색 결과 수")


class ReadMailInput(MailInput):
    thread_id: str = Field(min_length=1, max_length=64, pattern=r"^[0-9a-zA-Z_-]+$", description="검색 결과의 메일 스레드 ID")


class SendMailInput(MailInput):
    to: list[str] = Field(min_length=1, max_length=10, description="받는 사람 이메일 목록")
    subject: str = Field(min_length=1, max_length=200, description="메일 제목")
    body: str = Field(min_length=1, max_length=20000, description="일반 텍스트 본문")
    cc: list[str] = Field(default_factory=list, max_length=10, description="참조 이메일 목록")


MAIL_TOOLS = {
    "search_mail": ("메일함 검색", "연결된 본인 메일함을 검색합니다. 계정 미연결이면 연결 안내를 반환합니다.", SearchMailInput),
    "read_mail": ("메일 열람", "검색에서 받은 thread_id로 본인 메일의 본문을 읽습니다.", ReadMailInput),
    "send_mail": ("메일 발송", "본인 계정으로 메일을 보냅니다. 사용자가 발송을 요청한 경우에만 호출하며 승인 후 발송됩니다. 결과 status가 simulated이면 시험 발송이라 실제로 나가지 않은 것입니다.", SendMailInput),
}


class GmailMCPConnection:
    def __init__(self, url: str, *, token: str | None = None, user_map: dict[str, str] | None = None,
                 timeout: float = 25, client_factory: Callable[[], Client] | None = None,
                 account_resolver: GmailAccountResolver | None = None) -> None:
        validate_mcp_url(url, "GMAIL_MCP_URL")
        self.url = url
        self._token = token
        self.user_map = dict(user_map or {})
        self.timeout = timeout
        self._client_factory = client_factory
        self._account_resolver = account_resolver

    async def requester_id_for(self, principal: Principal) -> str | None:
        """로그인 사용자의 연결만 조회한다. resolver가 있으면 개발용 매핑으로 대체하지 않는다."""
        if self._account_resolver is not None:
            link = await self._account_resolver(principal.user_id)
            if link is None:
                return None
        else:
            link = GmailAccountLink(principal.user_id, self.user_map.get(principal.user_id, principal.user_id))
        if (not isinstance(link, GmailAccountLink) or link.platform_user_id != principal.user_id
                or not isinstance(link.mailbox_user_id, str)
                or re.fullmatch(r"[A-Za-z0-9_-]{1,64}", link.mailbox_user_id) is None):
            raise ValueError("로그인 사용자와 Gmail 계정 연결 정보가 맞지 않습니다.")
        return link.mailbox_user_id

    def session(self):
        return mcp_session(self.url, token=self._token, timeout=self.timeout, client_factory=self._client_factory)


class GmailTool:
    def __init__(self, name: str, connection: GmailMCPConnection) -> None:
        display_name, description, model = MAIL_TOOLS[name]
        self.spec = ToolSpec(name=name, display_name=display_name, description=description,
                             effect="send" if name == "send_mail" else "read", domain="메일",
                             parameters=model.model_json_schema())
        self._model = model
        self.connection = connection

    async def run(self, call: ToolCall) -> ToolResult:
        try:
            arguments = self._model.model_validate(call.arguments).model_dump()
        except ValidationError:
            return ToolResult(call.call_id, False, "메일 도구의 입력 형식과 길이를 확인해 주세요.")
        # 이메일 주소나 발신자를 LLM/요청 body에서 받지 않는다. 매번 서버의 연결 정보를 조회한다.
        try:
            requester_id = await self.connection.requester_id_for(call.principal)
        except Exception as error:
            log.warning("Gmail account lookup failed: %s", type(error).__name__)
            return ToolResult(call.call_id, False, "로그인 사용자의 Gmail 연결 정보를 확인할 수 없습니다. 계정 연결 상태를 확인해 주세요.")
        if requester_id is None:
            return ToolResult(call.call_id, False, "본인 Gmail 계정이 연결되지 않았습니다. 계정을 연결한 뒤 다시 요청해 주세요.")
        arguments["requester_id"] = requester_id
        try:
            async with self.connection.session() as client:
                listing = await client.list_tools()
                if self.spec.name not in {tool.name for tool in listing.tools}:
                    return ToolResult(call.call_id, False, "Gmail MCP 서버에 해당 도구가 등록되어 있지 않습니다.")
                response = await client.call_tool(self.spec.name, arguments)
        except Exception as error:
            # Do not retry writes: a lost response can follow a successful send.
            log.warning("Gmail MCP call failed (%s): %s", self.spec.name, type(error).__name__)
            message = "Gmail MCP 서버에 연결하거나 응답을 읽지 못했습니다. 서버 상태와 계정 연결을 확인해 주세요."
            if self.spec.name == "send_mail":
                message += " 발송 여부가 불확실하므로 보낸편지함을 확인한 후 재시도해 주세요."
            return ToolResult(call.call_id, False, message)

        text = "\n".join(block.text for block in response.content if getattr(block, "type", None) == "text")
        payload = response.structured_content
        if response.is_error:
            return ToolResult(call.call_id, False, text or "Gmail MCP가 작업을 거부했습니다.")
        content = json.dumps(payload, ensure_ascii=False) if payload is not None else text
        if not content:
            return ToolResult(call.call_id, False, "Gmail MCP 결과가 비어 있습니다.")
        return ToolResult(call.call_id, True, content, data=payload)


def build_gmail_tools(*, account_resolver: GmailAccountResolver | None = None) -> list[GmailTool]:
    url = os.environ.get("GMAIL_MCP_URL", "").strip()
    if not url:
        return []
    mapping = json.loads(os.environ.get("GMAIL_MCP_USER_MAP", "{}"))
    if not isinstance(mapping, dict) or not all(
        isinstance(key, str) and key and isinstance(value, str) and value
        for key, value in mapping.items()
    ):
        raise ValueError("GMAIL_MCP_USER_MAP은 사용자 ID를 사번에 연결하는 JSON 객체여야 합니다.")
    connection = GmailMCPConnection(url, token=os.environ.get("GMAIL_MCP_TOKEN"), user_map=mapping,
                                    account_resolver=account_resolver)
    return [GmailTool(name, connection) for name in MAIL_TOOLS]
