"""커스텀 에이전트 만들기·조회·관리, 에이전트에 넣을 수 있는 툴 목록.

볼 수 없는 에이전트는 404 (있는지도 알려주지 않는다), 볼 수는 있지만 권한이 없으면 403.
권한 규칙은 services/agents.py 참고.

문서 고정 (2026-12-03): 만든 사람은 자기가 볼 수 있는 문서만 고정한다 (check_docs).
에이전트 필요 등급은 고정 문서 등급 중 가장 높은 값으로 계산만 한다 (관리자가 따로 정하지 않는다).
보는 사람이 못 보는 고정 문서는 제목·id 를 숨기고 개수(hidden_doc_count)만 알려 준다.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from openai import APIConnectionError, APIError, APITimeoutError
from pydantic import BaseModel, Field

from contracts.permission import Principal
from guardrail import review_log
from guardrail.agent_prompt import review_prompt
from routers.deps import current_user, get_services
from routers.page_permissions import can_access, load_rules, require_features
from services import agents as rules
from services.agent_draft import draft_agent
from services.agents import Agent, ShareRequest
from services.container import AppServices
from services.tool_access import ToolAccess

router = APIRouter(tags=["agents"])

MAX_TOOLS = 20
MAX_DOCS = 50


class ToolOut(BaseModel):
    name: str
    display_name: str
    description: str
    effect: str  # read(조회) | write(등록·변경) | send(발송)
    domain: str  # 화면에서 묶어 보여 주는 업무 분류


class ToolAccessIn(BaseModel):
    enabled: bool = Field(strict=True)


class AdminToolOut(ToolOut, ToolAccessIn):
    pass


def tool_out(spec) -> ToolOut:
    return ToolOut(name=spec.name, display_name=spec.label, description=spec.description,
                   effect=spec.effect, domain=spec.domain)


class AgentIn(BaseModel):
    model_config = {"json_schema_extra": {"examples": [{
        "name": "계산 도우미",
        "description": "덧셈·곱셈을 대신 해 준다",
        "system_prompt": "숫자 계산은 반드시 툴로 하고, 결과만 짧게 답한다.",
        "tools": ["add", "multiply"],
    }]}}

    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=1000)
    system_prompt: str = Field(min_length=1, max_length=4000)
    tools: list[str] = Field(default_factory=list, max_length=MAX_TOOLS)
    # 역할 지시에 '주의' 표시가 있어도 이대로 저장하는 사유 (가드레일 HITL). 없으면 표시된 문장과 함께 409
    review_reason: str | None = Field(default=None, max_length=500)
    doc_ids: list[str] = Field(default_factory=list, max_length=MAX_DOCS)  # 고정 문서. 비우면 볼 수 있는 문서 전체


class AgentPatch(BaseModel):
    """바꿀 항목만 보낸다. 공유 범위(scope)는 승인 절차로만 바뀐다."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=1000)
    system_prompt: str | None = Field(default=None, min_length=1, max_length=4000)
    tools: list[str] | None = Field(default=None, max_length=MAX_TOOLS)
    review_reason: str | None = Field(default=None, max_length=500)
    doc_ids: list[str] | None = Field(default=None, max_length=MAX_DOCS)  # [] 를 보내면 고정을 모두 푼다


class PromptReviewIn(BaseModel):
    system_prompt: str = Field(min_length=1, max_length=4000)


class DocOut(BaseModel):
    doc_id: str
    title: str
    category: str | None = None
    domain: str | None = None  # 직무 (업무 분류). 비어 있으면 공통
    scope: str
    security_grade: int


class AgentOut(BaseModel):
    agent_id: str
    owner_user_id: str
    name: str
    description: str
    system_prompt: str
    tools: list[str]
    scope: str
    status: str
    required_grade: int = 1  # 고정 문서 등급 중 가장 높은 값 (고정 문서가 없으면 1)
    docs: list[DocOut] = []  # 고정 문서 중 보는 사람이 볼 수 있는 것
    hidden_doc_count: int = 0  # 고정 문서 중 보는 사람이 볼 수 없는 것 (검색에서 빠진다)
    # 화면에서 버튼을 보여줄지 정하는 값 (실제 검사는 서버가 다시 한다)
    can_edit: bool  # 이름·설명·프롬프트·툴 수정 (공유 중·승인 대기 중이면 false)
    can_copy: bool
    can_delete: bool
    can_disable: bool
    can_enable: bool
    can_request_share: bool
    can_unshare: bool
    pending_share_scope: str | None = None  # 승인 대기 중인 공유 요청이 있으면 그 범위
    workflow_id: str | None = None  # 개발자 모드 워크플로로 동작하는 에이전트
    is_workflow: bool = False
    # 역할 지시 검토 결과 (가드레일 HITL): {"level": ok|check|caution, "flags": [{sentence, level, reasons}]}
    prompt_review: dict = Field(default_factory=lambda: {"level": "ok", "flags": []})


async def edit_lock(a: Agent, svc: AppServices) -> str | None:
    """공유된 에이전트는 승인받은 그대로 써야 하므로 편집을 막는다. 고치려면 공유를 해제한다."""
    if a.scope != "personal":
        return "공유 중인 에이전트는 수정할 수 없습니다. 공유를 해제한 뒤 수정하고 다시 공유 요청하세요"
    if await svc.share_requests.pending_for_agent(a.agent_id) is not None:
        return "공유 승인 대기 중인 에이전트는 수정할 수 없습니다. 요청이 처리된 뒤 수정하세요"
    return None


async def pinned_docs(a: Agent, p: Principal, svc: AppServices) -> tuple[int, list[DocOut], int]:
    """(필요 등급, 보는 사람이 볼 수 있는 고정 문서, 못 보는 고정 문서 수)."""
    if not a.doc_ids or svc.doc_catalog is None:
        return 1, [], 0
    grades = await svc.doc_catalog.grades(list(a.doc_ids))
    docs = [DocOut(**d) for d in await svc.doc_catalog.readable(p, list(a.doc_ids))]
    existing = [d for d in a.doc_ids if d in grades]  # 지워진 문서는 세지 않는다
    return max(grades.values(), default=1), docs, len(existing) - len(docs)


async def check_docs(svc: AppServices, user: Principal, doc_ids: list[str]) -> tuple[str, ...]:
    """고정할 문서는 고정하는 사람이 볼 수 있는 문서여야 한다 (없는 문서와 못 보는 문서를 같은 문구로)."""
    doc_ids = [str(d).strip() for d in doc_ids]
    if not doc_ids:
        return ()
    if len(set(doc_ids)) != len(doc_ids):
        raise HTTPException(422, "같은 문서를 두 번 고정할 수 없습니다")
    if svc.doc_catalog is None:
        raise HTTPException(422, "문서 고정은 문서 DB(DOC_STORE=db)를 쓸 때만 할 수 있습니다")
    readable = {d["doc_id"] for d in await svc.doc_catalog.readable(user, doc_ids)}
    if missing := [d for d in doc_ids if d not in readable]:
        raise HTTPException(422, f"고정할 수 없는 문서입니다 (없거나 볼 권한이 없음): {', '.join(missing)}")
    return tuple(doc_ids)


async def to_out(a: Agent, p: Principal, svc: AppServices) -> AgentOut:
    from services.workflow_runs import load_release

    pending = await svc.share_requests.pending_for_agent(a.agent_id)
    widest = a.scope == "company"
    release = await load_release(a.workflow_id) if a.workflow_id else None
    graph = release[1] if release else {}
    flow_ids = {node_id for edge in graph.get("edges", []) if edge.get("targetHandle") == "in"
                for node_id in (edge["source"], edge["target"])}
    kinds = [node["data"]["kind"] for node in graph.get("nodes", []) if node["id"] in flow_ids]
    is_workflow = bool(a.workflow_id) and (
        not release or kinds.count("agent") != 1
        or any(kind not in {"start", "end", "agent"} for kind in kinds)
    )
    required_grade, docs, hidden = await pinned_docs(a, p, svc)
    return AgentOut(
        agent_id=a.agent_id, owner_user_id=a.owner_user_id, name=a.name, description=a.description,
        system_prompt=a.system_prompt, tools=list(a.tools), scope=a.scope, status=a.status,
        required_grade=required_grade, docs=docs, hidden_doc_count=hidden,
        can_edit=rules.can_edit(p, a) and await edit_lock(a, svc) is None,
        can_copy=rules.can_copy(p, a),
        can_delete=rules.can_edit(p, a),
        can_disable=a.status == "active" and rules.can_disable(p, a),
        can_enable=a.status == "disabled" and rules.can_enable(p, a),
        can_request_share=(a.status == "active" and not widest and pending is None
                           and rules.can_request_share(p, a)),
        can_unshare=a.scope != "personal" and rules.can_unshare(p, a),
        pending_share_scope=pending.requested_scope if pending else None,
        workflow_id=a.workflow_id,
        is_workflow=is_workflow,
        prompt_review=review_prompt(a.system_prompt).as_dict(),
    )


async def review_before_save(system_prompt: str, reason: str | None, user: Principal,
                             agent_id: str | None = None) -> None:
    """가드레일 HITL. 규칙이 역할 지시에 '주의' 표시를 하면 사유를 받기 전에는 저장하지 않는다.
    사유가 있으면 저장을 허락하고 결정을 기록한다. '확인' 표시는 저장은 그대로, 기록만 남긴다."""
    review = review_prompt(system_prompt).as_dict()
    reason = (reason or "").strip()
    if review["level"] == "caution" and not reason:
        raise HTTPException(409, {
            "message": "역할 지시에 검토가 필요한 문장이 있습니다. 고치거나, 이대로 저장하려면 사유를 적어 주세요.",
            "review": review,
        })
    if review["level"] != "ok":
        await review_log.record("prompt_saved", user_id=user.user_id, agent_id=agent_id, review=review, reason=reason)


async def check_tools(svc: AppServices, names: list[str]) -> tuple[str, ...]:
    """관리자가 등록해 둔 툴 중에서만 고를 수 있다."""
    if len(set(names)) != len(names):
        raise HTTPException(422, "같은 툴을 두 번 넣을 수 없습니다")
    unknown = [n for n in names if await svc.tools.get(n) is None]
    if unknown:
        raise HTTPException(422, f"등록되지 않은 툴입니다: {', '.join(unknown)}")
    return tuple(names)


async def load(svc: AppServices, agent_id: str, user: Principal, allowed: Callable[[Principal, Agent], bool]) -> Agent:
    a = await svc.agents.get(agent_id)
    if a is None or not rules.can_view(user, a):
        raise HTTPException(404, "에이전트를 찾을 수 없습니다")
    if not allowed(user, a):
        raise HTTPException(403, "이 에이전트에 대한 권한이 없습니다")
    return a


@router.get("/api/agent-docs", response_model=list[DocOut])
async def list_pinnable_docs(
    user: Principal = Depends(current_user), svc: AppServices = Depends(get_services),
) -> list[DocOut]:
    """에이전트에 고정할 수 있는 문서 = 내가 볼 수 있는 문서. 문서 DB 를 쓰지 않으면 빈 목록."""
    if svc.doc_catalog is None:
        return []
    return [DocOut(**d) for d in await svc.doc_catalog.readable(user)]


@router.get("/api/tools", response_model=list[ToolOut])
async def list_tools(
    _: Principal = Depends(current_user), svc: AppServices = Depends(get_services),
) -> list[ToolOut]:
    """에이전트를 만들 때 고를 수 있는 툴. 실제 실행 가능 여부는 실행 때 권한 정책이 다시 판정한다."""
    tools = await svc.available_tools()
    return [tool_out(spec) for spec in await tools.specs()]


class DraftIn(BaseModel):
    model_config = {"json_schema_extra": {"examples": [
        {"description": "회의 메모를 받아서 결정 사항과 할 일을 정리해 주는 에이전트"},
    ]}}

    description: str = Field(min_length=2, max_length=1200)


class DraftOut(BaseModel):
    name: str
    description: str
    system_prompt: str
    tools: list[str]
    source: str  # llm | fallback (LLM 답을 못 써서 키워드로 만든 초안)
    dropped_tools: list[str]  # LLM 이 골랐지만 등록되지 않아 뺀 툴
    suggested_tools: list[str]  # LLM 이 고른 등록·발송 툴. 체크하지 않고 추천으로만 보여 준다
    missing: list[str]  # 필요하지만 등록된 툴로는 못 하는 일 (관리자에게 툴 요청할 때 근거)


@router.post("/api/agents/draft", response_model=DraftOut, dependencies=[Depends(require_features("create.draft"))])
async def make_draft(
    body: DraftIn, _: Principal = Depends(current_user), svc: AppServices = Depends(get_services),
) -> DraftOut:
    """자연어 설명으로 에이전트 초안을 만든다. 저장하지 않는다 (확인 후 POST /api/agents)."""
    try:
        tools = await svc.available_tools()
        d = await draft_agent(svc.draft_llm or svc.llm, body.description, await tools.specs())
    except (APITimeoutError, APIConnectionError, APIError) as e:
        raise HTTPException(502, "LLM 서버 응답이 없습니다. 잠시 후 다시 시도해 주세요.") from e
    return DraftOut(**d.__dict__)


@router.post("/api/agents/prompt-review")
async def preview_prompt_review(body: PromptReviewIn, user: Principal = Depends(current_user)) -> dict:
    """역할 지시를 저장하기 전에 검토 표시를 미리 본다 (가드레일 HITL). 막지 않고 결과만 돌려준다."""
    return review_prompt(body.system_prompt).as_dict()


@router.post("/api/agents", response_model=AgentOut, status_code=201, dependencies=[Depends(require_features("create.save"))])
async def create_agent(
    body: AgentIn, user: Principal = Depends(current_user), svc: AppServices = Depends(get_services),
) -> AgentOut:
    tools = await check_tools(svc, body.tools)
    await check_tools_enabled(svc, tools)
    await review_before_save(body.system_prompt, body.review_reason, user)
    doc_ids = await check_docs(svc, user, body.doc_ids)
    a = await svc.agents.create(
        user, name=body.name, system_prompt=body.system_prompt, tools=tools, description=body.description,
        doc_ids=doc_ids,
    )
    return await to_out(a, user, svc)


@router.get("/api/agents", response_model=list[AgentOut])
async def list_agents(
    mine: bool = False, user: Principal = Depends(current_user), svc: AppServices = Depends(get_services),
) -> list[AgentOut]:
    """내가 볼 수 있는 에이전트. mine=true 면 내가 만든 것만."""
    agents = await svc.agents.visible_to(user)
    if mine:
        agents = [a for a in agents if a.owner_user_id == user.user_id]
    return [await to_out(a, user, svc) for a in agents]


class AdminAgentOut(BaseModel):
    agent_id: str
    name: str
    description: str
    owner_user_id: str
    owner_name: str | None
    owner_dept_id: int | str | None
    owner_dept_name: str | None
    scope: str
    status: str
    required_grade: int  # 고정 문서에서 계산 (관리자가 정하지 않는다)
    doc_count: int  # 고정 문서 수


def agent_admin(user: Principal = Depends(current_user)) -> Principal:
    if rules.ADMIN not in user.roles:
        raise HTTPException(403, "관리자만 에이전트 권한을 설정할 수 있습니다.")
    return user


async def check_tools_enabled(svc: AppServices, names) -> None:
    policies = await svc.tool_access.all()
    if any(not policies.get(name, ToolAccess()).enabled for name in names):
        raise HTTPException(403, "비활성화된 도구가 포함되어 있습니다.")


@router.get("/api/admin/tools", response_model=list[AdminToolOut], dependencies=[Depends(agent_admin)])
async def list_managed_tools(svc: AppServices = Depends(get_services)) -> list[AdminToolOut]:
    policies = await svc.tool_access.all()
    results = []
    for spec in await svc.tools.specs():
        access = policies.get(spec.name, ToolAccess())
        results.append(AdminToolOut(**tool_out(spec).model_dump(), enabled=access.enabled))
    return results


@router.put("/api/admin/tools/{name}", response_model=AdminToolOut, dependencies=[Depends(agent_admin)])
async def update_tool_access(name: str, body: ToolAccessIn, svc: AppServices = Depends(get_services)) -> AdminToolOut:
    tool = await svc.tools.get(name)
    if tool is None:
        raise HTTPException(404, "등록된 도구를 찾을 수 없습니다.")
    await svc.tool_access.save(name, ToolAccess(body.enabled))
    return AdminToolOut(**tool_out(tool.spec).model_dump(), **body.model_dump())


@router.get("/api/admin/agents", response_model=list[AdminAgentOut])
async def list_managed_agents(
    user: Principal = Depends(agent_admin), svc: AppServices = Depends(get_services),
) -> list[AdminAgentOut]:
    results = []
    for a in await svc.agents.visible_to(user):
        required_grade, _, _ = await pinned_docs(a, user, svc)
        results.append(AdminAgentOut(
            **{k: getattr(a, k) for k in AdminAgentOut.model_fields if k not in ("required_grade", "doc_count")},
            required_grade=required_grade, doc_count=len(a.doc_ids),
        ))
    return results


@router.get("/api/agents/{agent_id}", response_model=AgentOut)
async def get_agent(
    agent_id: str, user: Principal = Depends(current_user), svc: AppServices = Depends(get_services),
) -> AgentOut:
    return await to_out(await load(svc, agent_id, user, rules.can_view), user, svc)


class AgentCopyIn(BaseModel):
    model_config = {"str_strip_whitespace": True}
    name: str | None = Field(default=None, min_length=1, max_length=100)


@router.post("/api/agents/{agent_id}/copy", response_model=AgentOut, status_code=201,
             dependencies=[Depends(require_features("agents", "create.save"))])
async def copy_agent(
    agent_id: str, body: AgentCopyIn,
    user: Principal = Depends(current_user), svc: AppServices = Depends(get_services),
) -> AgentOut:
    try:
        duplicate = await svc.agents.copy(user, agent_id, body.name)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    if duplicate is None:
        raise HTTPException(404, "복사할 수 있는 에이전트를 찾을 수 없습니다.")
    if duplicate.doc_ids:  # 복사하는 사람이 볼 수 없는 고정 문서는 복사본에 넣지 않는다
        readable = ({d["doc_id"] for d in await svc.doc_catalog.readable(user, list(duplicate.doc_ids))}
                    if svc.doc_catalog is not None else set())
        keep = tuple(d for d in duplicate.doc_ids if d in readable)
        if keep != duplicate.doc_ids:
            duplicate = await svc.agents.update(duplicate, doc_ids=keep)
    return await to_out(duplicate, user, svc)


@router.patch("/api/agents/{agent_id}", response_model=AgentOut, dependencies=[Depends(require_features("agents.edit"))])
async def update_agent(
    agent_id: str, body: AgentPatch,
    user: Principal = Depends(current_user), svc: AppServices = Depends(get_services),
) -> AgentOut:
    a = await load(svc, agent_id, user, rules.can_edit)
    if (lock := await edit_lock(a, svc)) is not None:
        raise HTTPException(409, lock)
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    reason = changes.pop("review_reason", None)
    if "system_prompt" in changes:
        await review_before_save(changes["system_prompt"], reason, user, a.agent_id)
    if "tools" in changes:
        changes["tools"] = await check_tools(svc, changes["tools"])
        await check_tools_enabled(svc, set(changes["tools"]) - set(a.tools))
    if "doc_ids" in changes:
        changes["doc_ids"] = await check_docs(svc, user, changes["doc_ids"])
    return await to_out(await svc.agents.update(a, **changes), user, svc)


@router.post("/api/agents/{agent_id}/disable", response_model=AgentOut, dependencies=[Depends(require_features("agents.disable"))])
async def disable_agent(
    agent_id: str, user: Principal = Depends(current_user), svc: AppServices = Depends(get_services),
) -> AgentOut:
    a = await load(svc, agent_id, user, rules.can_disable)
    return await to_out(await svc.agents.update(a, status="disabled", disabled_by=user.user_id), user, svc)


@router.post("/api/agents/{agent_id}/enable", response_model=AgentOut, dependencies=[Depends(require_features("agents.enable"))])
async def enable_agent(
    agent_id: str, user: Principal = Depends(current_user), svc: AppServices = Depends(get_services),
) -> AgentOut:
    a = await load(svc, agent_id, user, rules.can_enable)
    return await to_out(await svc.agents.update(a, status="active", disabled_by=None), user, svc)


@router.delete("/api/agents/{agent_id}", status_code=204, dependencies=[Depends(require_features("agents.delete"))])
async def delete_agent(
    agent_id: str, user: Principal = Depends(current_user), svc: AppServices = Depends(get_services),
) -> None:
    await load(svc, agent_id, user, rules.can_edit)
    await svc.share_requests.cancel_pending(agent_id, user, "에이전트가 삭제됨")
    await svc.agents.delete(agent_id, actor=user)


# ── 공유 요청 ──────────────────────────────────────────────

class ShareRequestIn(BaseModel):
    scope: Literal["dept", "company"]
    comment: str = Field(default="", max_length=1000)  # 요청 사유


class DecisionIn(BaseModel):
    comment: str = Field(default="", max_length=1000)


class ShareRequestOut(BaseModel):
    request_id: str
    agent_id: str
    agent_name: str
    requester_id: str
    approver_id: str
    requested_scope: str
    comment: str
    status: str  # pending | approved | rejected
    decided_by: str | None
    decision_comment: str
    requested_at: datetime
    decided_at: datetime | None
    can_decide: bool
    # 공유하려는 에이전트의 역할 지시 검토 결과 (승인자가 보고 판단한다)
    prompt_review: dict = Field(default_factory=lambda: {"level": "ok", "flags": []})


async def request_out(r: ShareRequest, p: Principal, svc: AppServices, *, may_decide: bool = True) -> ShareRequestOut:
    a = await svc.agents.get(r.agent_id)
    return ShareRequestOut(
        **{k: getattr(r, k) for k in (
            "request_id", "agent_id", "requester_id", "approver_id", "requested_scope", "comment",
            "status", "decided_by", "decision_comment", "requested_at", "decided_at",
        )},
        agent_name=a.name if a else "(삭제된 에이전트)",
        can_decide=may_decide and r.status == "pending" and rules.can_decide(p, r),
        prompt_review=review_prompt(a.system_prompt).as_dict() if a else {"level": "ok", "flags": []},
    )


@router.post("/api/agents/{agent_id}/share-requests", response_model=ShareRequestOut, status_code=201,
             dependencies=[Depends(require_features("agents.share"))])
async def request_share(
    agent_id: str, body: ShareRequestIn,
    user: Principal = Depends(current_user), svc: AppServices = Depends(get_services),
) -> ShareRequestOut:
    """공유 범위를 넓혀 달라고 바로 위 관리자에게 요청한다. admin 은 바로 적용된다."""
    a = await load(svc, agent_id, user, rules.can_request_share)
    if a.status != "active":
        raise HTTPException(409, "비활성화된 에이전트는 공유할 수 없습니다")
    if rules.SCOPE_ORDER[body.scope] <= rules.SCOPE_ORDER[a.scope]:
        raise HTTPException(409, f"이미 '{a.scope}' 범위로 공유되어 있습니다")
    if await svc.share_requests.pending_for_agent(a.agent_id) is not None:
        raise HTTPException(409, "이미 승인 대기 중인 공유 요청이 있습니다")
    review = review_prompt(a.system_prompt).as_dict()
    if review["level"] == "caution" and not body.comment.strip():  # 가드레일 HITL: 승인자가 볼 사유를 받는다
        raise HTTPException(409, {"message": "역할 지시에 검토가 필요한 문장이 있어 공유 요청 사유가 필요합니다.",
                                  "review": review})
    if review["level"] != "ok":
        await review_log.record("share_requested", user_id=user.user_id, agent_id=a.agent_id, review=review,
                                reason=body.comment.strip(), scope=body.scope)

    superior = svc.users.superior_of(user)
    if superior is None:  # admin: 위가 없으니 바로 적용 (기록은 남긴다)
        r = await svc.share_requests.create(a, user, user.user_id, body.scope, body.comment)
        try:
            r = await svc.share_requests.decide(r, user, approved=True, comment="관리자 직접 적용", agents=svc.agents)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
    else:
        r = await svc.share_requests.create(a, user, superior.user_id, body.scope, body.comment)
    return await request_out(r, user, svc)


@router.get("/api/share-requests", response_model=list[ShareRequestOut])
async def list_share_requests(
    box: Literal["inbox", "received", "outbox", "all"] = "all",
    surface: Literal["inbox", "shares"] = "shares",
    user: Principal = Depends(current_user), svc: AppServices = Depends(get_services),
) -> list[ShareRequestOut]:
    """내가 보냈거나 받은 요청 중 해당 화면에서 볼 수 있는 항목."""
    grants = await load_rules(user)
    sent = box in ("outbox", "all") and can_access(user, grants, f"{surface}.sent")
    received = box in ("inbox", "received", "all") and can_access(user, grants, f"{surface}.received")
    may_decide = received and any(can_access(user, grants, f"{surface}.{action}") for action in ("approve", "reject"))
    if not sent and not received:
        return []
    items = await svc.share_requests.visible_to(user)
    return [await request_out(r, user, svc, may_decide=may_decide)
            for r in items if (sent and r.requester_id == user.user_id)
            or (received and r.approver_id == user.user_id and (box != "inbox" or r.status == "pending"))]


@router.get("/api/admin/share-requests", response_model=list[ShareRequestOut])
async def list_admin_share_requests(
    user: Principal = Depends(agent_admin), svc: AppServices = Depends(get_services),
) -> list[ShareRequestOut]:
    return [await request_out(item, user, svc) for item in await svc.share_requests.visible_to(user)]


async def _decide(svc: AppServices, request_id: str, user: Principal, approved: bool, comment: str,
                  surface: Literal["inbox", "shares"]) -> ShareRequestOut:
    r = await svc.share_requests.get(request_id)
    if r is None or not rules.can_see_request(user, r):
        raise HTTPException(404, "공유 요청을 찾을 수 없습니다")
    if not rules.can_decide(user, r):
        raise HTTPException(403, "이 요청을 결정할 권한이 없습니다")
    grants = await load_rules(user)
    action = "approve" if approved else "reject"
    if not all(can_access(user, grants, f"{surface}.{feature}") for feature in ("received", action)):
        raise HTTPException(403, "이 요청을 결정할 권한이 없습니다")
    if r.status != "pending":
        raise HTTPException(409, "이미 처리된 요청입니다")
    try:
        decided = await svc.share_requests.decide(r, user, approved, comment, agents=svc.agents)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    a = await svc.agents.get(r.agent_id)
    if a is not None:  # 가드레일 HITL: 검토 표시가 있는 에이전트를 승인자가 어떻게 정했는지 남긴다
        review = review_prompt(a.system_prompt).as_dict()
        if review["level"] != "ok":
            await review_log.record("share_approved" if approved else "share_rejected", user_id=user.user_id,
                                    agent_id=a.agent_id, review=review, reason=comment.strip(),
                                    request_id=r.request_id)
    return await request_out(decided, user, svc)


@router.post("/api/share-requests/{request_id}/approve", response_model=ShareRequestOut)
async def approve_share(
    request_id: str, body: DecisionIn | None = None,
    user: Principal = Depends(current_user), svc: AppServices = Depends(get_services),
    surface: Literal["inbox", "shares"] = "shares",
) -> ShareRequestOut:
    return await _decide(svc, request_id, user, True, body.comment if body else "", surface)


@router.post("/api/share-requests/{request_id}/reject", response_model=ShareRequestOut)
async def reject_share(
    request_id: str, body: DecisionIn | None = None,
    user: Principal = Depends(current_user), svc: AppServices = Depends(get_services),
    surface: Literal["inbox", "shares"] = "shares",
) -> ShareRequestOut:
    return await _decide(svc, request_id, user, False, body.comment if body else "", surface)


@router.post("/api/agents/{agent_id}/unshare", response_model=AgentOut, dependencies=[Depends(require_features("agents.unshare"))])
async def unshare_agent(
    agent_id: str, user: Principal = Depends(current_user), svc: AppServices = Depends(get_services),
) -> AgentOut:
    """공유를 거두고 개인용으로 되돌린다. 승인 없이 주인·admin 이 바로 한다."""
    a = await load(svc, agent_id, user, rules.can_unshare)
    await svc.share_requests.cancel_pending(a.agent_id, user, "공유를 거둠")
    return await to_out(await svc.agents.update(a, scope="personal"), user, svc)
