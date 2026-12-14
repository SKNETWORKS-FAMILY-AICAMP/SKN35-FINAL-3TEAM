// 워크플로를 위에서 아래로 읽는 단계 목록으로 보여 준다. 캔버스와 같은 그래프(WorkflowGraph)를 다른 모양으로 그릴 뿐이다.
// 순서: 들어오는 선이 없는 칸부터 선을 따라간다 (조건 칸은 '예' 쪽 먼저). 단계 사이에는 앞 단계가 넘겨주는 값을 칩으로 보인다.
import { GitFork, Play, ShieldCheck } from 'lucide-react'
import type { ReactNode } from 'react'
import type { AgentSummary, FieldDef, UserRef, WorkflowGraph, WorkflowNode } from '@/api/types'
import { cn } from '@/lib/utils'
import { OPS } from './inspector'
import type { RunStatus } from './nodes'

const BRANCH_ORDER = { true: 0, undefined: 1, false: 2 } as const
const STATUS: Record<RunStatus, { ring: string; label: string }> = {
  running: { ring: 'ring-2 ring-primary animate-pulse', label: '실행 중' },
  done: { ring: 'ring-2 ring-success', label: '완료' },
  waiting: { ring: 'ring-2 ring-warning', label: '승인 대기' },
  failed: { ring: 'ring-2 ring-destructive', label: '실패' },
  skipped: { ring: 'opacity-40', label: '건너뜀' },
}

// 선을 따라간 순서. 어디에도 이어지지 않은 칸도 뒤에 붙는다.
export function orderSteps(g: WorkflowGraph): WorkflowNode[] {
  const out = (id: string) => g.edges.filter((e) => e.source === id)
    .sort((a, b) => BRANCH_ORDER[`${a.branch}` as keyof typeof BRANCH_ORDER] - BRANCH_ORDER[`${b.branch}` as keyof typeof BRANCH_ORDER])
  const seen = new Set<string>()
  const order: WorkflowNode[] = []
  const visit = (id: string) => {
    if (seen.has(id)) return
    seen.add(id)
    const n = g.nodes.find((x) => x.id === id)
    if (!n) return
    order.push(n)
    out(id).forEach((e) => visit(e.target))
  }
  g.nodes.filter((n) => !g.edges.some((e) => e.target === n.id)).forEach((n) => visit(n.id))
  g.nodes.forEach((n) => visit(n.id))
  return order
}

function Chips({ fields }: { fields: FieldDef[] }) {
  return (
    <div className="ml-[37px] flex flex-wrap items-center gap-1 border-l-2 border-dashed border-border py-2.5 pl-6 text-xs text-muted-foreground">
      {fields.length > 0 && <span className="mr-1">넘겨주는 것</span>}
      {fields.map((f) => <span key={f.key} className="rounded-md bg-card px-2 py-0.5 text-foreground/70">{f.type === 'file' ? '📄 ' : ''}{f.description || f.key}</span>)}
    </div>
  )
}

function Card({ icon, tone, title, selected, status, onClick, children }: {
  icon: ReactNode; tone: string; title: string; selected: boolean; status?: RunStatus; onClick: () => void; children?: ReactNode
}) {
  return (
    <button type="button" onClick={onClick}
      className={cn('flex w-full items-start gap-3.5 rounded-xl border bg-card px-4 py-3.5 text-left transition hover:border-input',
        selected && 'border-primary ring-3 ring-ring/20 hover:border-primary', status && STATUS[status].ring)}>
      <span className={cn('grid size-10 shrink-0 place-items-center rounded-[10px] text-base font-extrabold [&_svg]:size-5', tone)}>{icon}</span>
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-2 text-[15px] font-bold">{title}{status && <span className="text-xs font-medium text-muted-foreground">{STATUS[status].label}</span>}</span>
        {children}
      </span>
    </button>
  )
}

export function StepList({ graph, agents, users, selectedId, status, onSelect }: {
  graph: WorkflowGraph; agents: AgentSummary[]; users: UserRef[]; selectedId: string | null
  status: Record<string, RunStatus>; onSelect: (id: string | null) => void
}) {
  const order = orderSteps(graph)
  const roots = graph.nodes.filter((n) => !graph.edges.some((e) => e.target === n.id))
  const label = (id: string | undefined) => graph.nodes.find((n) => n.id === id)?.data.label ?? '끝'
  const branch = (n: WorkflowNode, b: 'true' | 'false') => label(graph.edges.find((e) => e.source === n.id && e.branch === b)?.target)
  const agentNo = new Map(order.filter((n) => n.type === 'agent').map((n, i) => [n.id, i + 1]))

  return (
    <div>
      <Card icon={<Play />} tone="bg-muted-foreground/50" title="시작할 때 받는 값" selected={selectedId === null} onClick={() => onSelect(null)}>
        <span className="block text-xs text-muted-foreground">{graph.inputs.length ? graph.inputs.map((f) => f.description || f.key).join(', ') : '없음 (눌러서 추가)'}</span>
      </Card>
      <Chips fields={graph.inputs} />
      {order.map((n, i) => (
        <div key={n.id}>
          {n.type === 'agent' && (
            <Card icon={agentNo.get(n.id)} tone="bg-primary/12 text-primary" title={n.data.label} selected={selectedId === n.id} status={status[n.id]} onClick={() => onSelect(n.id)}>
              <span className="mt-0.5 inline-block rounded-md bg-accent px-2 py-0.5 text-xs font-semibold text-accent-foreground">
                {agents.find((a) => a.id === n.data.agent_id)?.name ?? `에이전트 #${n.data.agent_id}`} v{n.data.version_no}
              </span>
              {n.data.task && <span className="mt-1 line-clamp-1 block text-xs text-muted-foreground">{n.data.task}</span>}
            </Card>
          )}
          {n.type === 'approval' && (
            <Card icon={<ShieldCheck />} tone="bg-warning/12 text-warning" title={n.data.label} selected={selectedId === n.id} status={status[n.id]} onClick={() => onSelect(n.id)}>
              <span className="block text-xs text-muted-foreground">
                승인자 · {users.find((u) => u.id === n.data.approver_user_id)?.name ?? '실행한 사람'}{n.data.message && ` · "${n.data.message}"`}
              </span>
            </Card>
          )}
          {n.type === 'condition' && (
            <Card icon={<GitFork />} tone="bg-flow/12 text-flow" title={n.data.label} selected={selectedId === n.id} status={status[n.id]} onClick={() => onSelect(n.id)}>
              <span className="block text-xs text-muted-foreground">
                {n.data.rules.length ? n.data.rules.map((r) => `${r.attr} ${OPS[r.op]} ${String(r.value)}`).join(n.data.match === 'all' ? ' 그리고 ' : ' 또는 ') : '규칙 없음'}
              </span>
              <span className="mt-1.5 flex gap-1.5 text-xs">
                <span className="rounded-lg bg-success/10 px-2 py-0.5 text-success">예 → {branch(n, 'true')}</span>
                <span className="rounded-lg bg-muted px-2 py-0.5 text-muted-foreground">아니오 → {branch(n, 'false')}</span>
              </span>
            </Card>
          )}
          {roots.length > 1 && roots.indexOf(n) > 0 && <p className="mt-1 pl-4 text-xs text-destructive">앞 단계와 이어지지 않았어요</p>}
          {i < order.length - 1 && <Chips fields={n.type === 'agent' ? n.data.outputs : []} />}
        </div>
      ))}
    </div>
  )
}
