"""커스텀 에이전트 저장소와 조회·관리 권한.

권한 규칙 (2026-11-19 합의):
- 일반 사용자: 자기 에이전트 + 공유받은 에이전트(같은 부서의 dept 범위, company 범위)를 본다.
  관리는 자기 개인 에이전트만 한다.
- 부서장: 위에 더해 부서원이 만든 에이전트를 본다. 부서원 개인 에이전트는 비활성화·재활성화만 할 수 있다.
- admin: 모든 에이전트를 보고 관리한다.

공유하면 관리 권한(수정·삭제·공유 해제·비활성화·더 넓은 공유 요청)이 넘어간다 (2026-12-09 기획 QA):
- 부서 공유: 만든 사람 부서의 부서장. 전사 공유: admin. 만든 사람은 쓰기·복사만 한다.
- 고쳐 쓰고 싶으면 '내 에이전트로 복사'한다. 복사본은 복사한 사람의 개인 에이전트라 바로 고칠 수 있다.
역할·부서는 서버가 채운 Principal 에서만 읽는다.

공유 범위(scope)는 바로 위 관리자의 승인으로만 넓어진다 (ShareRequest = agent_share_request).
- 만들 때는 항상 personal 이고, 수정 API 로는 바꿀 수 없다.
- 팀원 → 부서장, 부서장 → admin 이 승인한다. admin 이 만든 에이전트는 바로 바뀐다.
- admin 은 모든 요청을 승인·반려할 수 있다.
- 공유를 거두는 것(personal 로 되돌리기)은 승인 없이 관리하는 사람(위)이 바로 한다. 거두면 만든 사람에게 돌아간다.
- 공유 중인 에이전트는 관리하는 사람(승인한 쪽)만 고친다. 승인 대기 중인 에이전트는 아무도 고칠 수 없다.

문서 중심 권한 (2026-12-03 결정):
- 에이전트에는 자기 등급이 없다. 만든 사람이 자기가 볼 수 있는 문서를 고정(doc_ids = agent_knowledge)하고,
  에이전트의 문서 검색은 고정 문서 ∩ 쓰는 사람이 볼 수 있는 문서 안에서만 한다 (tools/db_docs.py).
- 필요 등급은 고정 문서 등급 중 가장 높은 값으로 계산해 보여 주기만 한다 (routers/agents.py). 쓰는 사람이 못 보는
  고정 문서가 있어도 에이전트는 쓸 수 있고, 그 문서만 검색에서 빠진다 ("이 에이전트의 문서 일부는 볼 수 없습니다").

저장소: 메모리(InMemory*, 기본·테스트) 또는 DB(services/db_stores.py, STORE=db). 둘 다 같은 async 메서드.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Literal

from contracts.permission import Principal

Scope = Literal["personal", "dept", "company"]
SharedScope = Literal["dept", "company"]
Status = Literal["active", "disabled"]
RequestStatus = Literal["pending", "approved", "rejected"]
SCOPE_ORDER = {"personal": 0, "dept": 1, "company": 2}

ADMIN = "admin"
DEPT_HEAD = "dept_head"


@dataclass(frozen=True)
class Agent:
    agent_id: str
    owner_user_id: str
    owner_dept_id: object  # 만든 사람의 부서 (DB 에서는 users 조인)
    name: str
    system_prompt: str
    tools: tuple[str, ...] = ()
    description: str = ""
    scope: Scope = "personal"
    status: Status = "active"
    disabled_by: str | None = None  # 누가 비활성화했는지 (주인이 직접 끈 것만 주인이 다시 켤 수 있다)
    workflow_id: str | None = None  # 개발자 모드 워크플로로 동작하는 에이전트면 그 워크플로 id (채팅이 워크플로를 실행)
    doc_ids: tuple[str, ...] = ()  # 고정 문서 (agent_knowledge). 비어 있으면 볼 수 있는 문서 전체를 검색
    owner_name: str | None = None
    owner_dept_name: str | None = None


# ── 권한 판단 ───────────────────────────────────────────────

def _dept(p: Principal) -> object:
    return p.attributes.get("dept_id")


def _is_admin(p: Principal) -> bool:
    return ADMIN in p.roles


def _is_owner(p: Principal, a: Agent) -> bool:
    return a.owner_user_id == p.user_id


def _heads_owner_dept(p: Principal, a: Agent) -> bool:
    """부서장이 관리하는 에이전트: 자기 부서원이 만든 것 전부 (개인 것 포함). 관리 화면에서만 다룬다."""
    return DEPT_HEAD in p.roles and _dept(p) is not None and _dept(p) == a.owner_dept_id


def _shared_with(p: Principal, a: Agent) -> bool:
    if a.status != "active":
        return False
    if a.scope == "company":
        return True
    return a.scope == "dept" and _dept(p) is not None and _dept(p) == a.owner_dept_id


def can_view(p: Principal, a: Agent) -> bool:
    """목록·채팅에서 보는가. 부서원 개인 에이전트는 부서장 목록에도 섞지 않는다 (부서 에이전트 관리에서 따로 본다)."""
    if _is_admin(p):
        return True
    return _is_owner(p, a) or _shared_with(p, a) or (_heads_owner_dept(p, a) and a.scope != "personal")


def can_manage_dept(p: Principal, a: Agent) -> bool:
    """부서 에이전트 관리 화면에 나오는가: 내 부서원이 혼자 쓰는 개인 에이전트 (내 것은 빼고).
    부서·전사 공유된 것은 부서장 목록에 이미 나오므로 여기서는 뺀다."""
    return _heads_owner_dept(p, a) and not _is_owner(p, a) and a.scope == "personal"


def can_use(p: Principal, a: Agent) -> bool:
    """채팅에 쓸 수 있는가. 비활성화된 에이전트는 아무도 못 쓴다."""
    return a.status == "active" and can_view(p, a)


def can_copy(p: Principal, a: Agent) -> bool:
    return can_use(p, a) and (_is_owner(p, a) or _shared_with(p, a))


def copy_name(source: Agent, name: str | None) -> str:
    suffix = " (복사본)"
    return name or source.name[:100 - len(suffix)].rstrip() + suffix


def manages(p: Principal, a: Agent) -> bool:
    """공유 범위에 따라 관리하는 사람: 개인=만든 사람, 부서 공유=만든 사람 부서의 부서장, 전사 공유=admin.
    admin 은 언제나 관리한다."""
    if _is_admin(p):
        return True
    if a.scope == "personal":
        return _is_owner(p, a)
    if a.scope == "dept":
        return _heads_owner_dept(p, a)
    return False


def can_edit(p: Principal, a: Agent) -> bool:
    """이름·설명·프롬프트·툴 수정, 삭제를 할 수 있는 사람인가 (승인 대기 중 편집 잠금은 routers/agents.py)."""
    return manages(p, a)


def can_disable(p: Principal, a: Agent) -> bool:
    # 부서장은 부서원 개인 에이전트도 끌 수 있다 (부서 에이전트 관리)
    return manages(p, a) or (_heads_owner_dept(p, a) and a.scope == "personal")


def can_enable(p: Principal, a: Agent) -> bool:
    if _is_admin(p) or (_heads_owner_dept(p, a) and a.scope != "company"):
        return True
    # 부서장·관리자가 끈 것을 주인이 다시 켜면 관리 의미가 없다
    return manages(p, a) and a.disabled_by in (None, p.user_id)


# ── 저장소 ─────────────────────────────────────────────────

@dataclass
class InMemoryAgentStore:
    _agents: dict[str, Agent] = field(default_factory=dict)

    async def create(
        self, owner: Principal, *, name: str, system_prompt: str,
        tools: tuple[str, ...] = (), description: str = "", workflow_id: str | None = None,
        doc_ids: tuple[str, ...] = (),
    ) -> Agent:
        a = Agent(
            agent_id=str(uuid.uuid4()),
            owner_user_id=owner.user_id,
            owner_dept_id=_dept(owner),
            name=name,
            system_prompt=system_prompt,
            tools=tools,
            description=description,
            workflow_id=workflow_id,
            doc_ids=tuple(doc_ids),
            owner_name=owner.attributes.get("name"),
            owner_dept_name=owner.attributes.get("department"),
        )
        self._agents[a.agent_id] = a
        return a

    async def get(self, agent_id: str) -> Agent | None:
        return self._agents.get(agent_id)

    async def copy(self, owner: Principal, source_id: str, name: str | None) -> Agent | None:
        source = await self.get(source_id)
        if source is None or not can_copy(owner, source):
            return None
        if source.workflow_id:
            raise ValueError("워크플로를 복사하려면 DB 저장소가 필요합니다.")
        return await self.create(owner, name=copy_name(source, name), system_prompt=source.system_prompt,
                                 tools=source.tools, description=source.description, doc_ids=source.doc_ids)

    async def visible_to(self, p: Principal) -> list[Agent]:
        return [a for a in self._agents.values() if can_view(p, a)]

    async def managed_by(self, p: Principal) -> list[Agent]:
        return [a for a in self._agents.values() if can_manage_dept(p, a)]

    async def save(self, agent: Agent) -> Agent:
        self._agents[agent.agent_id] = agent
        return agent

    async def update(self, agent: Agent, **changes: object) -> Agent:
        current = await self.get(agent.agent_id)
        return await self.save(replace(current, **changes)) if current is not None else agent

    async def delete(self, agent_id: str, *, actor: Principal | None = None) -> None:
        self._agents.pop(agent_id, None)


# ── 공유 요청 (agent_share_request) ─────────────────────────

def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class ShareRequest:
    request_id: str
    agent_id: str
    requester_id: str
    approver_id: str  # 바로 위 관리자 (admin 은 이 값과 상관없이 결정할 수 있다)
    requested_scope: SharedScope
    comment: str = ""  # 요청 사유
    status: RequestStatus = "pending"
    decided_by: str | None = None
    decision_comment: str = ""  # 승인·반려 의견
    requested_at: datetime = field(default_factory=_now)
    decided_at: datetime | None = None


def can_request_share(p: Principal, a: Agent) -> bool:
    """더 넓은 공유는 지금 관리하는 사람이 요청한다: 개인=만든 사람, 부서 공유=부서장(→ admin 승인).
    admin 도 남의 에이전트는 직접 범위를 바꾸지 않는다."""
    if _is_owner(p, a) and (a.scope == "personal" or _is_admin(p)):
        return True
    return a.scope == "dept" and _heads_owner_dept(p, a)


def can_unshare(p: Principal, a: Agent) -> bool:
    return can_edit(p, a)


def can_decide(p: Principal, r: ShareRequest) -> bool:
    return _is_admin(p) or r.approver_id == p.user_id


def can_see_request(p: Principal, r: ShareRequest) -> bool:
    return can_decide(p, r) or r.requester_id == p.user_id


@dataclass
class InMemoryShareRequestStore:
    _requests: dict[str, ShareRequest] = field(default_factory=dict)

    async def create(self, agent: Agent, requester: Principal, approver_id: str, scope: SharedScope, comment: str) -> ShareRequest:
        r = ShareRequest(str(uuid.uuid4()), agent.agent_id, requester.user_id, approver_id, scope, comment)
        self._requests[r.request_id] = r
        return r

    async def get(self, request_id: str) -> ShareRequest | None:
        return self._requests.get(request_id)

    async def pending_for_agent(self, agent_id: str) -> ShareRequest | None:
        return next((r for r in self._requests.values() if r.agent_id == agent_id and r.status == "pending"), None)

    async def visible_to(self, p: Principal) -> list[ShareRequest]:
        items = [r for r in self._requests.values() if can_see_request(p, r)]
        return sorted(items, key=lambda r: r.requested_at, reverse=True)

    async def decide(self, r: ShareRequest, by: Principal, approved: bool, comment: str = "",
                     *, agents: InMemoryAgentStore | None = None) -> ShareRequest:
        current = self._requests.get(r.request_id)
        if current is not None and current.status != "pending":
            if agents is not None:
                raise ValueError("이미 처리된 요청입니다")
            return current
        if approved and agents is not None:
            agent = await agents.get(r.agent_id)
            if agent is None or agent.status != "active":
                raise ValueError("에이전트가 삭제됐거나 비활성화되어 승인할 수 없습니다")
            if SCOPE_ORDER[r.requested_scope] > SCOPE_ORDER[agent.scope]:
                await agents.update(agent, scope=r.requested_scope)
        r = replace(
            r, status="approved" if approved else "rejected", decided_by=by.user_id,
            decision_comment=comment, decided_at=_now(),
        )
        self._requests[r.request_id] = r
        return r

    async def cancel_pending(self, agent_id: str, by: Principal, reason: str) -> None:
        """에이전트가 지워지거나 공유를 거두면 대기 중인 요청은 반려 처리한다."""
        r = await self.pending_for_agent(agent_id)
        if r is not None:
            await self.decide(r, by, approved=False, comment=reason)
