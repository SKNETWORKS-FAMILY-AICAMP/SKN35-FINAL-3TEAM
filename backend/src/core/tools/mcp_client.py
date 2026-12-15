"""MCP 서버 접속·호출 공통 코드 (Streamable HTTP, 호출마다 새로 연결).

도구 파일(gmail·drive·market·extra_mcp)은 입력 형식과 결과 가공만 맡고, 접속은 여기를 지난다.
call() 은 접속·응답 실패를 예외로 올리고, 서버가 거절한 요청은 ok=False 로 돌려준다.
다시 시도하지 않는다 (발송·저장은 응답만 잃었을 수 있다).
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client


@dataclass(frozen=True)
class McpReply:
    ok: bool
    text: str  # 텍스트 블록을 이은 것
    data: Any = None  # structured_content
    others: int = 0  # 텍스트가 아닌 블록 수 (이미지 등)

    @property
    def content(self) -> str:
        """LLM 에 줄 문자열. 구조화 결과가 있으면 JSON, 없으면 텍스트."""
        return json.dumps(self.data, ensure_ascii=False) if self.data is not None else self.text


class McpServer:
    def __init__(self, url: str, *, setting: str = "MCP URL", token: str | None = None, timeout: float = 25,
                 client_factory: Callable[[], Client] | None = None) -> None:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
            raise ValueError(f"{setting}: 사용자 정보가 없는 HTTP(S) 주소여야 합니다.")
        self.url, self.token, self.timeout = url, token, timeout
        self._client_factory = client_factory  # 테스트에서 가짜·메모리 연결로 바꿀 때

    @classmethod
    def from_env(cls, prefix: str) -> McpServer | None:
        """{prefix}_URL · {prefix}_TOKEN. 주소가 비어 있으면 None (그 도구를 등록하지 않는다)."""
        url = os.environ.get(f"{prefix}_URL", "").strip()
        return cls(url, setting=f"{prefix}_URL", token=os.environ.get(f"{prefix}_TOKEN")) if url else None

    @asynccontextmanager
    async def session(self, timeout: float | None = None):
        if self._client_factory is not None:
            async with self._client_factory() as client:
                yield client
            return
        timeout = timeout or self.timeout
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        async with httpx2.AsyncClient(headers=headers, timeout=httpx2.Timeout(timeout, connect=5)) as http:
            async with Client(streamable_http_client(self.url, http_client=http), read_timeout_seconds=timeout) as client:
                yield client

    async def call(self, name: str, arguments: dict, *, timeout: float | None = None) -> McpReply:
        async with self.session(timeout) as client:
            result = await client.call_tool(name, arguments)
        texts = [block.text for block in result.content if getattr(block, "type", None) == "text"]
        return McpReply(not result.is_error, "\n".join(texts), result.structured_content,
                        len(result.content) - len(texts))

    async def list_tools(self) -> list:
        async with self.session() as client:
            return (await client.list_tools()).tools


def user_map_from_env(setting: str) -> dict[str, str]:
    """개발용: 플랫폼 user_id 와 MCP 계정 사번이 다를 때의 매핑 (JSON 객체)."""
    mapping = json.loads(os.environ.get(setting, "{}"))
    if not isinstance(mapping, dict) or not all(
        isinstance(key, str) and key and isinstance(value, str) and value for key, value in mapping.items()
    ):
        raise ValueError(f"{setting}은 사용자 ID를 사번에 연결하는 JSON 객체여야 합니다.")
    return mapping
