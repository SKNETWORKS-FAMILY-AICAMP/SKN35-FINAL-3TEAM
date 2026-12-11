"""외부 MCP 서버를 코드 없이 붙이는 범용 연결 (로컬 시험용).

EXTRA_MCP_URLS 에 "이름=주소" 를 쉼표로 적으면, 서버가 뜰 때 각 MCP 서버의 도구 목록을 받아 앱 도구로 등록한다.
  예) EXTRA_MCP_URLS=excel=http://127.0.0.1:9103/mcp,bizdays=http://127.0.0.1:9104/mcp
  도구를 일부만 쓰려면 이름 뒤에 [도구1;도구2] 를 붙인다. 예) excel[create_workbook;write_range]=http://...
비워 두면 아무것도 등록하지 않는다 (기존 동작 그대로).

- 도구 이름은 겹치지 않게 "서버이름__도구이름" 으로 바꾼다 (예: excel__write_range).
- effect(read/write)는 도구 이름으로 짐작한다. 모르면 write (위험한 쪽). write 도구는 에이전트 초안에 자동으로 들어가지 않는다.
- 실행 권한·감사 기록은 다른 도구와 같은 하네스 경로를 지난다 (이 파일은 MCP 호출만 한다).
- 서버가 꺼져 있으면 그 서버만 건너뛰고 경고를 남긴다 (앱 시작은 막지 않는다).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from contracts.harness import ToolResult, ToolSpec
from contracts.permission import ToolCall

log = logging.getLogger(__name__)

# 이름이 이 낱말로 시작하면 조회만 하는 도구로 본다. 나머지는 write.
_READ_PREFIXES = ("get", "list", "read", "search", "describe", "find", "trace", "fetch", "open", "is_", "count",
                  "next", "previous", "country", "validate", "query", "generate", "capture", "discover")
_SPEC_RE = re.compile(r"^\s*([a-z][a-z0-9_-]*)\s*(?:\[([^\]]*)\])?\s*=\s*(\S+)\s*$")
_MAX_RESULT_CHARS = 12000  # LLM 에 돌려줄 결과 길이 상한 (긴 웹 페이지 등)


class ExtraMCPConnection:
    """MCP 서버 하나에 대한 Streamable HTTP 연결. 호출마다 새로 연결한다 (시장 MCP 연결과 같은 방식)."""

    def __init__(self, name: str, url: str, timeout: float = 60):
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
            raise ValueError(f"EXTRA_MCP_URLS 의 '{name}' 주소는 사용자 정보가 없는 HTTP(S) 주소여야 합니다.")
        self.name, self.url, self.timeout = name, url, timeout

    @asynccontextmanager
    async def session(self):
        async with httpx2.AsyncClient(timeout=httpx2.Timeout(self.timeout, connect=5)) as http:
            async with Client(streamable_http_client(self.url, http_client=http), read_timeout_seconds=self.timeout) as client:
                yield client


_READ_NAMES = {"add_business_days"}  # 이름은 add 로 시작하지만 날짜 계산만 한다

# 화면·LLM 에 보일 한글 이름과 설명 ("서버__도구" 기준). 없는 도구는 MCP 서버가 준 영어 설명을 그대로 쓴다
KO_LABELS: dict[str, tuple[str, str]] = {
    "fetch__fetch": ("웹 페이지 읽기", "인터넷 주소(URL)의 웹 페이지를 읽어 본문을 마크다운 텍스트로 가져옵니다."),
    "memory__create_entities": ("기억 항목 만들기", "고객·업무 같은 항목을 새로 만들고 메모를 붙여 저장합니다."),
    "memory__add_observations": ("기억에 메모 추가", "이미 저장한 항목에 새 메모를 덧붙입니다."),
    "memory__search_nodes": ("기억 검색", "저장한 항목을 이름·종류·메모 내용으로 검색합니다."),
    "memory__open_nodes": ("기억 항목 열기", "이름으로 항목을 찾아 메모와 연결 관계를 모두 읽습니다."),
    "excel__create_workbook": ("엑셀 파일 만들기", "빈 엑셀 파일(xlsx)을 새로 만듭니다."),
    "excel__list_workbooks": ("엑셀 파일 목록", "엑셀 작업 폴더에 있는 파일 목록과 크기를 봅니다."),
    "excel__write_range": ("엑셀에 값 쓰기", "지정한 시트·칸부터 표 형태의 값을 씁니다. 기존 값은 덮어씁니다."),
    "excel__format_range": ("엑셀 서식 지정", "칸 범위의 글꼴·채우기·테두리·정렬·숫자 형식을 바꿉니다."),
    "excel__create_chart": ("엑셀 차트 넣기", "시트의 데이터 범위로 막대·선·원형 등 차트를 만들어 넣습니다."),
    "bizdays__add_business_days": ("영업일 더하기", "기준 날짜에 영업일 수를 더하거나 뺍니다. 나라별 주말·공휴일을 반영합니다 (한국: KR)."),
    "bizdays__count_business_days": ("영업일 수 세기", "두 날짜 사이의 영업일 수를 셉니다. 주말·공휴일은 뺍니다."),
    "bizdays__is_business_day": ("영업일인지 확인", "그 날짜가 영업일인지, 아니면 주말·공휴일인지 알려 줍니다."),
    "bizdays__next_business_day": ("다음 영업일", "그 날짜 다음에 오는 첫 영업일을 찾습니다."),
    "bizdays__previous_business_day": ("이전 영업일", "그 날짜 앞의 가장 가까운 영업일을 찾습니다."),
    "bizdays__country_rule": ("나라별 영업일 규칙", "그 나라의 주말 요일과 공휴일 반영 여부를 봅니다."),
    "mermaid__generate_mermaid_diagram": ("흐름도 그리기", "Mermaid 문법으로 흐름도·순서도·조직도 같은 그림을 만듭니다."),
    "screenshot__capture_screenshot": ("웹 화면 캡처", "웹 페이지 화면을 이미지로 캡처합니다. 일부 영역을 가릴 수 있습니다."),
}


def _effect(tool_name: str) -> str:
    name = tool_name.lower()
    return "read" if name in _READ_NAMES or name.startswith(_READ_PREFIXES) else "write"


def _result_text(result) -> str:
    """MCP 결과 블록을 LLM 에 줄 텍스트로 바꾼다. 이미지 등은 개수만 알린다."""
    parts, others = [], 0
    for block in result.content:
        if getattr(block, "type", "") == "text":
            parts.append(block.text)
        else:
            others += 1
    text = "\n".join(parts)
    if not text and result.structured_content is not None:
        text = json.dumps(result.structured_content, ensure_ascii=False)
    if others:
        text += f"\n(텍스트가 아닌 결과 {others}개: 이미지 등)"
    return text[:_MAX_RESULT_CHARS]


class ExtraMCPTool:
    """외부 MCP 도구 하나. 받은 인자를 그대로 MCP 서버에 넘기고 결과를 돌려준다."""

    def __init__(self, connection: ExtraMCPConnection, mcp_name: str, description: str, schema: dict,
                 title: str | None = None, read_only: bool | None = None):
        """title·read_only: MCP 서버가 도구에 붙인 이름(title)과 조회 전용 표시(annotations.readOnlyHint).
        서버가 알려 주면 그대로 쓰고, 없으면 KO_LABELS·도구 이름으로 짐작한다."""
        self.connection, self.mcp_name = connection, mcp_name
        name = f"{connection.name}__{mcp_name}"
        params = schema if isinstance(schema, dict) and schema.get("type") == "object" else {"type": "object", "properties": {}}
        label, ko_description = KO_LABELS.get(name, (title or f"{connection.name}: {mcp_name}", description or mcp_name))
        effect = "read" if read_only else _effect(mcp_name)
        self.spec = ToolSpec(name, ko_description[:1000], params, label, effect, "외부 MCP")

    async def run(self, call: ToolCall) -> ToolResult:
        try:
            async with self.connection.session() as client:
                result = await client.call_tool(self.mcp_name, dict(call.arguments or {}))
        except Exception as exc:
            log.warning("외부 MCP 호출 실패 (%s): %s", self.spec.name, type(exc).__name__)
            return ToolResult(call.call_id, False, f"외부 MCP 서버 '{self.connection.name}'에 연결하지 못했습니다. 서버 실행 상태를 확인해 주세요.")
        text = _result_text(result)
        if result.is_error:
            return ToolResult(call.call_id, False, text or "외부 MCP 서버가 요청을 거부했습니다.")
        return ToolResult(call.call_id, True, text, data=result.structured_content)


def _parse_env(raw: str) -> list[tuple[str, set[str] | None, str]]:
    """'이름[도구;도구]=주소, ...' → [(이름, 도구 집합 또는 None, 주소)]. 형식이 틀린 항목은 경고 후 건너뛴다."""
    out = []
    for item in filter(None, (x.strip() for x in raw.split(","))):
        m = _SPEC_RE.match(item)
        if not m:
            log.warning("EXTRA_MCP_URLS 항목 형식이 맞지 않아 건너뜀: %s", item)
            continue
        only = {t.strip() for t in m.group(2).split(";") if t.strip()} if m.group(2) else None
        out.append((m.group(1).replace("-", "_"), only, m.group(3)))
    return out


async def _list_tools(connection: ExtraMCPConnection):
    async with connection.session() as client:
        return (await client.list_tools()).tools


def _run_async(coro):
    """서버 시작 중(이벤트 루프가 이미 돌 수도 있음)에도 쓸 수 있게 별도 스레드에서 실행한다."""
    box: dict = {}

    def target():
        try:
            box["value"] = asyncio.run(coro)
        except BaseException as exc:  # 스레드 밖으로 그대로 전달
            box["error"] = exc

    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join()
    if "error" in box:
        raise box["error"]
    return box["value"]


def build_extra_mcp_tools() -> list:
    """EXTRA_MCP_URLS 의 서버마다 도구 목록을 받아 앱 도구로 만든다. 비어 있으면 []."""
    tools: list = []
    for name, only, url in _parse_env(os.environ.get("EXTRA_MCP_URLS", "")):
        try:
            connection = ExtraMCPConnection(name, url)
            listed = _run_async(_list_tools(connection))
        except Exception as exc:
            log.warning("외부 MCP '%s'(%s) 도구 목록을 받지 못해 건너뜀: %s", name, url, type(exc).__name__)
            continue
        picked = [t for t in listed if only is None or t.name in only]
        tools += [ExtraMCPTool(connection, t.name, t.description or "", t.input_schema, getattr(t, "title", None),
                               getattr(getattr(t, "annotations", None), "read_only_hint", None)) for t in picked]
        log.info("외부 MCP '%s': 도구 %d개 등록", name, len(picked))
    return tools
