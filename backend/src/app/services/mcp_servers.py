"""관리자가 화면에서 MCP 서버를 등록·수정·삭제하고, 서버가 도는 중에 툴 목록에 바로 반영한다.

- 서버 목록과 도구별 설정은 DB(mcp_server)에 있다. 처음 뜰 때 tools.yaml 의 기본 서버(gmail·drive·market)와
  EXTRA_MCP_URLS 의 서버를 한 번 옮겨 적고, 그 뒤로는 DB 가 기준이다.
- 기본 서버는 코드가 있는 툴이라 주소·토큰은 환경변수로 정하고(화면에서 못 바꿈), 켜기와 도구별 켜기만 바꾼다.
  효과(read/write/send)도 코드가 정하므로 바꾸지 않는다 (발송 툴을 조회로 바꿔 승인을 건너뛰지 못하게).
- 범용 서버는 주소만으로 붙는다. 도구 이름은 '서버id__도구', 효과는 서버가 알려 준 값이나 이름으로 짐작하고 관리자가 고친다.
- 툴 목록은 서버 전체가 같이 쓰는 dict 하나를 그 자리에서 고친다. 새로 조립하는 에이전트부터 바뀐 목록을 쓴다
  (이미 도는 실행은 처음 조립한 툴로 끝까지 간다).
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import os
import re
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import yaml
from langchain_core.tools import BaseTool
from sqlalchemy import select

from app.services.runs import SessionFactory, _default_sessions
from core.tools.extra_mcp import ExtraMCPTool, _parse_env
from core.tools.mcp_client import McpServer
from core.tools.registry import tool_registry
from db.models import McpServerRow, User

log = logging.getLogger(__name__)

TOOLS_CONFIG = Path(__file__).resolve().parents[3] / "config" / "tools.yaml"
ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
EXTRA_DOMAIN = "외부 MCP"
Effect = Literal["read", "write", "send"]
Lister = Callable[[McpServer], Awaitable[list]]  # 서버 → MCP 도구 목록 (시험에서 바꾼다)


class McpError(ValueError):
    """화면에 그대로 보여 줄 문장. status: 돌려줄 HTTP 상태."""

    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


async def _list(server: McpServer) -> list:
    return await server.list_tools()


def _now() -> datetime:
    return datetime.now(timezone.utc)


class McpHub:
    def __init__(self, tools: dict[str, BaseTool], *, wrap: Callable[[Any], Any] = lambda tool: tool,
                 sessions: SessionFactory | None = None, tools_config: Path | None = None, lister: Lister = _list,
                 timeout: float = 30) -> None:
        self.live = tools  # 서버 전체가 같이 쓰는 툴 목록 (그 자리에서 고친다)
        self.wrap = wrap  # 조회 툴은 근거 묶음을 남기도록 감싼다 (build_tools 와 같은 감싸기)
        config = yaml.safe_load(Path(tools_config or os.environ.get("TOOLS_CONFIG") or TOOLS_CONFIG)
                                .read_text(encoding="utf-8"))
        self.builtin = {sid: cfg for sid, cfg in config["mcp_servers"].items() if sid != "extra"}
        # 기본 서버의 툴: 서버가 뜰 때 만들어진 것 (tools.yaml 에서 꺼져 있으면 없다)
        self.builtin_tools = {sid: {name: tools[name] for name, entry in config["tools"].items()
                                    if entry.get("mcp_server") == sid and name in tools} for sid in self.builtin}
        self.sessions, self.lister, self.timeout = sessions or _default_sessions, lister, timeout
        self.generic: dict[str, list[str]] = {}  # 범용 서버 id → 지금 등록한 툴 이름
        self.lock = asyncio.Lock()

    # ── 시작 ──

    async def start(self) -> None:
        """DB 에 없는 기본 서버·EXTRA_MCP_URLS 서버를 옮겨 적고, 모든 서버를 연결해 툴을 맞춘다."""
        for name in [n for n, t in self.live.items() if (t.metadata or {}).get("domain") == EXTRA_DOMAIN]:
            self.live.pop(name)  # 환경변수로 만든 범용 툴은 DB 기준으로 다시 만든다
        async with self.lock, self.sessions() as session:
            known = set((await session.scalars(select(McpServerRow.id))).all())
            for sid, cfg in self.builtin.items():
                if sid not in known:
                    session.add(McpServerRow(id=sid, label=cfg.get("label") or sid, builtin=True,
                                             token_env=cfg.get("token_env"), enabled=bool(cfg.get("enabled"))))
            for sid, only, url in _parse_env(os.environ.get("EXTRA_MCP_URLS", "")):
                if sid not in known and sid not in self.builtin:
                    session.add(McpServerRow(id=sid, label=sid, url=url, enabled=True,
                                             tool_settings={} if only is None else {"__only__": sorted(only)}))
            await session.flush()
            for row in (await session.scalars(select(McpServerRow).order_by(McpServerRow.id))).all():
                await self._apply(row)
            await session.commit()

    # ── 화면 ──

    async def list(self) -> list[dict]:
        async with self.sessions() as session:
            return [self.out(row) for row in (await session.scalars(select(McpServerRow).order_by(
                McpServerRow.builtin.desc(), McpServerRow.id))).all()]

    async def options(self) -> list[dict]:
        """빌더 카탈로그용 요약."""
        return [{"id": s["id"], "label": s["label"], "status": s["status"],
                 "tool_count": sum(1 for t in s["tools"] if t["enabled"])} for s in await self.list()]

    def owners(self) -> dict[str, str]:
        """지금 켜진 툴 이름 → 그 툴을 주는 MCP 서버 id."""
        owned = {name: sid for sid, names in self.generic.items() for name in names}
        owned.update({name: sid for sid, tools in self.builtin_tools.items() for name in tools if name in self.live})
        return owned

    def out(self, row: McpServerRow) -> dict:
        cfg = self.builtin.get(row.id, {}) if row.builtin else {}
        settings = row.tool_settings or {}
        return {
            "id": row.id, "label": row.label, "builtin": row.builtin,
            "url": row.url or os.environ.get(cfg.get("url_env") or "", ""),
            "token_env": row.token_env, "enabled": row.enabled, "status": row.status, "error": row.error,
            "checked_at": row.checked_at,
            "tools": [{**tool, **{k: v for k, v in (settings.get(tool["id"]) or {}).items() if k in ("effect", "enabled")}}
                      for tool in row.tools or []],
        }

    async def create(self, body: Mapping[str, Any], admin: User) -> dict:
        sid = body["id"]
        if not ID_PATTERN.match(sid):
            raise McpError("id 는 영문 소문자로 시작하고 영문 소문자·숫자·_ 만 써요 (40자까지).")
        _server(body["url"], body.get("token_env"), sid)  # 주소 모양 검사
        async with self.lock, self.sessions() as session:
            if sid in self.builtin or await session.get(McpServerRow, sid) is not None:
                raise McpError("같은 id 의 서버가 있어요.", 409)
            row = McpServerRow(id=sid, label=body["label"], url=body["url"], token_env=body.get("token_env") or None,
                               enabled=body.get("enabled", True), tool_settings=_settings({}, body.get("tools")),
                               updated_by=admin.id)
            session.add(row)
            await self._apply(row)
            await session.commit()
            return self.out(row)

    async def update(self, sid: str, body: Mapping[str, Any], admin: User) -> dict:
        async with self.lock, self.sessions() as session:
            row = await session.get(McpServerRow, sid)
            if row is None:
                raise McpError("MCP 서버가 없어요.", 404)
            if body.get("id", sid) != sid:
                raise McpError("서버 id 는 바꿀 수 없어요.")
            if row.builtin:
                shown = self.out(row)
                if body.get("url", shown["url"]) != shown["url"] or (body.get("token_env") or None) != row.token_env:
                    raise McpError("기본 서버의 주소·토큰은 서버 환경변수로 정해요.")
                for change in body.get("tools") or []:
                    current = next((t for t in shown["tools"] if t["id"] == change["id"]), None)
                    if current is not None and change.get("effect", current["effect"]) != current["effect"]:
                        raise McpError(f"{current['display_name']}: 기본 서버 도구의 효과는 바꿀 수 없어요.")
            else:
                _server(body["url"], body.get("token_env"), sid)
                row.url, row.token_env = body["url"], body.get("token_env") or None
            row.label, row.enabled = body.get("label") or row.label, body.get("enabled", row.enabled)
            row.tool_settings = _settings(row.tool_settings or {}, body.get("tools"))
            row.updated_by, row.updated_at = admin.id, _now()
            await self._apply(row)
            await session.commit()
            return self.out(row)

    async def delete(self, sid: str) -> None:
        async with self.lock, self.sessions() as session:
            row = await session.get(McpServerRow, sid)
            if row is None:
                raise McpError("MCP 서버가 없어요.", 404)
            if row.builtin:
                raise McpError("기본 서버는 지울 수 없어요. 끄기만 할 수 있어요.", 409)
            self._unregister(sid)
            await session.delete(row)
            await session.commit()

    async def refresh(self, sid: str) -> dict:
        async with self.lock, self.sessions() as session:
            row = await session.get(McpServerRow, sid)
            if row is None:
                raise McpError("MCP 서버가 없어요.", 404)
            await self._apply(row)
            await session.commit()
            return self.out(row)

    # ── 툴 목록 맞추기 ──

    async def _apply(self, row: McpServerRow) -> None:
        row.checked_at = _now()
        try:
            if row.builtin:
                await self._apply_builtin(row)
            else:
                await self._apply_generic(row)
        except McpError as error:  # 저장된 주소가 잘못돼도 다른 서버·앱 시작은 막지 않는다
            row.status, row.error = "error", str(error)

    async def _apply_builtin(self, row: McpServerRow) -> None:
        tools = self.builtin_tools.get(row.id, {})
        settings = row.tool_settings or {}
        row.tools = [_tool_out(name, name, tool) for name, tool in tools.items()]
        for name in tools:
            self.live.pop(name, None)
        if not row.enabled:
            row.status, row.error = "disabled", None
            return
        for name, tool in tools.items():
            if (settings.get(name) or {}).get("enabled", True):
                self.live[name] = tool
        cfg = self.builtin.get(row.id, {})
        if not tools:
            row.status, row.error = "error", f"서버 설정(tools.yaml 의 {row.id}·{cfg.get('url_env')})이 꺼져 있거나 비어 도구가 없어요. 설정 후 서버를 다시 켜 주세요."
            return
        url = os.environ.get(cfg.get("url_env") or "", "")
        await self._check(row, _server(url, row.token_env, row.id) if url else None)

    async def _apply_generic(self, row: McpServerRow) -> None:
        self._unregister(row.id)
        if not row.enabled:
            row.status, row.error = "disabled", None
            return
        server = _server(row.url, row.token_env, row.id)
        listed = await self._check(row, server)
        if listed is None:
            return
        settings = row.tool_settings or {}
        only = set(settings.get("__only__") or []) or None
        made = []
        for item in listed:
            if only is not None and item.name not in only:
                continue
            tool = ExtraMCPTool(row.id, server, item.name, item.description or "", item.input_schema,
                                getattr(item, "title", None),
                                getattr(getattr(item, "annotations", None), "read_only_hint", None))
            own = settings.get(tool.spec.name) or {}
            if own.get("effect") in ("read", "write", "send"):
                tool.spec = dataclasses.replace(tool.spec, effect=own["effect"])
            made.append(tool)
        row.tools = [_tool_out(t.spec.name, t.mcp_name, None, t.spec) for t in made]
        clash = [t.spec.name for t in made if t.spec.name in self.live]
        if clash:
            row.status, row.error = "error", f"다른 도구와 이름이 겹쳐요: {', '.join(clash)}"
            return
        enabled = [t for t in made if (settings.get(t.spec.name) or {}).get("enabled", True)]
        self.live.update(tool_registry(self.wrap(t) for t in enabled))
        self.generic[row.id] = [t.spec.name for t in enabled]

    async def _check(self, row: McpServerRow, server: McpServer | None) -> list | None:
        """연결해서 도구 목록을 받아 본다. 안 되면 status=error 로 남기고 None."""
        if server is None:
            row.status, row.error = "error", "서버 주소 환경변수가 비어 있어요."
            return None
        try:
            listed = await asyncio.wait_for(self.lister(server), self.timeout)
        except Exception as error:  # 연결 오류 종류가 많아 한데 묶는다
            log.warning("MCP 서버 '%s' 연결 실패: %s", row.id, type(error).__name__)
            row.status, row.error = "error", f"연결할 수 없어요 ({type(error).__name__})"
            return None
        row.status, row.error = "connected", None
        return listed

    def _unregister(self, sid: str) -> None:
        for name in self.generic.pop(sid, []):
            self.live.pop(name, None)


def _server(url: str | None, token_env: str | None, sid: str) -> McpServer:
    try:
        return McpServer(url or "", setting=f"MCP 서버 {sid}", token=os.environ.get(token_env) if token_env else None)
    except ValueError as error:
        raise McpError(str(error)) from error


def _settings(current: Mapping[str, Any], changes: list | None) -> dict:
    """화면의 도구별 효과·켜기 → tool_settings."""
    out = {key: dict(value) if isinstance(value, Mapping) else value for key, value in current.items()}
    for change in changes or []:
        entry = out.setdefault(change["id"], {})
        if change.get("effect") in ("read", "write", "send"):
            entry["effect"] = change["effect"]
        if "enabled" in change:
            entry["enabled"] = bool(change["enabled"])
    return out


def _tool_out(tool_id: str, name: str, tool: BaseTool | None, spec=None) -> dict:
    meta = (tool.metadata or {}) if tool is not None else {}
    return {
        "id": tool_id, "name": name,
        "description": (spec.description if spec else tool.description) or None,
        "display_name": spec.label if spec else meta.get("display_name", tool_id),
        "effect": spec.effect if spec else meta.get("effect", "write"),
        "enabled": True,
    }
