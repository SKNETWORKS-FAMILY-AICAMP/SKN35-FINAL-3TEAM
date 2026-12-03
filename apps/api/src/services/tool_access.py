"""Administrator controls for tools provided by the runtime registry."""

from dataclasses import dataclass, field

from sqlalchemy import text

from contracts.permission import Decision, PermissionChecker, PermissionResult, ToolCall


@dataclass(frozen=True)
class ToolAccess:
    enabled: bool = True


@dataclass
class InMemoryToolAccess:
    values: dict[str, ToolAccess] = field(default_factory=dict)

    async def all(self) -> dict[str, ToolAccess]:
        return dict(self.values)

    async def get(self, name: str) -> ToolAccess:
        return self.values.get(name, ToolAccess())

    async def save(self, name: str, access: ToolAccess) -> None:
        self.values[name] = access


class DbToolAccess:
    def __init__(self, sessions):
        self._sessions = sessions

    async def all(self) -> dict[str, ToolAccess]:
        async with self._sessions() as session:
            rows = (await session.execute(text("SELECT name, enabled FROM tool_access"))).all()
        return {row.name: ToolAccess(row.enabled) for row in rows}

    async def get(self, name: str) -> ToolAccess:
        async with self._sessions() as session:
            row = (await session.execute(text("SELECT enabled FROM tool_access WHERE name = :name"),
                                         {"name": name})).one_or_none()
        return ToolAccess(row.enabled) if row else ToolAccess()

    async def save(self, name: str, access: ToolAccess) -> None:
        async with self._sessions() as session:
            await session.execute(text("""
                INSERT INTO tool_access (name, enabled) VALUES (:name, :enabled)
                ON CONFLICT (name) DO UPDATE SET enabled = EXCLUDED.enabled
            """), {"name": name, "enabled": access.enabled})
            await session.commit()


@dataclass
class ToolAccessChecker:
    store: InMemoryToolAccess | DbToolAccess
    checker: PermissionChecker

    async def check(self, call: ToolCall) -> PermissionResult:
        return await self.denial(call) or await self.checker.check(call)

    async def denial(self, call: ToolCall) -> PermissionResult | None:
        access = await self.store.get(call.tool_name)
        if not access.enabled:
            return PermissionResult(Decision.DENY, "도구가 비활성화되어 있습니다.",
                                    rule_id="tool-access")
        return None
