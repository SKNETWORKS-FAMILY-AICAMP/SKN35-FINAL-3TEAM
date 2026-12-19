"""툴 인자의 URL 검사 (사내망 접근·임의 도메인 반출 막기).

인자 이름에 url·uri 가 들어간 값(글 또는 글 목록)을 URL 로 보고, 툴을 부르기 전에 검사한다.
  - http·https 만 허용한다.
  - 주소가 가리키는 IP 가 사설·루프백·링크로컬(클라우드 메타데이터)·예약 대역이면 막는다.
    도메인은 DNS 로 풀어서 본다 (10진수 IP·사내 DNS 이름도 여기서 걸린다). 풀리지 않으면 막는다.
  - allowed_domains 를 적으면 그 도메인(하위 도메인 포함)만 연다. 비우면 공개 주소는 모두 연다.
막으면 툴을 부르지 않고 이유를 툴 결과(오류)로 돌려주며, 반출 검사와 같은 감사 기록(egress_blocked)을 남긴다.
한계: 검사 뒤 MCP 서버가 다시 DNS 를 풀 때 다른 IP 를 받는 경우(DNS rebinding)는 막지 못한다.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from langchain.agents.middleware import AgentMiddleware, ToolCallRequest
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from core.run_context import RunContext

URL_KEYS = ("url", "uri")
SCHEMES = frozenset({"http", "https"})

Resolver = Callable[[str], Awaitable[list[str]]]
Recorder = Callable[..., Awaitable[None]]  # EgressPolicy.record_block 과 같은 모양


async def resolve(host: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


@dataclass(frozen=True)
class UrlPolicy:
    allowed_domains: tuple[str, ...]
    blocked_text: str
    resolve_seconds: float

    @classmethod
    def from_config(cls, raw: Mapping[str, Any]) -> UrlPolicy:
        return cls(allowed_domains=tuple(d.lower().strip(".") for d in raw.get("allowed_domains") or ()),
                   blocked_text=raw["blocked_text"], resolve_seconds=float(raw["resolve_seconds"]))

    def _domain_allowed(self, host: str) -> bool:
        return not self.allowed_domains or any(host == d or host.endswith("." + d) for d in self.allowed_domains)

    async def reason(self, url: str, resolver: Resolver = resolve) -> str | None:
        """막을 이유. 괜찮으면 None."""
        parts = urlsplit(url.strip())
        host = (parts.hostname or "").lower().rstrip(".")
        if parts.scheme.lower() not in SCHEMES or not host:
            return "http·https 주소만 열 수 있습니다"
        if not self._domain_allowed(host):
            return "허용된 도메인이 아닙니다"
        try:
            addresses = [ipaddress.ip_address(host)]
        except ValueError:
            try:
                found = await asyncio.wait_for(resolver(host), self.resolve_seconds)
                addresses = [ipaddress.ip_address(a.split("%", 1)[0]) for a in found]
            except (OSError, TimeoutError, ValueError):
                return "주소를 확인할 수 없습니다"
        addresses = [a.ipv4_mapped if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped else a for a in addresses]
        if not addresses or any(not a.is_global for a in addresses):
            return "사내망·내부 주소는 열 수 없습니다"
        return None


def urls_in(args: Mapping[str, Any]) -> list[str]:
    """인자 이름에 url·uri 가 들어간 값. 안쪽 표·목록까지 본다."""
    found: list[str] = []

    def walk(value: Any, keyed: bool) -> None:
        if isinstance(value, str):
            if keyed:
                found.append(value)
        elif isinstance(value, Mapping):
            for key, inner in value.items():
                walk(inner, keyed or any(k in str(key).lower() for k in URL_KEYS))
        elif isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
            for inner in value:
                walk(inner, keyed)

    walk(args, False)
    return found


class UrlGuardMiddleware(AgentMiddleware):
    name = "url_guard"

    def __init__(self, policy: UrlPolicy, guarded_tools: Iterable[str], *, record: Recorder | None = None,
                 actor: Mapping[str, Any] | None = None, resolver: Resolver = resolve) -> None:
        super().__init__()
        self.policy = policy
        self.guarded_tools = frozenset(guarded_tools)
        self.record = record
        self.actor = {"actor": dict(actor)} if actor else {}
        self.resolver = resolver

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command]],
    ) -> ToolMessage | Command:
        call = request.tool_call
        if call["name"] not in self.guarded_tools:
            return await handler(request)
        for url in urls_in(call.get("args") or {}):
            reason = await self.policy.reason(url, self.resolver)
            if reason is None:
                continue
            text = self.policy.blocked_text.format(reason=reason)
            ctx = getattr(request.runtime, "context", None)
            if self.record is not None and isinstance(ctx, RunContext):
                await self.record(ctx.principal, ctx, call["name"], text, {"url_guard": {"reason": reason}, **self.actor},
                                  call.get("args"))
            return ToolMessage(content=text, tool_call_id=call["id"], name=call["name"], status="error")
        return await handler(request)
