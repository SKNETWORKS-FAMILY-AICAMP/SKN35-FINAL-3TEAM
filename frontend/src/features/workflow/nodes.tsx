// 워크플로 캔버스의 칸 세 가지(딥에이전트·승인·조건)와, 저장 모양(WorkflowGraph) ↔ React Flow 모양 바꾸기.
import { Handle, Position, type Edge, type Node, type NodeProps } from '@xyflow/react'
import { Bot, GitFork, ShieldCheck } from 'lucide-react'
import type { ReactNode } from 'react'
import type { AgentNodeData, ApprovalNodeData, ConditionNodeData, StreamEvent, WorkflowEdge, WorkflowGraph, WorkflowNode } from '@/api/types'
import { cn } from '@/lib/utils'

export type RunStatus = Extract<StreamEvent, { type: 'node' }>['status']
type Live = { status?: RunStatus; caption?: string } // 실행 중 표시·화면용 보조 값 (저장하지 않는다)

export type AgentFlowNode = Node<AgentNodeData & Live, 'agent'>
export type ApprovalFlowNode = Node<ApprovalNodeData & Live, 'approval'>
export type ConditionFlowNode = Node<ConditionNodeData & Live, 'condition'>
export type FlowNode = AgentFlowNode | ApprovalFlowNode | ConditionFlowNode

const STATUS_RING: Record<RunStatus, string> = {
  running: 'ring-2 ring-primary animate-pulse',
  done: 'ring-2 ring-success',
  waiting: 'ring-2 ring-warning',
  failed: 'ring-2 ring-destructive',
  skipped: 'opacity-40',
}
const STATUS_LABEL: Record<RunStatus, string> = { running: '실행 중', done: '완료', waiting: '승인 대기', failed: '실패', skipped: '건너뜀' }

function Shell({ icon, kind, title, status, selected, className, children }: {
  icon: ReactNode; kind: string; title: string; status?: RunStatus; selected?: boolean; className?: string; children?: ReactNode
}) {
  return (
    <div className={cn('w-56 rounded-lg border bg-card text-xs shadow-sm', selected && 'border-primary ring-3 ring-ring/20', status && STATUS_RING[status], className)}>
      <div className="flex items-center gap-1.5 border-b px-2.5 py-1.5 text-muted-foreground">
        {icon}<span>{kind}</span>
        {status && <span className="ml-auto font-medium text-foreground">{STATUS_LABEL[status]}</span>}
      </div>
      <div className="space-y-1 px-2.5 py-2">
        <div className="text-sm font-medium">{title}</div>
        {children}
      </div>
    </div>
  )
}

function AgentNode({ data, selected }: NodeProps<AgentFlowNode>) {
  return (
    <>
      <Handle type="target" position={Position.Left} />
      <Shell icon={<Bot className="size-3.5" />} kind="딥에이전트" title={data.label} status={data.status} selected={selected} className="border-t-2 border-t-primary">
        <div className="text-muted-foreground">{data.caption} · v{data.version_no} 고정</div>
        {data.outputs.length > 0 && (
          <div className="flex flex-wrap gap-1">
            {data.outputs.map((o) => <span key={o.key} className="rounded bg-muted px-1.5 py-0.5">{o.type === 'file' ? '📄 ' : ''}{o.key}</span>)}
          </div>
        )}
      </Shell>
      <Handle type="source" position={Position.Right} />
    </>
  )
}

function ApprovalNode({ data, selected }: NodeProps<ApprovalFlowNode>) {
  return (
    <>
      <Handle type="target" position={Position.Left} />
      <Shell icon={<ShieldCheck className="size-3.5" />} kind="승인" title={data.label} status={data.status} selected={selected} className="border-t-2 border-t-warning">
        <div className="text-muted-foreground">승인자: {data.caption}</div>
      </Shell>
      <Handle type="source" position={Position.Right} />
    </>
  )
}

function ConditionNode({ data, selected }: NodeProps<ConditionFlowNode>) {
  return (
    <>
      <Handle type="target" position={Position.Left} />
      <Shell icon={<GitFork className="size-3.5" />} kind="조건" title={data.label} status={data.status} selected={selected} className="border-t-2 border-t-flow">
        {data.rules.map((r, i) => <div key={i} className="font-mono text-muted-foreground">{r.attr} {r.op} {String(r.value)}</div>)}
        {data.rules.length > 1 && <div className="text-muted-foreground">{data.match === 'all' ? '모두 맞으면' : '하나라도 맞으면'} 예</div>}
      </Shell>
      <Handle type="source" id="true" position={Position.Right} style={{ top: '35%' }} />
      <Handle type="source" id="false" position={Position.Right} style={{ top: '75%' }} />
      <span className="absolute -right-6 top-[28%] text-[10px] text-success">예</span>
      <span className="absolute -right-10 top-[68%] text-[10px] text-destructive">아니오</span>
    </>
  )
}

export const nodeTypes = { agent: AgentNode, approval: ApprovalNode, condition: ConditionNode }

const BRANCH_LABEL = { true: '예', false: '아니오' }

export function toFlowEdge(e: WorkflowEdge): Edge {
  return { id: e.id, source: e.source, target: e.target, sourceHandle: e.branch ?? null, label: e.branch && BRANCH_LABEL[e.branch] }
}

export function toFlow(g: WorkflowGraph): { nodes: FlowNode[]; edges: Edge[] } {
  return { nodes: g.nodes.map((n) => ({ ...n, data: { ...n.data } }) as FlowNode), edges: g.edges.map(toFlowEdge) }
}

export function fromFlow(nodes: FlowNode[], edges: Edge[], inputs: WorkflowGraph['inputs']): WorkflowGraph {
  return {
    inputs,
    nodes: nodes.map(({ id, type, position, data }) => {
      const { status: _s, caption: _c, ...rest } = data
      return { id, type, position: { x: Math.round(position.x), y: Math.round(position.y) }, data: rest } as WorkflowNode
    }),
    edges: edges.map((e) => ({
      id: e.id, source: e.source, target: e.target,
      ...(e.sourceHandle === 'true' || e.sourceHandle === 'false' ? { branch: e.sourceHandle } : {}),
    })),
  }
}

// 조건 칸에서 고를 수 있는 값: 실행 입력과 딥에이전트 칸의 구조화 출력 (파일 제외)
export function fieldPaths(nodes: FlowNode[], inputs: WorkflowGraph['inputs']) {
  return [
    ...inputs.filter((f) => f.type !== 'file').map((f) => ({ path: `input.${f.key}`, label: `입력 · ${f.key}` })),
    ...nodes.flatMap((n) => n.type === 'agent'
      ? n.data.outputs.filter((o) => o.type !== 'file').map((o) => ({ path: `${n.id}.${o.key}`, label: `${n.data.label} · ${o.key}` }))
      : []),
  ]
}
