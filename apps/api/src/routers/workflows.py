"""Save and reopen workflows owned by the signed-in user."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import func, select, update

from contracts.permission import Principal
from db.engine import session_scope
from db.models import PrivateWorkflow
from routers.deps import current_user

router = APIRouter(prefix="/api/workflows", tags=["workflows"])
NodeId = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,8}$")]
Text = Annotated[str, StringConstraints(max_length=4000)]
BRANCH_OUTPUTS = {
    "condition": {"true", "false"},
    "router": {"case_1", "case_2", "default"},
    "human_approval": {"approved", "rejected"},
}


class NodePosition(BaseModel):
    x: float = Field(ge=-1_000_000, le=1_000_000)
    y: float = Field(ge=-1_000_000, le=1_000_000)


class NodeData(BaseModel):
    kind: Literal["start", "end", "llm", "agent", "tool", "condition", "router", "human_approval", "rag_search"]
    name: str = Field(max_length=100)
    variable: str | None = Field(default=None, max_length=100)
    systemPrompt: Text | None = None
    prompt: Text | None = None
    toolName: str | None = Field(default=None, max_length=200)
    expression: Text | None = None
    operator: Literal["==", "!=", "contains", "not_contains", ">", "<", ">=", "<="] | None = None
    compareValue: Text | None = None
    query: Text | None = None
    case1: str | None = Field(default=None, max_length=200)
    case2: str | None = Field(default=None, max_length=200)
    approvalMessage: Text | None = None

    @model_validator(mode="after")
    def tool_has_reference(self):
        if self.kind == "tool" and not (self.toolName or "").strip():
            raise ValueError("도구 요소에는 등록된 도구 식별자가 필요합니다.")
        return self


class WorkflowNode(BaseModel):
    id: NodeId
    position: NodePosition
    data: NodeData


class WorkflowEdge(BaseModel):
    source: NodeId
    target: NodeId
    sourceHandle: Literal["out", "resource", "true", "false", "case_1", "case_2", "default", "approved", "rejected"]
    targetHandle: Literal["in", "model", "tool"]


class WorkflowGraph(BaseModel):
    nodes: list[WorkflowNode] = Field(max_length=100)
    edges: list[WorkflowEdge] = Field(max_length=300)

    @model_validator(mode="after")
    def validate_links(self):
        kinds = {node.id: node.data.kind for node in self.nodes}
        if len(kinds) != len(self.nodes):
            raise ValueError("요소 식별자가 중복됩니다.")
        links = set()
        models = set()
        branch_links = set()
        outgoing: dict[str, list[str]] = {node_id: [] for node_id in kinds}
        incoming = dict.fromkeys(kinds, 0)
        for edge in self.edges:
            src, dst = edge.source, edge.target
            if src == dst or src not in kinds or dst not in kinds:
                raise ValueError("연결에는 서로 다른 두 요소가 필요합니다.")
            link = (src, dst, edge.sourceHandle, edge.targetHandle)
            if link in links:
                raise ValueError("같은 연결이 중복됩니다.")
            links.add(link)
            outputs = BRANCH_OUTPUTS.get(kinds[src], {"out"} if kinds[src] != "end" else set())
            if edge.sourceHandle in outputs and edge.targetHandle == "in" and kinds[dst] != "start":
                if kinds[src] in BRANCH_OUTPUTS:
                    port = (src, edge.sourceHandle)
                    if port in branch_links:
                        raise ValueError("분기 출력마다 한 경로만 연결할 수 있습니다.")
                    branch_links.add(port)
                outgoing[src].append(dst)
                incoming[dst] += 1
            elif (edge.sourceHandle == "resource" and kinds[dst] == "agent"
                  and ((kinds[src] == "tool" and edge.targetHandle == "tool")
                       or (kinds[src] == "llm" and edge.targetHandle == "model" and dst not in models))):
                if edge.targetHandle == "model":
                    models.add(dst)
            else:
                raise ValueError("연결할 수 없는 요소 또는 포트입니다.")
        pending = [node_id for node_id, degree in incoming.items() if degree == 0]
        visited = 0
        while pending:
            visited += 1
            for target in outgoing[pending.pop()]:
                incoming[target] -= 1
                if incoming[target] == 0:
                    pending.append(target)
        if visited != len(kinds):
            raise ValueError("실행 흐름에 순환 연결을 만들 수 없습니다.")
        return self


class WorkflowIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    graph: WorkflowGraph


class WorkflowUpdate(WorkflowIn):
    version: int = Field(ge=1, le=2**31 - 2)


class WorkflowSummary(BaseModel, from_attributes=True):
    id: UUID
    name: str
    version: int
    updated_at: datetime


class WorkflowOut(WorkflowSummary):
    graph: WorkflowGraph


def workflow_owner(user: Principal = Depends(current_user)) -> int:
    owner_id = user.attributes.get("user_pk")
    if owner_id is None:
        raise HTTPException(403, "워크플로를 저장하거나 불러오려면 로그인 모드가 필요합니다.")
    return owner_id


Owner = Annotated[int, Depends(workflow_owner)]


@router.get("", response_model=list[WorkflowSummary])
async def list_workflows(owner: Owner, offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0):
    async with session_scope() as session:
        return (await session.execute(
            select(PrivateWorkflow.id, PrivateWorkflow.name, PrivateWorkflow.version, PrivateWorkflow.updated_at)
            .where(PrivateWorkflow.owner_user_id == owner)
            .order_by(PrivateWorkflow.updated_at.desc(), PrivateWorkflow.id.desc()).offset(offset).limit(51)
        )).mappings().all()


@router.post("", response_model=WorkflowOut, status_code=201)
async def create_workflow(body: WorkflowIn, owner: Owner):
    async with session_scope() as session:
        workflow = PrivateWorkflow(owner_user_id=owner, name=body.name, graph=body.graph.model_dump(exclude_none=True))
        session.add(workflow)
        await session.flush()
        result = WorkflowOut.model_validate(workflow)
        await session.commit()
        return result


@router.get("/{workflow_id}", response_model=WorkflowOut)
async def get_workflow(workflow_id: UUID, owner: Owner):
    async with session_scope() as session:
        workflow = await session.scalar(select(PrivateWorkflow).where(
            PrivateWorkflow.id == workflow_id, PrivateWorkflow.owner_user_id == owner))
        if workflow is None:
            raise HTTPException(404, "워크플로를 찾을 수 없습니다.")
        return WorkflowOut.model_validate(workflow)


@router.put("/{workflow_id}", response_model=WorkflowOut)
async def update_workflow(workflow_id: UUID, body: WorkflowUpdate, owner: Owner):
    async with session_scope() as session:
        owned = (PrivateWorkflow.id == workflow_id, PrivateWorkflow.owner_user_id == owner)
        workflow = await session.scalar(update(PrivateWorkflow)
            .where(*owned, PrivateWorkflow.version == body.version)
            .values(name=body.name, graph=body.graph.model_dump(exclude_none=True),
                    version=PrivateWorkflow.version + 1, updated_at=func.now())
            .returning(PrivateWorkflow))
        if workflow is None:
            exists = await session.scalar(select(PrivateWorkflow.id).where(*owned))
            if exists is None:
                raise HTTPException(404, "워크플로를 찾을 수 없습니다.")
            raise HTTPException(409, "다른 화면에서 먼저 저장했습니다. 목록에서 다시 열어 주세요.")
        result = WorkflowOut.model_validate(workflow)
        await session.commit()
        return result
