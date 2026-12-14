"""Shared MCP Streamable HTTP transport."""

from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client


def validate_mcp_url(url: str, setting: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise ValueError(f"{setting}: expected an HTTP(S) URL without user credentials.")


@asynccontextmanager
async def mcp_session(url, *, token=None, timeout=25, client_factory=None):
    if client_factory is not None:
        async with client_factory() as client:
            yield client
        return

    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx2.AsyncClient(headers=headers, timeout=httpx2.Timeout(timeout, connect=5)) as http:
        transport = streamable_http_client(url, http_client=http)
        async with Client(transport, read_timeout_seconds=timeout) as client:
            yield client
