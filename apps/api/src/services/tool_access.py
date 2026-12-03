"""Administrator controls for tools provided by the runtime registry."""

from dataclasses import dataclass, field

from sqlalchemy import text

from contracts.permission import Decision, PermissionChecker, PermissionResult, Principal, ToolCall


@dataclass(frozen=True)
class ToolAccess:
    min_grade: int = 1
    enabled: bool = True

    def allows(self, principal: Principal) -> bool:
        return self.enabled and ("admin" in principal.roles
                                 or (principal.attributes.get("security_grade") or 1) >= self.min_grade)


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
            rows = (await session.execute(text("SELECT name, min_grade, enabled FROM tool_access"))).all()
        return {row.name: ToolAccess(row.min_grade, row.enabled) for row in rows}

    async def get(self, name: str) -> ToolAccess:
        async with self._sessions() as session:
            row = (await session.execute(text("SELECT min_grade, enabled FROM tool_access WHERE name = :name"),
                                         {"name": name})).one_or_none()
        return ToolAccess(row.min_grade, row.enabled) if row else ToolAccess()

    async def save(self, name: str, access: ToolAccess) -> None:
        async with self._sessions() as session:
            await session.execute(text("""
                INSERT INTO tool_access (name, min_grade, enabled) VALUES (:name, :grade, :enabled)
                ON CONFLICT (name) DO UPDATE SET min_grade = EXCLUDED.min_grade, enabled = EXCLUDED.enabled
            """), {"name": name, "grade": access.min_grade, "enabled": access.enabled})
            await session.commit()


@dataclass
class ToolAccessChecker:
    store: InMemoryToolAccess | DbToolAccess
    checker: PermissionChecker

    async def check(self, call: ToolCall) -> PermissionResult:
        return await self.denial(call) or await self.checker.check(call)

    async def denial(self, call: ToolCall) -> PermissionResult | None:
        access = await self.store.get(call.tool_name)
        if not access.allows(call.principal):
            return PermissionResult(Decision.DENY, "도구가 비활성화됐거나 최소 권한 등급을 충족하지 않습니다.",
                                    rule_id="tool-access")
        return None
