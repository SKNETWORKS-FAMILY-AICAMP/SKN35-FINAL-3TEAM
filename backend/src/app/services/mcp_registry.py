"""Deployment-approved connections selected through the admin console."""

import asyncio
import json
import os
from datetime import datetime, timezone
from time import perf_counter

from sqlalchemy import select

from core.tools.extra_mcp import ExtraMCPTool
from core.tools.mcp_client import McpServer
from core.tools.registry import tool_registry
from db.models import McpRegistration

BUILTIN = {"gmail": "GMAIL_MCP", "drive": "GDRIVE_MCP", "market": "MARKET_MCP"}


def profiles() -> dict[str, str]:
    raw = json.loads(os.getenv("ARGUS_MCP_PROFILES", "{}"))
    if not isinstance(raw, dict) or not all(isinstance(value, str) and value for value in raw.values()):
        raise ValueError("ARGUS_MCP_PROFILES must map profile names to environment prefixes")
    return raw


async def probe(prefix: str, *, enabled: bool = True):
    result = {"status": "disabled", "latency_ms": None, "tools": [], "checked_at": datetime.now(timezone.utc)}
    if not enabled:
        return result, []
    start = perf_counter()
    try:
        server = McpServer.from_env(prefix)
        if server is None:
            return {**result, "status": "unconfigured"}, []
        tools = await asyncio.wait_for(server.list_tools(), timeout=5)
    except Exception:
        return {**result, "status": "unreachable"}, []
    return {**result, "status": "connected", "latency_ms": round((perf_counter() - start) * 1000),
            "tools": [tool.name for tool in tools]}, tools


async def load_registered_tools(session):
    configured = profiles()
    rows = list(await session.scalars(select(McpRegistration)))
    tools = {}
    for row in rows:
        prefix = configured.get(row.profile)
        if not prefix:
            continue
        result, published = await probe(prefix)
        if result["status"] == "connected":
            tools.update(as_registered_tools(row.name, prefix, published))
    return tools


def as_registered_tools(name, prefix, published):
    server = McpServer.from_env(prefix)
    # Administrator-registered tools default to write for policy evaluation.
    return tool_registry(ExtraMCPTool(name, server, tool.name, tool.description or "", tool.input_schema,
                                      read_only=False) for tool in published if tool.name != "account_connection_status")
