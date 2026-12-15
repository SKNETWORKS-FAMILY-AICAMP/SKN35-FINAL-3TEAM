"""Account connections delegated to the configured organization provisioner."""

import asyncio
import os
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException

from app.routers.auth import CurrentUser
from core.tools.mcp_client import McpServer, user_map_from_env

router = APIRouter(prefix="/api/connections", tags=["connections"])
Provider = Literal["gmail", "drive"]
PREFIXES = {"gmail": "GMAIL_MCP", "drive": "GDRIVE_MCP"}


@router.get("")
async def connections(user: CurrentUser):
    async def status(provider: str, prefix: str):
        try:
            server = McpServer.from_env(prefix)
            if server is None:
                return {"provider": provider, "status": "unconfigured"}
            owner = user_map_from_env(f"{prefix}_USER_MAP").get(user.login_id, user.login_id)
            reply = await asyncio.wait_for(server.call("account_connection_status", {"requester_id": owner}), timeout=5)
            if not reply.ok or not isinstance(reply.data, dict):
                return {"provider": provider, "status": "unknown"}
            state = "simulated" if reply.data.get("simulated") else (
                "connected" if reply.data.get("connected") else "disconnected")
            return {"provider": provider, "status": state}
        except Exception:
            return {"provider": provider, "status": "unreachable"}

    return await asyncio.gather(*(status(provider, prefix) for provider, prefix in PREFIXES.items()))


@router.post("/{provider}/connect")
async def start_connection(provider: Provider, _user: CurrentUser):
    url = os.getenv(f"ARGUS_{provider.upper()}_CONNECTION_PORTAL", "").strip()
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise HTTPException(503, "조직의 계정 연결 포털이 설정되지 않았습니다.")
    return {"url": url}
