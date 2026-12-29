"""관리자가 화면에서 MCP 서버를 등록·수정·삭제하고, 서버가 도는 중에 툴 목록에 바로 반영한다.

- 서버 목록과 도구별 설정은 DB(mcp_server)에 있다. 처음 뜰 때 tools.yaml 의 기본 서버(gmail·drive·market)를
  한 번 옮겨 적고, 그 뒤로는 DB 가 기준이다.
- 주소·토큰은 화면에서 넣지 않는다. 운영자가 환경변수로 정해 둔 것만 쓴다.
  기본 서버는 tools.yaml 의 url_env·token_env, 범용 서버는 ARGUS_MCP_PROFILES 의 프로필({이름: 접두어} → 접두어_URL·_TOKEN).
- 기본 서버는 켜기와 도구별 켜기만 바꾼다. 효과(read/write/send)는 코드가 정하므로 바꾸지 않는다 (발송 툴을 조회로 바꿔 승인을 건너뛰지 못하게).
- 범용 서버의 도구 id 는 '서버id__도구', 효과는 서버가 알려 준 값이나 이름으로 짐작하고 관리자가 고친다.
  직원에게 보일 이름(display_name)과 한 줄 설명(summary)도 관리자가 고친다. 모델은 서버가 준 설명을 그대로 읽는다.
- 연결해 볼 때마다 mcp_probe 에 상태·응답 시간을 남긴다.
- 서버마다 외부 여부(external)·보낼 수 있는 최고 문서 등급(max_doc_grade)을 두고, 툴 이름 → 서버(destinations)를
  반출 검사(core/middleware/egress.py)에 넘긴다. 기본 서버는 tools.yaml 값을 뜰 때마다 옮겨 적고 화면에서 바꾸지 않는다.
- 툴 목록은 서버 전체가 같이 쓰는 dict 하나를 그 자리에서 고친다. 새로 조립하는 에이전트부터 바뀐 목록을 쓴다
  (이미 도는 실행은 처음 조립한 툴로 끝까지 간다).
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import os
import re
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timezone
from time import perf_counter
from pathlib import Path
from typing import Any, Literal

from langchain_core.tools import BaseTool
from sqlalchemy import select

from app.services.runs import SessionFactory, _default_sessions
from core.config import load_yaml
from core.middleware.egress import Destination
from core.tools.extra_mcp import ExtraMCPTool
from core.tools.mcp_client import McpServer
from core.tools.registry import tool_registry
from db.models import AuditLog, McpProbe, McpServerRow, User

log = logging.getLogger(__name__)

ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
EXTRA_DOMAIN = "외부 MCP"
HIDDEN_TOOLS = {"account_connection_status"}  # 서버가 내놓아도 에이전트에 주지 않는 도구
Effect = Literal["read", "write", "send"]
SHOWN = ("display_name", "summary")  # 관리자가 고치는, 직원에게 보일 이름·한 줄 설명
Lister = Callable[[McpServer], Awaitable[list]]  # 서버 → MCP 도구 목록 (시험에서 바꾼다)


UNCONFIGURED = "서버 관리자의 설정이 필요해요. 무엇이 빠졌는지는 서버 로그에 있어요."  # 설정 파일·환경변수 이름은 화면에 보이지 않는다


class McpError(ValueError):
    """화면에 그대로 보여 줄 문장. status: 돌려줄 HTTP 상태."""

    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


async def _list(server: McpServer) -> list:
    return await server.list_tools()


def is_extra(tool: BaseTool) -> bool:
    """관리자가 등록한 외부 MCP 의 도구인지. 워크플로 도구 칸에서는 고르지 않고 에이전트에 넣어 쓴다."""
    return (tool.metadata or {}).get("domain") == EXTRA_DOMAIN


def _now() -> datetime:
    return datetime.now(timezone.utc)


def profiles() -> dict[str, str]:
    """ARGUS_MCP_PROFILES: 관리자가 고를 수 있는 범용 MCP 프로필 이름 → 환경변수 접두어."""
    raw = json.loads(os.environ.get("ARGUS_MCP_PROFILES") or "{}")
    if not isinstance(raw, dict) or not all(isinstance(v, str) and v for v in raw.values()):
        raise McpError("ARGUS_MCP_PROFILES 는 {프로필 이름: 환경변수 접두어} 모양이어야 해요.", 500)
    return raw


class McpHub:
    def __init__(self, tools: dict[str, BaseTool], *, wrap: Callable[[Any], Any] = lambda tool: tool,
                 sessions: SessionFactory | None = None, tools_config: Path | None = None, lister: Lister = _list,
                 timeout: float = 30) -> None:
        self.live = tools  # 서버 전체가 같이 쓰는 툴 목록 (그 자리에서 고친다)
        self.wrap = wrap  # 조회 툴은 근거 묶음을 남기도록 감싼다 (build_tools 와 같은 감싸기)
        config = load_yaml("tools.yaml", tools_config)
        self.builtin = {sid: cfg for sid, cfg in config["mcp_servers"].items() if sid != "extra"}
        # 기본 서버의 툴: 서버가 뜰 때 만들어진 것 (tools.yaml 에서 꺼져 있으면 없다)
        self.builtin_tools = {sid: {name: tools[name] for name, entry in config["tools"].items()
                                    if entry.get("mcp_server") == sid and name in tools} for sid in self.builtin}
        self.sessions, self.lister, self.timeout = sessions or _default_sessions, lister, timeout
        self.generic: dict[str, list[str]] = {}  # 범용 서버 id → 지금 등록한 툴 이름
        self.destinations: dict[str, Destination] = {}  # 툴 이름 → 서버 (반출 검사가 그 자리에서 읽는다)
        self.lock = asyncio.Lock()

    # ── 시작 ──

    async def start(self) -> None:
        """DB 에 없는 기본 서버를 옮겨 적고, 모든 서버를 연결해 툴을 맞춘다."""
        for name in [n for n, t in self.live.items() if is_extra(t)]:
            self.live.pop(name)  # 환경변수로 만든 범용 툴은 DB 기준으로 다시 만든다
        async with self.lock, self.sessions() as session:
            known = set((await session.scalars(select(McpServerRow.id))).all())
            for sid, cfg in self.builtin.items():
                if sid not in known:
                    session.add(McpServerRow(id=sid, label=cfg.get("label") or sid, builtin=True,
                                             enabled=bool(cfg.get("enabled"))))
            await session.flush()
            for row in (await session.scalars(select(McpServerRow).where(McpServerRow.builtin))).all():
                cfg = self.builtin.get(row.id, {})  # 반출 설정은 tools.yaml 이 기준 (없으면 외부·문서 못 보냄)
                row.external, row.max_doc_grade = bool(cfg.get("external", True)), cfg.get("max_doc_grade")
            for row in (await session.scalars(select(McpServerRow).order_by(McpServerRow.id))).all():
                await self._apply(row, session)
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

    async def history(self, sid: str, limit: int) -> list[McpProbe]:
        async with self.sessions() as session:
            if await session.get(McpServerRow, sid) is None:
                raise McpError("MCP 서버가 없어요.", 404)
            return list((await session.scalars(select(McpProbe).where(McpProbe.server_name == sid)
                                               .order_by(McpProbe.id.desc()).limit(limit))).all())

    def out(self, row: McpServerRow) -> dict:
        settings = row.tool_settings or {}
        return {
            "id": row.id, "label": row.label, "builtin": row.builtin, "profile": row.profile,
            "enabled": row.enabled, "external": row.external, "max_doc_grade": row.max_doc_grade, "status": row.status, "error": row.error,
            "latency_ms": row.latency_ms, "checked_at": row.checked_at,
            "tools": [{**tool, **{k: v for k, v in (settings.get(tool["id"]) or {}).items() if k in ("effect", "enabled", *SHOWN)}}
                      for tool in row.tools or []],
        }

    async def create(self, body: Mapping[str, Any], admin: User) -> dict:
        sid = body["id"]
        if not ID_PATTERN.match(sid):
            raise McpError("id 는 영문 소문자로 시작하고 영문 소문자·숫자·_ 만 써요 (40자까지).")
        _profile(body.get("profile"))
        async with self.lock, self.sessions() as session:
            if sid in self.builtin or await session.get(McpServerRow, sid) is not None:
                raise McpError("같은 id 의 서버가 있어요.", 409)
            row = McpServerRow(id=sid, label=body["label"], profile=body["profile"],
                               enabled=body.get("enabled", True), tool_settings=_settings({}, body.get("tools")),
                               external=body.get("external", True), max_doc_grade=body.get("max_doc_grade"),
                               updated_by=admin.id)
            session.add(row)
            _audit(session, admin, "mcp_server_created", row, {"profile": row.profile, "external": row.external,
                                                               "max_doc_grade": row.max_doc_grade})
            await self._apply(row, session)
            await session.commit()
            return self.out(row)

    async def update(self, sid: str, body: Mapping[str, Any], admin: User) -> dict:
        async with self.lock, self.sessions() as session:
            row = await session.get(McpServerRow, sid)
            if row is None:
                raise McpError("MCP 서버가 없어요.", 404)
            if body.get("id", sid) != sid:
                raise McpError("서버 id 는 바꿀 수 없어요.")
            before = _snapshot(row)
            if row.builtin:
                shown = self.out(row)
                if body.get("profile"):
                    raise McpError("기본 서버는 프로필을 고르지 않아요 (주소·토큰은 서버 환경변수).")
                if any(key in body and body[key] != getattr(row, key) for key in ("external", "max_doc_grade")):
                    raise McpError("기본 서버의 외부 여부·문서 등급 상한은 바꿀 수 없어요 (배포 설정 tools.yaml).")
                for change in body.get("tools") or []:
                    current = next((t for t in shown["tools"] if t["id"] == change["id"]), None)
                    if current is not None and change.get("effect", current["effect"]) != current["effect"]:
                        raise McpError(f"{current['display_name']}: 기본 서버 도구의 효과는 바꿀 수 없어요.")
                    if any(key in change for key in SHOWN):
                        raise McpError("기본 서버 도구의 이름·설명은 바꿀 수 없어요 (배포 설정 tools.yaml).")
            else:
                if body.get("profile"):
                    _profile(body["profile"])
                    row.profile = body["profile"]
                row.external = body.get("external", row.external)
                if "max_doc_grade" in body:
                    row.max_doc_grade = body["max_doc_grade"]
            row.label, row.enabled = body.get("label") or row.label, body.get("enabled", row.enabled)
            row.tool_settings = _settings(row.tool_settings or {}, body.get("tools"))
            row.updated_by, row.updated_at = admin.id, _now()
            after = _snapshot(row)
            _audit(session, admin, "mcp_server_changed", row, {"changes": {
                key: [before.get(key), after.get(key)] for key in {**before, **after} if before.get(key) != after.get(key)}})
            await self._apply(row, session)
            await session.commit()
            return self.out(row)

    async def delete(self, sid: str, admin: User) -> None:
        async with self.lock, self.sessions() as session:
            row = await session.get(McpServerRow, sid)
            if row is None:
                raise McpError("MCP 서버가 없어요.", 404)
            if row.builtin:
                raise McpError("기본 서버는 지울 수 없어요. 끄기만 할 수 있어요.", 409)
            self._unregister(sid)
            _audit(session, admin, "mcp_server_deleted", row, {"profile": row.profile})
            await session.delete(row)
            await session.commit()

    async def refresh(self, sid: str) -> dict:
        async with self.lock, self.sessions() as session:
            row = await session.get(McpServerRow, sid)
            if row is None:
                raise McpError("MCP 서버가 없어요.", 404)
            await self._apply(row, session)
            await session.commit()
            return self.out(row)

    # ── 툴 목록 맞추기 ──

    async def _apply(self, row: McpServerRow, session) -> None:
        row.checked_at, row.latency_ms = _now(), None
        try:
            if row.builtin:
                await self._apply_builtin(row)
            else:
                await self._apply_generic(row)
        except McpError as error:  # 설정이 잘못돼도 다른 서버·앱 시작은 막지 않는다
            row.status, row.error = "unconfigured", str(error)
        session.add(McpProbe(server_name=row.id, status=row.status, latency_ms=row.latency_ms,
                                    checked_at=row.checked_at))

    async def _apply_builtin(self, row: McpServerRow) -> None:
        tools = self.builtin_tools.get(row.id, {})
        settings = row.tool_settings or {}
        row.tools = [_tool_out(name, name, tool) for name, tool in tools.items()]
        for name in tools:
            self.live.pop(name, None)
            self.destinations[name] = _destination(row)
        if not row.enabled:
            row.status, row.error = "disabled", None
            return
        for name, tool in tools.items():
            if (settings.get(name) or {}).get("enabled", True):
                self.live[name] = tool
        cfg = self.builtin.get(row.id, {})
        if not tools:
            log.warning("MCP 서버 '%s' 도구 없음: tools.yaml 의 %s 가 꺼져 있거나 환경변수 %s 가 비어 있습니다", row.id, row.id, cfg.get("url_env"))
            row.status, row.error = "unconfigured", UNCONFIGURED
            return
        url = os.environ.get(cfg.get("url_env") or "", "")
        token = os.environ.get(cfg["token_env"]) if cfg.get("token_env") else None
        await self._check(row, McpServer(url, setting=cfg["url_env"], token=token) if url else None)

    async def _apply_generic(self, row: McpServerRow) -> None:
        self._unregister(row.id)
        if not row.enabled:
            row.status, row.error = "disabled", None
            return
        server = McpServer.from_env(_profile(row.profile))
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
                                getattr(getattr(item, "annotations", None), "read_only_hint", None),
                                getattr(getattr(item, "annotations", None), "destructive_hint", None))
            own = settings.get(tool.spec.name) or {}
            if own.get("effect") in ("read", "write", "send"):
                tool.spec = dataclasses.replace(tool.spec, effect=own["effect"])
            made.append(tool)
        row.tools = [{**_tool_out(t.spec.name, t.mcp_name, None, t.spec), "summary": t.summary} for t in made]
        clash = [t.spec.name for t in made if t.spec.name in self.live]
        if clash:
            row.status, row.error = "error", f"다른 도구와 이름이 겹쳐요: {', '.join(clash)}"
            return
        enabled = [t for t in made if (settings.get(t.spec.name) or {}).get("enabled", True)]
        for t in enabled:
            if name := (settings.get(t.spec.name) or {}).get("display_name"):
                t.spec = dataclasses.replace(t.spec, display_name=name)
        registered = tool_registry(self.wrap(t) for t in enabled)
        for t in enabled:
            if summary := (settings.get(t.spec.name) or {}).get("summary") or t.summary:
                tool = registered[t.spec.name]
                tool.metadata = {**(tool.metadata or {}), "summary": summary}
        self.live.update(registered)
        self.generic[row.id] = [t.spec.name for t in enabled]
        self.destinations.update({t.spec.name: _destination(row) for t in enabled})

    async def _check(self, row: McpServerRow, server: McpServer | None) -> list | None:
        """연결해서 도구 목록을 받아 본다. 안 되면 status=error 로 남기고 None."""
        if server is None:
            log.warning("MCP 서버 '%s' 주소 환경변수가 비어 있습니다", row.id)
            row.status, row.error = "unconfigured", UNCONFIGURED
            return None
        started = perf_counter()
        try:
            listed = await asyncio.wait_for(self.lister(server), self.timeout)
        except Exception as error:  # 연결 오류 종류가 많아 한데 묶는다
            log.warning("MCP 서버 '%s' 연결 실패: %s", row.id, type(error).__name__)
            row.status, row.error = "unreachable", f"연결할 수 없어요 ({type(error).__name__})"
            return None
        row.status, row.error, row.latency_ms = "connected", None, round((perf_counter() - started) * 1000)
        return [item for item in listed if item.name not in HIDDEN_TOOLS]

    def _unregister(self, sid: str) -> None:
        for name in self.generic.pop(sid, []):
            self.live.pop(name, None)
            self.destinations.pop(name, None)


def _snapshot(row: McpServerRow) -> dict:
    """감사 로그에 남길 설정. 도구는 도구 id 별로 비교한다 (주소·토큰은 원래 저장하지 않는다)."""
    return {key: getattr(row, key) for key in ("label", "profile", "enabled", "external", "max_doc_grade")} | {
        f"tool:{name}": value for name, value in (row.tool_settings or {}).items()}


def _audit(session, admin: User, event_type: str, row: McpServerRow, context: dict) -> None:
    session.add(AuditLog(event_type=event_type, user_id=admin.id, target_type="mcp_server",
                         context={"name": row.label, "server_id": row.id, **context}))


def _destination(row: McpServerRow) -> Destination:
    return Destination(row.id, row.external, row.max_doc_grade)


def _profile(name: str | None) -> str:
    """프로필 이름 → 환경변수 접두어. 운영자가 허용하지 않은 프로필이면 McpError."""
    prefix = profiles().get(name or "")
    if not prefix:
        raise McpError("배포 설정(ARGUS_MCP_PROFILES)에서 허용한 MCP 프로필을 골라 주세요.")
    return prefix


def _settings(current: Mapping[str, Any], changes: list | None) -> dict:
    """화면의 도구별 효과·켜기·보일 이름·설명 → tool_settings. 이름·설명을 비우면 서버가 준 것으로 돌아간다."""
    out = {key: dict(value) if isinstance(value, Mapping) else value for key, value in current.items()}
    for change in changes or []:
        entry = out.setdefault(change["id"], {})
        if change.get("effect") in ("read", "write", "send"):
            entry["effect"] = change["effect"]
        if "enabled" in change:
            entry["enabled"] = bool(change["enabled"])
        for key in SHOWN:
            if text := (change.get(key) or "").strip():
                entry[key] = text
            elif key in change:
                entry.pop(key, None)
    return out


def _tool_out(tool_id: str, name: str, tool: BaseTool | None, spec=None) -> dict:
    meta = (tool.metadata or {}) if tool is not None else {}
    return {
        "id": tool_id, "name": name,
        "description": (spec.description if spec else tool.description) or None,
        "display_name": spec.label if spec else meta.get("display_name", tool_id),
        "summary": meta.get("summary"),
        "effect": spec.effect if spec else meta.get("effect", "write"),
        "enabled": True,
    }
