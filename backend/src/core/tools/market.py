"""금리·환율 리포트(UC-02) 도구. 기존 에이전트 ToolRegistry·권한·감사 경로를 그대로 지난다.

흐름: 조회 → 시장 DB (없는 날짜만 market MCP 가 그때 ECOS 에서 받아 저장) → (직원) 조회·리포트.
- market_snapshot: 시장 MCP(별도 프로세스, ECOS 인증키·시장 DB 연결 보관)가 시장 DB 에서 조회만 한다.
  받은 결과는 플랫폼이 보관한다 (리포트 저장 때 표를 이 원본으로 다시 만들기 위해. 모델이 넘긴 수치는 쓰지 않는다).
- 양식 검색·양식 읽기·리포트 저장: 플랫폼 안에서 시장 MCP 패키지의 작성 코드(MarketService)를 라이브러리로 쓰고,
  저장은 API 문서 저장소(services/documents.py)에 한다. 저장한 리포트는 '내 문서'에서 본다 (PDF·DOCX).
- call_market: 도구가 아닌 화면(직원 '금리·환율', 관리자 '시장 데이터')과 예약 실행이 시장 MCP 를 부를 때 쓴다.
"""

import asyncio
import inspect
import json
import logging
import os
import sqlite3
from pathlib import Path

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.tools.contracts import ToolResult, ToolSpec
from core.tools.mcp_client import McpReply, McpServer
from permission.contracts import ToolCall
from app.services.market_reports.errors import MarketError
from app.services.market_reports.service import MarketService
from core.tools.market_bundle import history_bundle, snapshot_bundle

log = logging.getLogger(__name__)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


Code = Literal["USD", "JPY", "EUR", "CNY", "BASE_RATE"]
CODES_FIELD = Field(default=None, min_length=1, max_length=5,
                    description="볼 항목만 (USD·JPY·EUR·CNY·BASE_RATE=기준금리). 생략하면 전부")


class SnapshotInput(Input):
    base_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$", description="YYYY-MM-DD. 생략하면 한국 시간 오늘")
    codes: list[Code] | None = CODES_FIELD


class HistoryInput(Input):
    # level 은 비워도 되지만 모델에게는 필수로 보인다: 선택 칸이면 라온이 채우지 않고 줄인 표에서 짐작한다
    model_config = ConfigDict(json_schema_extra={"required": ["start", "end", "level"]})
    start: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$", description="시작일 YYYY-MM-DD. 사용자가 기간을 말하지 않고 언제였는지를 물으면 종료일에서 400일 전까지 넓게 잡는다")
    end: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$", description="종료일 YYYY-MM-DD (최대 400일)")
    codes: list[Code] | None = CODES_FIELD
    level: float | None = Field(default=None, description="사용자가 어떤 값을 넘거나 그 아래로 내려간 때를 물었으면 그 값(숫자). 묻지 않았으면 null")


class SaveInput(Input):
    snapshot_id: str = Field(pattern=r"^[0-9a-f]{32}$", description="market_snapshot이 반환한 본인 조회 결과 ID")
    summary: str = Field(default="", max_length=2000, description="조회 결과로 작성한 3문장 이내 요약. 비우면 표만 저장")
    template_selection_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$", description="get_report_template이 반환한 본인 양식 선택 ID. 생략하면 기본 양식")


class SearchTemplateInput(Input):
    query: str = Field(default="", max_length=2000, description="업무 목적이나 양식 이름. 비우면 양식 목록")


class GetTemplateInput(Input):
    template_id: str = Field(pattern=r"^[a-z][a-z0-9-]{1,63}$", description="양식 검색 결과의 template_id")
    expected_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$", description="검색 결과의 template_hash. 검색 후 변경 여부 검사")


MARKET_TOOLS = {
    "search_report_templates": ("보고서 서식 검색", "업무 목적에 맞는 보고서 양식을 검색합니다. 검색 후보만으로 작성하지 말고 선택한 양식을 get_report_template으로 읽으세요.", SearchTemplateInput, "read"),
    "get_report_template": ("보고서 서식 열람", "선택한 양식의 전체 항목·필수 입력·버전을 읽습니다. template_selection_id를 저장 도구에 전달하면 읽은 버전으로 작성합니다.", GetTemplateInput, "read"),
    "market_snapshot": ("고시환율·기준금리 조회", "사내 시장 DB(매일 아침 한국은행 ECOS에서 수집)에서 하루치 USD·JPY(100엔)·EUR·CNY 환율과 기준금리를 조회합니다. 항목마다 실제 기준일·직전 대비 증감·출처를 반환합니다. codes 로 필요한 항목만 볼 수 있습니다.", SnapshotInput, "read"),
    "market_history": ("환율·기준금리 기간 추이 조회", "사내 시장 DB에서 기간(최대 400일)의 날짜별 환율·기준금리를 조회합니다. 항목마다 마지막 값과 기간 첫날 값·첫날 대비 증감(period_), 최고·최저·평균을 계산해 반환합니다. level을 넣으면 그 값을 넘거나 내려간 날도 찾아 줍니다.", HistoryInput, "read"),
    "save_morning_report": ("일일 시장동향 보고 등록", "선택한 서식으로 일일 시장동향 보고서를 등록합니다. 본인 snapshot_id·template_selection_id와 요약을 넘기세요. 표와 필수 항목은 시스템에 보관된 조회 결과로 채우며 요약을 검사합니다.", SaveInput, "write"),
}


class MarketUnavailable(RuntimeError):
    """시장 MCP 가 꺼져 있거나 요청을 거부했다 (화면에 보여도 되는 문장)."""


def _payload(reply: McpReply):
    """구조화 결과가 없으면 텍스트를 JSON 으로 읽는다. 못 읽으면 None."""
    if reply.data is not None:
        return reply.data
    try:
        return json.loads(reply.text)
    except ValueError:
        return None


async def call_market(server: McpServer, name: str, arguments: dict, *, timeout: float | None = None) -> dict:
    """시장 MCP 도구 하나를 불러 결과(dict)를 돌려준다. 실패하면 MarketUnavailable.

    timeout: 이번 호출만 더 기다릴 때 (수집·적재는 원격 DB 에 수십 건을 넣어 25초보다 오래 걸린다)."""
    try:
        reply = await server.call(name, arguments, timeout=timeout)
    except Exception as exc:
        log.warning("시장 MCP 호출 실패 (%s): %s", name, type(exc).__name__)
        raise MarketUnavailable("시장 데이터 서버에 연결하지 못했습니다. 서버 실행 상태를 확인해 주세요.") from None
    if not reply.ok:
        raise MarketUnavailable(reply.text or "시장 데이터 서버가 요청을 거부했습니다.")
    payload = _payload(reply)
    if not isinstance(payload, dict):
        raise MarketUnavailable("시장 데이터 서버의 응답 형식을 확인할 수 없습니다.")
    return payload


class MarketTool:
    """시장 MCP 를 부르는 도구 (market_snapshot). recorder 가 있으면 성공한 조회 결과를 플랫폼에 보관한다."""

    def __init__(self, name: str, server: McpServer, recorder=None):
        label, description, model, effect = MARKET_TOOLS[name]
        self.spec = ToolSpec(name, description, model.model_json_schema(), label, effect, "시장")
        self.model, self.server, self.recorder = model, server, recorder

    async def run(self, call: ToolCall) -> ToolResult:
        try:
            args = self.model.model_validate(call.arguments).model_dump(exclude_none=True)
        except ValidationError:
            return ToolResult(call.call_id, False, "시장 도구의 날짜·조회 결과 ID·요약 입력을 확인해 주세요.")
        args["requester_id"] = call.principal.user_id
        codes, level = args.pop("codes", None), args.pop("level", None)  # 플랫폼에서 쓰는 값 (시장 MCP 에는 넘기지 않는다)
        try:
            reply = await self.server.call(self.spec.name, args)
            if not reply.ok:
                return ToolResult(call.call_id, False, reply.text or "시장 MCP가 요청을 거부했습니다.")
            payload = _payload(reply)
            if self.spec.name == "market_history":
                if not isinstance(payload, dict) or not isinstance(payload.get("series"), list):
                    return ToolResult(call.call_id, False, "시장 MCP의 응답 형식을 확인할 수 없습니다.")
                bundle = history_bundle(payload, codes, level)
                return ToolResult(call.call_id, True, json.dumps(bundle, ensure_ascii=False), data=bundle)
            if not isinstance(payload, dict) or not isinstance(payload.get("text", payload.get("markdown")), str):
                return ToolResult(call.call_id, False, "시장 MCP의 응답 형식을 확인할 수 없습니다.")
            if self.recorder is not None and self.spec.name == "market_snapshot":
                # 소유자는 로그인 신원으로 붙인다. 이후 저장은 이 보관본만 읽는다.
                snapshot = {k: v for k, v in payload.items() if k not in ("snapshot_id", "markdown")}
                record = {**snapshot, "id": payload["snapshot_id"], "owner_user_id": call.principal.user_id}
                if inspect.iscoroutinefunction(self.recorder.write):
                    await self.recorder.write("snapshots", record)
                else:
                    await asyncio.to_thread(self.recorder.write, "snapshots", record)
            if self.spec.name == "market_snapshot":
                # 데이터 묶음으로 돌려준다 (보관한 조회 결과는 항목을 거르지 않은 전체. 리포트 저장은 snapshot_id 로 그것을 읽는다)
                bundle = {**snapshot_bundle(payload, codes), "snapshot_id": payload["snapshot_id"]}
                return ToolResult(call.call_id, True, json.dumps(bundle, ensure_ascii=False), data=bundle)
            return ToolResult(call.call_id, True, json.dumps(payload, ensure_ascii=False), data=payload)
        except Exception as exc:
            log.warning("시장 MCP 호출 실패 (%s): %s", self.spec.name, type(exc).__name__)
            message = "시장 MCP 서버에 연결하거나 응답을 읽지 못했습니다. 서버 실행 상태를 확인해 주세요."
            if self.spec.name == "save_morning_report":
                message += " 저장 여부가 불확실하므로 결과를 확인한 후 다시 요청해 주세요. 자동 재시도하지 않았습니다."
            return ToolResult(call.call_id, False, message)


LOCAL_TOOLS = ("search_report_templates", "get_report_template", "save_morning_report")


class LocalReportTool:
    """플랫폼 안에서 실행하는 리포트 도구. 작성 규칙은 시장 MCP 패키지 코드(MarketService)를 그대로 쓴다."""

    def __init__(self, name: str, reports: MarketService):
        label, description, model, effect = MARKET_TOOLS[name]
        self.spec = ToolSpec(name, description, model.model_json_schema(), label, effect, "시장")
        self.model, self.reports = model, reports

    async def run(self, call: ToolCall) -> ToolResult:
        try:
            args = self.model.model_validate(call.arguments).model_dump(exclude_none=True)
        except ValidationError:
            return ToolResult(call.call_id, False, "리포트 도구의 양식·조회 결과 ID·요약 입력을 확인해 주세요.")
        try:
            payload = await getattr(self.reports, self.spec.name)(call.principal.user_id, **args)
        except MarketError as exc:
            return ToolResult(call.call_id, False, str(exc))
        except (OSError, ValueError, sqlite3.Error):
            log.warning("리포트 도구 실패 (%s)", self.spec.name, exc_info=True)
            return ToolResult(call.call_id, False, "리포트 자료를 저장하거나 읽지 못했습니다.")
        if "report_id" in payload and payload.get("document"):
            # 화면은 document_id 가 있으면 다른 서류와 같은 PDF·DOCX 버튼을 붙인다
            payload = {**payload, "document_id": payload["report_id"], "document_title": payload["document"]["title"]}
        return ToolResult(call.call_id, True, json.dumps(payload, ensure_ascii=False), data=payload)


class MarketRecords:
    """MarketService 의 저장소를 API 문서 저장소로 잇는다. 리포트는 문서로, 조회 결과·양식 선택은 작업 기록으로."""

    def __init__(self, documents) -> None:
        self.documents = documents

    async def write(self, kind: str, payload: dict) -> None:
        if kind == "reports":
            await self.documents.put({**payload, "document_id": payload["id"], "owner_id": payload["owner_user_id"],
                                "kind": "market_report", "title": payload["template"]["name"]})
        else:
            await self.documents.put_record(kind, payload["id"], payload["owner_user_id"], payload)

    async def read(self, kind: str, ident: str, owner: str) -> dict:
        found = await (self.documents.get(owner, ident) if kind == "reports"
                       else self.documents.get_record(kind, ident, owner))
        if not found or (kind == "reports" and found.get("kind") != "market_report"):
            raise MarketError("열람 가능한 시장 자료를 찾을 수 없습니다.")
        return found


def report_service(documents, templates_dir: Path | None = None) -> MarketService:
    return MarketService(MarketRecords(documents), templates_dir=templates_dir)


def build_market_tools(reports: MarketService | None = None) -> list:
    """MCP 연결은 시장 조회를, reports 저장소는 리포트 도구를 활성화한다."""
    server = McpServer.from_env("MARKET_MCP")
    recorder = reports.store if reports is not None else None
    tools: list = []
    if server is not None:
        tools.extend([MarketTool("market_snapshot", server, recorder), MarketTool("market_history", server)])
    if reports is not None:
        tools += [LocalReportTool(name, reports) for name in LOCAL_TOOLS]
    return tools
