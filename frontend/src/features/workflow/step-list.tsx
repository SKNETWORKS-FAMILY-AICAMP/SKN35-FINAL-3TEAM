// 워크플로를 위에서 아래로 읽는 단계 목록으로 보여 준다. 캔버스와 같은 그래프(WorkflowGraph)를 다른 모양으로 그릴 뿐이다.
// 순서: 시작 노드부터 선을 따라간다 (갈래가 여럿이면 노드에 적힌 갈래 순서대로). 메모는 빼고, 단계 사이에는 앞 단계가 넘겨주는 값을 칩으로 보인다.
import type { FieldDef, WorkflowGraph, WorkflowNode } from '@/api/types'
import { useT } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { branchesOf, forwardEdges, inputNames, joinsOf, kindOf, START_ID, STATUS_LABEL, TILE, type RunStatus } from './nodes'

const STATUS_RING: Record<RunStatus, string> = {
  running: 'ring-2 ring-primary animate-pulse',
  done: 'ring-2 ring-success',
  waiting: 'ring-2 ring-warning',
  failed: 'ring-2 ring-destructive',
  skipped: 'opacity-40',
}

// 선을 따라간 순서. 선이 모이는 노드는 앞 노드가 모두 나온 뒤에 나온다. 어디에도 이어지지 않은 노드도 뒤에 붙는다.
export function orderSteps(g: WorkflowGraph): WorkflowNode[] {
  const nodes = g.nodes.filter((n) => n.type !== 'note')
  const rank = (n: WorkflowNode, branch?: string) => branchesOf(n).findIndex((b) => (b.id ?? undefined) === branch)
  const seen = new Set<string>()
  const order: WorkflowNode[] = []
  const forward = forwardEdges(g.edges, nodes.find((n) => n.type === 'start')?.id ?? START_ID)
  const visit = (id: string, force = false) => {
    if (seen.has(id) || (!force && forward.some((e) => e.target === id && !seen.has(e.source)))) return
    seen.add(id)
    const n = nodes.find((x) => x.id === id)
    if (!n) return
    order.push(n)
    g.edges.filter((e) => e.source === id).sort((a, b) => rank(n, a.branch) - rank(n, b.branch)).forEach((e) => visit(e.target))
  }
  nodes.filter((n) => n.type === 'start').forEach((n) => visit(n.id))
  nodes.filter((n) => !g.edges.some((e) => e.target === n.id)).forEach((n) => visit(n.id))
  nodes.forEach((n) => visit(n.id, true))
  return order
}

type Chip = Pick<FieldDef, 'key' | 'type'> & { description?: string }

function Chips({ fields }: { fields: Chip[] }) {
  const t = useT()
  return (
    <div className="ml-[37px] flex flex-wrap items-center gap-1 border-l-2 border-dashed border-border py-2.5 pl-6 text-xs text-muted-foreground">
      {fields.length > 0 && <span className="mr-1">{t('넘겨주는 것')}</span>}
      {fields.map((f) => <span key={f.key} className="rounded-md bg-card px-2 py-0.5 text-foreground/70">{f.type === 'file' ? '📄 ' : ''}{f.description || f.key}</span>)}
    </div>
  )
}

export function StepList({ graph, captions, selectedId, status, onSelect }: {
  graph: WorkflowGraph; captions: Record<string, string | undefined>; selectedId: string | null
  status: Record<string, RunStatus>; onSelect: (id: string | null) => void
}) {
  const t = useT()
  const order = orderSteps(graph)
  const names = inputNames(graph.inputs)
  const label = (id: string | undefined) => graph.nodes.find((n) => n.id === id)?.data.label ?? t('여기서 끝')
  const targets = (n: WorkflowNode, b?: string) => graph.edges.filter((e) => e.source === n.id && (e.branch ?? undefined) === b).map((e) => label(e.target))
  const joins = joinsOf(graph.edges, graph.nodes.find((n) => n.type === 'start')?.id ?? START_ID)
  const agentNo = new Map(order.filter((n) => n.type === 'agent').map((n, i) => [n.id, i + 1]))

  return (
    <div>
      {order.map((n, i) => {
        const k = kindOf(n.type)
        const Icon = k.icon
        const data = { ...n.data, caption: captions[n.id], names }
        const branches = branchesOf({ type: n.type, data }, t)
        const s = status[n.id]
        const orphan = n.type !== 'start' && !graph.edges.some((e) => e.target === n.id)
        const passes: Chip[] = n.type === 'start' ? graph.inputs : (k.outputs?.(n.data) ?? [])
        return (
          <div key={n.id}>
            <button type="button" onClick={() => onSelect(n.id)}
              className={cn('flex w-full items-start gap-3.5 rounded-xl border bg-card px-4 py-3.5 text-left shadow-xs transition hover:border-input',
                selectedId === n.id && 'border-primary ring-3 ring-ring/20 hover:border-primary', s && STATUS_RING[s])}>
              <span className={cn('grid size-9 shrink-0 place-items-center rounded-lg text-sm font-bold text-white [&_svg]:size-[18px]', TILE[n.type])}>
                {n.type === 'agent' ? agentNo.get(n.id) : <Icon />}
              </span>
              <span className="min-w-0 flex-1">
                <span className="flex items-center gap-2 text-[15px] font-medium">
                  {n.data.label}
                  <span className="text-xs font-medium text-muted-foreground">{s ? t(STATUS_LABEL[s]) : t(k.label, undefined, '노드')}</span>
                </span>
                <span className="mt-0.5 line-clamp-1 block text-xs text-muted-foreground">
                  {k.summary(data, t)}
                  {n.type === 'start' && ` · ${t('입력 {list}', { list: graph.inputs.length ? graph.inputs.map((f) => f.description || f.key).join(', ') : t('없음') })}`}
                </span>
                {joins.has(n.id) && (
                  <span className="mt-0.5 block text-xs text-muted-foreground">
                    {t(n.data.wait === 'any' ? '{list} 중 먼저 끝난 쪽에서 바로 시작' : '실행된 앞 단계가 모두 끝나면 시작 · {list}', { list: joins.get(n.id)!.map(label).join(', ') })}
                  </span>
                )}
                {branches.length === 1 && targets(n, branches[0].id).length > 1 && (
                  <span className="mt-1.5 flex text-xs"><span className="rounded-lg bg-accent px-2 py-0.5 text-accent-foreground">{t('동시에')} → {targets(n, branches[0].id).join(' + ')}</span></span>
                )}
                {branches.length > 1 && (
                  <span className="mt-1.5 flex flex-wrap gap-1.5 text-xs">
                    {branches.map((b, j) => (
                      <span key={b.id} className={cn('rounded-lg px-2 py-0.5', j === 0 ? 'bg-success/10 text-success' : 'bg-muted text-muted-foreground')}>
                        {b.label} → {targets(n, b.id).join(' + ') || label(undefined)}
                      </span>
                    ))}
                  </span>
                )}
              </span>
            </button>
            {orphan && <p className="mt-1 pl-4 text-xs text-destructive">{t('앞 단계와 이어지지 않았어요')}</p>}
            {i < order.length - 1 && <Chips fields={passes} />}
          </div>
        )
      })}
    </div>
  )
}
