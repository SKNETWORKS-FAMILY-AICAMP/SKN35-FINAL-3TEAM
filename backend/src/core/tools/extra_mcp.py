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

import json
import logging
import os
import re
from functools import cache

from core.config import load_yaml
from core.tools.contracts import ToolResult, ToolSpec
from core.tools.mcp_client import McpReply, McpServer
from permission.contracts import ToolCall

log = logging.getLogger(__name__)

# 이름이 이 낱말로 시작하면 조회만 하는 도구로 본다. 나머지는 write.
_READ_PREFIXES = ("get", "list", "read", "search", "describe", "find", "trace", "fetch", "open", "is_", "count",
                  "next", "previous", "country", "validate", "query", "generate", "capture", "discover")
_SPEC_RE = re.compile(r"^\s*([a-z][a-z0-9_-]*)\s*(?:\[([^\]]*)\])?\s*=\s*(\S+)\s*$")
_MAX_RESULT_CHARS = 12000  # LLM 에 돌려줄 결과 길이 상한 (긴 웹 페이지 등)


_READ_NAMES = {"add_business_days", "count_business_days", "is_business_day", "next_business_day", "previous_business_day", "country_rule"}

def _effect(tool_name: str) -> str:
    name = tool_name.lower()
    return "read" if name in _READ_NAMES or name.startswith(_READ_PREFIXES) else "write"


@cache
def _error_texts() -> list[tuple[re.Pattern, str]]:
    raw = load_yaml("tools.yaml")["mcp_servers"]["extra"].get("error_texts") or []
    return [(re.compile(entry["match"], re.DOTALL), entry["text"]) for entry in raw]


@cache
def _tool_texts() -> dict[str, dict[str, str]]:
    """외부 MCP 도구의 한국어 이름·설명 ("서버__도구" 기준, tools.yaml 의 tool_texts)."""
    return load_yaml("tools.yaml")["mcp_servers"]["extra"].get("tool_texts") or {}


def _inputs(schema: dict, texts: dict) -> dict:
    """모델에게 보일 입력값. tools.yaml 의 hide·send 는 빼고, required 는 꼭 적게 한다. 적지 않은 도구는 서버가 준 그대로."""
    hide, need = [*(texts.get("hide") or ()), *(texts.get("send") or ())], texts.get("required") or ()
    if not hide and not need:
        return schema
    shown = {name: field for name, field in schema["properties"].items() if name not in hide}
    return {**schema, "properties": shown,
            "required": [name for name in shown if name in need or name in schema.get("required", ())]}


def _friendly(text: str) -> str:
    """서버가 준 영어 오류 → 이유와 다음에 할 일 (tools.yaml 의 error_texts, 위에서부터 처음 맞는 것). 없으면 받은 글 그대로."""
    return next((friendly for pattern, friendly in _error_texts() if pattern.search(text)), text)


def _result_text(reply: McpReply) -> str:
    """LLM 에 줄 텍스트. 이미지 등은 개수만 알린다."""
    text = reply.text or (reply.content if reply.data is not None else "")
    if reply.others:
        text += f"\n(텍스트가 아닌 결과 {reply.others}개: 이미지 등)"
    return text[:_MAX_RESULT_CHARS]


class ExtraMCPTool:
    """외부 MCP 도구 하나. 받은 인자를 그대로 (tools.yaml 의 send 가 있으면 더해) MCP 서버에 넘기고 결과를 돌려준다."""

    def __init__(self, server_name: str, server: McpServer, mcp_name: str, description: str, schema: dict,
                 title: str | None = None, read_only: bool | None = None, destructive: bool | None = None):
        """title·read_only: MCP 서버가 도구에 붙인 이름(title)과 조회 전용 표시(annotations.readOnlyHint).
        destructive: 덮어쓰거나 지우는 도구라는 표시(annotations.destructiveHint). 승인 카드에 보인다.
        한국어 이름은 tools.yaml 의 tool_texts 에서 찾고, 없으면 서버가 준 이름을 쓴다."""
        self.server_name, self.server, self.mcp_name = server_name, server, mcp_name
        name = f"{server_name}__{mcp_name}"
        params = schema if isinstance(schema, dict) and schema.get("type") == "object" else {"type": "object", "properties": {}}
        texts = _tool_texts().get(name, {})
        self.summary = texts.get("summary")  # 직원이 보는 한 줄
        self.send = texts.get("send") or {}  # 모델이 고르지 않고 늘 함께 보내는 값
        effect = _effect(mcp_name) if read_only is None else ("read" if read_only else "write")
        self.spec = ToolSpec(name, (texts.get("description") or description or mcp_name)[:1000], _inputs(params, texts),
                             texts.get("name") or title or f"{server_name}: {mcp_name}", effect, "외부 MCP",
                             destructive=bool(destructive) and effect != "read")

    async def run(self, call: ToolCall) -> ToolResult:
        try:
            reply = await self.server.call(self.mcp_name, {**(call.arguments or {}), **self.send})
        except Exception as exc:
            log.warning("외부 MCP 호출 실패 (%s): %s", self.spec.name, type(exc).__name__)
            return ToolResult(call.call_id, False, f"외부 MCP 서버 '{self.server_name}'에 연결하지 못했습니다. 서버 실행 상태를 확인해 주세요.")
        text = _result_text(reply)
        if not reply.ok:
            log.warning("외부 MCP 가 실패로 답함 (%s): %s", self.spec.name, text[:300])
            return ToolResult(call.call_id, False, _friendly(text) or "외부 MCP 서버가 요청을 거부했습니다.")
        return ToolResult(call.call_id, True, text, data=reply.data)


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


async def build_extra_mcp_tools() -> list:
    """EXTRA_MCP_URLS 의 서버마다 도구 목록을 받아 앱 도구로 만든다. 비어 있으면 []."""
    tools: list = []
    for name, only, url in _parse_env(os.environ.get("EXTRA_MCP_URLS", "")):
        try:
            server = McpServer(url, setting=f"EXTRA_MCP_URLS ({name})", timeout=60)
            listed = await server.list_tools()
        except Exception as exc:
            log.warning("외부 MCP '%s' 도구 목록을 받지 못해 건너뜀: %s", name, type(exc).__name__)
            continue
        picked = [t for t in listed if t.name != "account_connection_status" and (only is None or t.name in only)]
        tools += [ExtraMCPTool(name, server, t.name, t.description or "", t.input_schema, getattr(t, "title", None),
                               getattr(getattr(t, "annotations", None), "read_only_hint", None),
                               getattr(getattr(t, "annotations", None), "destructive_hint", None)) for t in picked]
        log.info("외부 MCP '%s': 도구 %d개 등록", name, len(picked))
    return tools
