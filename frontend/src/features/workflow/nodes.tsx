// 워크플로 노드 종류 목록(KINDS)과 캔버스 노드 그리기, 저장 모양(WorkflowGraph) ↔ React Flow 모양 바꾸기, 자동 정렬.
// 노드 종류를 더할 때는 types.ts 의 데이터 모양과 여기 KINDS 한 줄, inspector.tsx 의 설정 칸만 손보면 된다.
import { Handle, Position, type Edge, type Node, type NodeProps } from '@xyflow/react'
import {
  Bell, Bot, CircleStop, Clock, GitFork, GitMerge, Play, Repeat, ShieldCheck, Split, SplitSquareHorizontal, StickyNote, Variable, Workflow, Wrench,
  type LucideIcon,
} from 'lucide-react'
import type { FieldDef, StreamEvent, WorkflowEdge, WorkflowGraph, WorkflowNode, WorkflowNodeType } from '@/api/types'
import { translate, useT, type T as TFn } from '@/lib/i18n'
import { cn } from '@/lib/utils'

export type RunStatus = Extract<StreamEvent, { type: 'node' }>['status']
type Names = Record<string, string> // 받을 값의 경로(input.value) → 화면 이름
type Live = { status?: RunStatus; caption?: string; problem?: string; names?: Names; first?: boolean } // 실행 중 표시·이름·고칠 곳·먼저 끝난 갈래로 시작하는지 (화면용. 저장하지 않는다)
type DataOf<T extends WorkflowNodeType> = Extract<WorkflowNode, { type: T }>['data']
export type FlowNode = { [T in WorkflowNodeType]: Node<Extract<DataOf<T> & Live, Record<string, unknown>>, T> }[WorkflowNodeType]
export type Branch = { id?: string; label: string } // 나가는 갈래 (id 가 없으면 하나뿐인 출구)

export const FIELD_TYPES: Record<FieldDef['type'], string> = { string: '글', number: '숫자', boolean: '참/거짓', date: '날짜', list: '목록', file: '공유 파일' }
const { list: _list, ...ASKABLE } = FIELD_TYPES // 목록은 사람이 적지 않는다 (글로 받아 변수 단계에서 목록으로 바꾼다)
export const INPUT_TYPES = { ...ASKABLE, file: '파일' } // 실행할 때는 사람이 파일을 올린다

// 이미 쓴 이름과 겹치지 않는 기본 이름: result, result2, result3 …
export function nextKey(base: string, keys: string[]) {
  if (!keys.includes(base)) return base
  let i = 2
  while (keys.includes(`${base}${i}`)) i++
  return `${base}${i}`
}

export const OPS = { eq: '=', ne: '≠', gt: '>', gte: '≥', lt: '<', lte: '≤', in: '목록에 있음', not_in: '목록에 없음', contains: '포함' } as const

type Kind<T extends WorkflowNodeType> = {
  label: string
  icon: LucideIcon
  tone: string // 아이콘 칸 색
  accent: string // 캔버스 노드 윗선 색
  group: '시작·끝' | '에이전트' | '흐름 제어' | '도구·데이터' | '메모'
  hint: string
  target: boolean // 들어오는 선을 받는지
  branches: (d: DataOf<T> & Live, t: TFn) => Branch[]
  summary: (d: DataOf<T> & Live, t: TFn) => string
  create?: () => DataOf<T> // 팔레트에서 바로 만들 수 있는 것 (에이전트는 고른 에이전트로 만든다)
  outputs?: (d: DataOf<T>) => Output[] // 뒤 노드가 {{노드id.key}} 로 쓸 수 있는 값
}

// 서버가 정한 결과 이름 → 화면 말. 직접 정한 이름은 설명(없으면 이름 그대로)을 보인다
export const OUTPUT_LABEL: Record<string, string> = {
  reply: '답', result: '결과', results: '항목별 결과', count: '개수', outcome: '승인 결과', error: '오류', waited_until: '기다린 시각',
}
type Output = Pick<FieldDef, 'key' | 'type'> & { description?: string }

export const KO: TFn = (ko, vars) => translate('ko', ko, vars) // t 를 안 넘긴 호출은 한국어
const ONE: Branch[] = [{ label: '' }]
const valueText = (value: unknown, t: TFn) => (typeof value === 'boolean' ? t(value ? '참' : '거짓') : String(value))
export const inputNames = (inputs: FieldDef[]): Names => Object.fromEntries(inputs.map((f) => [`input.${f.key}`, f.description || f.key]))
// 목록에 없는 경로의 이름. 받을 값의 코드 이름(value2)은 화면 어디에도 보이지 않으니 '없는 값'이라고 한다
export const pathText = (path: string, t: TFn, names?: Names) => names?.[path] ?? (path.startsWith('input.') ? t('없는 값') : path)
const rule = (attr: string, op: keyof typeof OPS, value: unknown, t: TFn, names?: Names) => `${pathText(attr, t, names)} ${t(OPS[op])} ${valueText(value, t)}`
// 분기 갈래 이름: 받을 값은 화면 이름, 나머지는 값 경로의 마지막 이름만 (예: 금액 ≥ 100)
const caseText = (attr: string, op: keyof typeof OPS, value: unknown, t: TFn, names?: Names) =>
  `${attr ? pathText(attr.startsWith('input.') ? attr : attr.split('.').pop()!, t, names) : '…'} ${t(OPS[op])} ${value === '' ? '…' : valueText(value, t)}`

export const KINDS: { [T in WorkflowNodeType]: Kind<T> } = {
  start: {
    label: '시작', icon: Play, tone: 'bg-success/12 text-success', accent: 'border-t-success', group: '시작·끝', target: false,
    hint: '실행할 때 받을 값과 언제 실행할지(트리거)를 정해요. 워크플로마다 하나예요.',
    branches: () => ONE,
    summary: (d, t) => d.caption ?? t('직접 실행'), // caption = 켠 트리거 이름 (편집기가 넣는다)
  },
  end: {
    label: '종료', icon: CircleStop, tone: 'bg-muted-foreground/15 text-foreground', accent: 'border-t-foreground/40', group: '시작·끝', target: true,
    hint: '워크플로 결과로 내보낼 값을 정해요. 갈래마다 따로 둘 수 있어요.',
    branches: () => [],
    summary: (d, t) => (d.outputs.length ? t('결과 · {keys}', { keys: d.outputs.map((o) => o.key).join(', ') }) : t('결과 없음')),
    create: () => ({ label: '종료', outputs: [] }),
  },
  agent: {
    label: '에이전트', icon: Bot, tone: 'bg-primary/12 text-primary', accent: 'border-t-primary', group: '에이전트', target: true,
    hint: '게시된 딥에이전트를 버전 고정으로 실행해요.',
    branches: () => ONE,
    summary: (d, t) => t('{name} · v{v} 고정', { name: d.caption ?? t('에이전트 #{id}', { id: d.agent_id }), v: d.version_no }),
    outputs: (d) => [{ key: 'reply', type: 'string' }, ...d.outputs], // reply = 에이전트 답 전체 (서버가 늘 넣는다)
  },
  approval: {
    label: '사람 승인', icon: ShieldCheck, tone: 'bg-warning/12 text-warning', accent: 'border-t-warning', group: '흐름 제어', target: true,
    hint: '승인자가 결정할 때까지 멈춰요. 반려 갈래를 잇지 않으면 반려 때 멈춰요.',
    branches: (_d, t) => [{ id: 'approved', label: t('승인', undefined, '상태') }, { id: 'rejected', label: t('반려') }],
    summary: (d, t) => (d.timeout_hours
      ? t('승인자 · {name} · {h}시간 기한', { name: d.caption ?? t('실행한 사람'), h: d.timeout_hours })
      : t('승인자 · {name}', { name: d.caption ?? t('실행한 사람') })),
    create: () => ({ label: '승인', approver_user_id: null, message: '', timeout_hours: null }),
    outputs: () => [{ key: 'outcome', type: 'string' }], // approved · rejected · timeout (서버 approval_node 가 쓰는 값)
  },
  condition: {
    label: '조건 분기', icon: GitFork, tone: 'bg-flow/12 text-flow', accent: 'border-t-flow', group: '흐름 제어', target: true,
    hint: '규칙에 맞으면 IF, 아니면 ELSE 로 가요.',
    branches: () => [{ id: 'true', label: 'IF' }, { id: 'false', label: 'ELSE' }],
    summary: (d, t) => (d.rules.length ? d.rules.map((r) => rule(r.attr, r.op, r.value, t, d.names)).join(d.match === 'all' ? ' AND ' : ' OR ') : t('규칙 없음')),
    create: () => ({ label: '조건', match: 'all', rules: [] }),
  },
  switch: {
    label: '분기', icon: Split, tone: 'bg-flow/12 text-flow', accent: 'border-t-flow', group: '흐름 제어', target: true,
    hint: '조건에 맞으면/아니면, 또는 여러 갈래로 나눠요. 위에서부터 처음 맞는 갈래로 가요.',
    branches: (d, t) => (d.cases.length === 1
      ? [{ id: d.cases[0].id, label: t('맞으면') }, { id: 'default', label: t('아니면') }]
      : [...d.cases.map((c) => ({ id: c.id, label: caseText(c.attr || d.attr, c.op, c.value, t, d.names) })), { id: 'default', label: t('그 외') }]),
    summary: (d, t) => (d.cases.length === 1 ? caseText(d.cases[0].attr || d.attr, d.cases[0].op, d.cases[0].value, t, d.names) : t('{n}갈래로 나누기', { n: d.cases.length + 1 })),
    create: () => ({ label: '분기', attr: '', cases: [{ id: 'c1', attr: '', op: 'eq', value: '' }] }),
  },
  parallel: { // 예전 워크플로에만 있다 (팔레트에는 없다)
    label: '병렬 실행', icon: SplitSquareHorizontal, tone: 'bg-chart-4/15 text-chart-4', accent: 'border-t-chart-4', group: '흐름 제어', target: true,
    hint: '이 단계는 없어도 돼요. 앞 단계에서 여러 단계로 바로 이으면 동시에 실행해요.',
    branches: () => ONE,
    summary: (_d, t) => t('이어진 갈래를 동시에'),
  },
  merge: { // 예전 워크플로에만 있다 (팔레트에는 없다)
    label: '합치기', icon: GitMerge, tone: 'bg-chart-4/15 text-chart-4', accent: 'border-t-chart-4', group: '흐름 제어', target: true,
    hint: '이 단계는 없어도 돼요. 여러 단계를 다음 단계로 바로 이으면 모두 끝난 뒤에 시작해요.',
    branches: () => ONE,
    summary: (d, t) => (d.wait === 'any' ? t('먼저 끝난 갈래로 진행') : t('모든 갈래를 기다림')),
  },
  loop: { // 에이전트 단계에서 '목록 항목마다 반복'을 켠 모양 (팔레트에는 따로 없다)
    label: '에이전트 · 반복', icon: Repeat, tone: 'bg-primary/12 text-primary', accent: 'border-t-primary', group: '에이전트', target: true,
    hint: '목록의 항목마다 에이전트를 실행하고 결과를 목록으로 모아요.',
    branches: () => ONE,
    summary: (d, t) => t('{items} 항목마다 · {name} · {n}개씩', { items: pathText(d.items, t, d.names) || t('목록 없음'), name: d.caption ?? t('에이전트 #{id}', { id: d.agent_id }), n: d.concurrency }),
    outputs: () => [{ key: 'results', type: 'list' }, { key: 'count', type: 'number' }],
  },
  wait: {
    label: '대기', icon: Clock, tone: 'bg-muted-foreground/15 text-muted-foreground', accent: 'border-t-muted-foreground', group: '흐름 제어', target: true,
    hint: '정한 시간만큼, 또는 정한 시각까지 기다려요.',
    branches: () => ONE,
    summary: (d, t) => (d.mode === 'duration' ? t('{n}분 대기', { n: d.minutes }) : t('{until} 까지', { until: d.until || t('시각 없음') })),
    create: () => ({ label: '대기', mode: 'duration', minutes: 60 }),
  },
  tool: {
    label: '도구', icon: Wrench, tone: 'bg-success/12 text-success', accent: 'border-t-success', group: '도구·데이터', target: true,
    hint: '도구 하나를 모델 없이 바로 불러요. 실행 전에 승인이 필요한지는 회사 정책 규칙이 정해요.',
    branches: () => ONE,
    summary: (d, t) => d.caption ?? (d.tool_id || t('도구 없음')),
    create: () => ({ label: '도구', tool_id: '', args: [] }),
    outputs: () => [{ key: 'result', type: 'string' }],
  },
  transform: {
    label: '변수 설정', icon: Variable, tone: 'bg-success/12 text-success', accent: 'border-t-success', group: '도구·데이터', target: true,
    hint: '앞에서 받은 값으로 새 변수를 만들거나 바꿔요.',
    branches: () => ONE,
    summary: (d, t) => (d.assignments.length ? d.assignments.map((a) => a.key).join(', ') : t('변수 없음')),
    create: () => ({ label: '변수 설정', assignments: [] }),
    outputs: (d) => d.assignments,
  },
  subworkflow: {
    label: '하위 워크플로', icon: Workflow, tone: 'bg-chart-4/15 text-chart-4', accent: 'border-t-chart-4', group: '도구·데이터', target: true,
    hint: '게시된 다른 워크플로를 버전 고정으로 불러요.',
    branches: () => ONE,
    summary: (d, t) => (d.workflow_id ? t('{name} · v{v} 고정', { name: d.caption ?? d.workflow_id, v: d.release_no }) : t('워크플로 없음')),
    create: () => ({ label: '하위 워크플로', workflow_id: '', release_no: 0, inputs: [] }),
    outputs: () => [{ key: 'result', type: 'string' }],
  },
  notify: {
    label: '알림', icon: Bell, tone: 'bg-warning/12 text-warning', accent: 'border-t-warning', group: '도구·데이터', target: true,
    hint: '알림함이나 메일로 알려요. 메일은 발송이라 정책에 따라 승인을 받아요.',
    branches: () => ONE,
    summary: (d, t) => t('{channel} · {name}', { channel: d.channel === 'mail' ? t('메일') : t('알림함'), name: d.caption ?? t('실행한 사람') }),
    create: () => ({ label: '알림', channel: 'inbox', to_user_ids: [], title: '', message: '' }),
  },
  note: {
    label: '메모', icon: StickyNote, tone: 'bg-warning/20 text-warning', accent: '', group: '메모', target: false,
    hint: '캔버스에 설명을 남겨요. 실행하지 않아요.',
    branches: () => [],
    summary: (d) => d.text,
    create: () => ({ label: '메모', text: '' }),
  },
}

// 종류마다 다른 함수 모양을 한 줄로 부르기 위한 도우미
type AnyKind = Kind<WorkflowNodeType> & { branches: (d: unknown, t: TFn) => Branch[]; summary: (d: unknown, t: TFn) => string; outputs?: (d: unknown) => Output[] }
export const kindOf = (type: WorkflowNodeType) => KINDS[type] as unknown as AnyKind
export const branchesOf = (n: { type: WorkflowNodeType; data: unknown }, t: TFn = KO) => kindOf(n.type).branches(n.data, t)

const STATUS_RING: Record<RunStatus, string> = {
  running: 'ring-2 ring-primary animate-pulse',
  done: 'ring-2 ring-success',
  waiting: 'ring-2 ring-warning',
  failed: 'ring-2 ring-destructive',
  skipped: 'opacity-40',
}
export const STATUS_LABEL: Record<RunStatus, string> = { running: '실행 중', done: '완료', waiting: '승인 대기', failed: '실패', skipped: '건너뜀' }

// 피그마 시안: 노드·단계·팔레트의 아이콘 칸은 종류마다 진한 타일 색 + 흰 아이콘
// 종류마다 다른 색 (반복은 에이전트 단계의 한 모양, 조건 분기는 분기의 예전 모양이라 같은 색)
export const TILE: Record<WorkflowNodeType, string> = {
  start: 'bg-tile-cyan', end: 'bg-tile-slate', agent: 'bg-tile-violet', loop: 'bg-tile-violet',
  approval: 'bg-tile-yellow', condition: 'bg-tile-pink', switch: 'bg-tile-pink', parallel: 'bg-tile-blue', merge: 'bg-tile-blue',
  wait: 'bg-tile-stone', tool: 'bg-tile-green', transform: 'bg-tile-teal', subworkflow: 'bg-tile-indigo', notify: 'bg-tile-orange', note: 'bg-tile-yellow',
}
const HANDLE = 'size-2! border-muted-foreground! bg-card!'

function FlowNodeView({ type, data, selected }: NodeProps<FlowNode>) {
  const t = useT()
  const k = kindOf(type)
  const Icon = k.icon
  if (type === 'note') {
    return (
      <div className={cn('w-56 rounded-xl border border-warning/40 bg-warning/10 p-3 text-xs whitespace-pre-wrap text-foreground/80 shadow-sm', selected && 'ring-3 ring-warning/30')}>
        {(data as { text: string }).text || t('메모를 적어 주세요')}
      </div>
    )
  }
  const branches = k.branches(data, t)
  const many = branches.length > 1
  return (
    <>
      {k.target && <Handle type="target" position={Position.Left} className={HANDLE} />}
      <div className={cn('w-[200px] overflow-hidden rounded-xl border bg-card text-xs shadow-sm', data.problem && 'border-destructive/60',
        selected && 'border-2 border-primary ring-3 ring-ring/20', selected && data.problem && 'border-destructive ring-destructive/20', data.status && STATUS_RING[data.status])}>
        <div aria-hidden className={cn('h-1', TILE[type])} />
        <div className="flex items-center gap-2.5 px-3 py-2.5">
          <span className={cn('grid size-7 shrink-0 place-items-center rounded-lg text-white [&_svg]:size-4', TILE[type])}><Icon /></span>
          <span className="grid min-w-0 flex-1 leading-tight">
            <span className="flex items-center gap-1 text-[11px] tracking-wide text-muted-foreground">
              {t(k.label, undefined, '노드')}{data.status && <b className="ml-auto font-medium text-foreground">{t(STATUS_LABEL[data.status])}</b>}
            </span>
            <span className="truncate text-sm font-medium text-foreground">{data.label}</span>
          </span>
        </div>
        <div className="line-clamp-2 border-t bg-surface-2 px-3 py-2 text-muted-foreground">{k.summary(data, t)}</div>
        {data.first && type !== 'merge' && <div className="border-t px-3 py-1.5 text-[11px] text-muted-foreground">{t('먼저 끝난 갈래로 바로')}</div>}
        {data.problem && <div className="border-t border-destructive/30 bg-destructive/10 px-3 py-1.5 text-[11px] text-destructive">{data.problem}</div>}
        {many && (
          <div className="border-t py-1">
            {branches.map((b) => (
              <div key={b.id} className="relative truncate pr-3 text-right text-[11px] leading-6 text-muted-foreground">
                {b.label}
                <Handle id={b.id} type="source" position={Position.Right} className={HANDLE} />
              </div>
            ))}
          </div>
        )}
      </div>
      {branches.length === 1 && <Handle type="source" position={Position.Right} className={HANDLE} />}
    </>
  )
}

export const nodeTypes = Object.fromEntries(Object.keys(KINDS).map((t) => [t, FlowNodeView]))

// ── 저장 모양 ↔ React Flow 모양 ──

export function toFlowEdge(e: WorkflowEdge): Edge {
  return { id: e.id, source: e.source, target: e.target, sourceHandle: e.branch ?? null }
}

export const START_ID = 'start'

// 시작 노드가 없는 그래프(예전 그래프·AI 초안)에는 시작 노드를 붙이고 첫 노드들과 잇는다
export function withStart(g: WorkflowGraph): WorkflowGraph {
  if (g.nodes.some((n) => n.type === 'start')) return g
  const flowNodes = g.nodes.filter((n) => n.type !== 'note')
  const roots = flowNodes.filter((n) => !g.edges.some((e) => e.target === n.id))
  const x = Math.min(...flowNodes.map((n) => n.position.x), 320) - 300
  const y = roots[0]?.position.y ?? 120
  return {
    ...g,
    nodes: [{ id: START_ID, type: 'start', position: { x, y }, data: { label: '시작', trigger: { type: 'manual' } } }, ...g.nodes],
    edges: [...roots.map((r) => ({ id: `e-start-${r.id}`, source: START_ID, target: r.id })), ...g.edges],
  }
}

export function toFlow(g: WorkflowGraph): { nodes: FlowNode[]; edges: Edge[] } {
  const full = withStart(g)
  // 갈래가 여럿인 노드에서 갈래 없이 나간 선(예전 그래프)은 첫 갈래로 본다
  const first = (source: string) => {
    const n = full.nodes.find((x) => x.id === source)
    const b = n ? branchesOf(n) : []
    return b.length > 1 ? b[0].id : undefined
  }
  return {
    nodes: full.nodes.map((n) => ({ ...n, data: { ...n.data }, deletable: n.type !== 'start', ...(n.type === 'note' ? { zIndex: -1 } : {}) }) as FlowNode),
    edges: full.edges.map((e) => toFlowEdge({ ...e, branch: e.branch ?? first(e.source) })),
  }
}

export function fromFlow(nodes: FlowNode[], edges: Edge[], inputs: WorkflowGraph['inputs']): WorkflowGraph {
  return {
    inputs,
    nodes: nodes.map(({ id, type, position, data }) => {
      const { status: _s, caption: _c, problem: _p, names: _n, first: _f, ...rest } = data
      return { id, type, position: { x: Math.round(position.x), y: Math.round(position.y) }, data: rest } as WorkflowNode
    }),
    edges: edges.map((e) => ({ id: e.id, source: e.source, target: e.target, ...(e.sourceHandle ? { branch: e.sourceHandle } : {}) })),
  }
}

type Line = Pick<Edge, 'source' | 'target'>

// 이미 지나온 노드로 되돌아가는 선(반려 → 다시 작성)을 뺀 나머지
export function forwardEdges<E extends Line>(edges: E[], start: string): E[] {
  const back = new Set<E>()
  const seen = new Set<string>()
  const visit = (id: string, path: Set<string>) => {
    seen.add(id)
    edges.filter((e) => e.source === id).forEach((e) => {
      if (path.has(e.target)) back.add(e)
      else if (!seen.has(e.target)) visit(e.target, new Set(path).add(e.target))
    })
  }
  visit(start, new Set([start]))
  return edges.filter((e) => !back.has(e))
}

// 선이 둘 이상 모이는 노드 → 그 앞 노드들. 앞이 모두 끝나면 시작한다 (서버 EditorGraph.joins 와 같은 규칙)
export function joinsOf(edges: Line[], start: string): Map<string, string[]> {
  const before = new Map<string, Set<string>>()
  forwardEdges(edges, start).forEach((e) => before.set(e.target, (before.get(e.target) ?? new Set()).add(e.source)))
  return new Map([...before].filter(([, sources]) => sources.size > 1).map(([id, sources]) => [id, [...sources]]))
}

// 이 노드보다 앞에 있는(선을 거슬러 닿는) 노드들
export function upstreamOf(id: string, edges: Line[]): Set<string> {
  const seen = new Set<string>()
  const walk = (t: string) => edges.filter((e) => e.target === t && !seen.has(e.source)).forEach((e) => { seen.add(e.source); walk(e.source) })
  walk(id)
  return seen
}

// 노드에서 {{…}} 로 쓸 수 있는 값: 실행 입력과 앞 노드 출력
// seen: 지난 실행에서 본 단계별 결과 값. 그 안쪽 칸(예: 도구 result.date)도 고를 수 있게 펼친다
export function fieldPaths(nodes: FlowNode[], inputs: WorkflowGraph['inputs'], t: TFn = KO, seen: Record<string, unknown> = {}): { path: string; label: string; type: FieldDef['type'] }[] {
  // 도구 결과 안쪽(result.date)은 앞 이름만 화면 말로 바꾼다
  const nameOf = (key: string) => key.split('.').map((k, i) => (i === 0 && OUTPUT_LABEL[k] ? t(OUTPUT_LABEL[k]) : k)).join(' · ')
  return [
    ...inputs.filter((f) => f.key).map((f) => ({ path: `input.${f.key}`, label: t('입력 · {key}', { key: f.description || f.key }), type: f.type })),
    ...nodes.flatMap((n) => {
      const declared = (kindOf(n.type).outputs?.(n.data) ?? []).filter((f) => f.key)
        .map((f) => ({ path: `${n.id}.${f.key}`, label: `${n.data.label} · ${f.description || nameOf(f.key)}`, type: f.type }))
      const known = new Set(declared.map((f) => f.path))
      const inner = innerKeys(seen[n.id]).filter((k) => !known.has(`${n.id}.${k.key}`))
        .map((k) => ({ path: `${n.id}.${k.key}`, label: `${n.data.label} · ${nameOf(k.key)}`, type: k.type }))
      return [...declared, ...inner]
    }),
  ]
}

const MAX_DEPTH = 3
function innerKeys(value: unknown, base = '', depth = 0): { key: string; type: FieldDef['type'] }[] {
  if (depth >= MAX_DEPTH || !value || typeof value !== 'object' || Array.isArray(value)) return []
  return Object.entries(value).flatMap(([k, v]) => {
    const key = base ? `${base}.${k}` : k
    const type: FieldDef['type'] = typeof v === 'number' ? 'number' : typeof v === 'boolean' ? 'boolean' : Array.isArray(v) ? 'list' : 'string'
    return [{ key, type }, ...innerKeys(v, key, depth + 1)]
  })
}

// ── 자동 정렬: 시작에서 가장 먼 거리로 열을 나누고, 열 안에서는 위에서부터 ──
const GAP = { x: 300, y: 150 }

export function autoLayout(nodes: FlowNode[], edges: Edge[]): FlowNode[] {
  const flow = nodes.filter((n) => n.type !== 'note')
  const level = new Map<string, number>()
  const roots = flow.filter((n) => !edges.some((e) => e.target === n.id))
  const visit = (id: string, depth: number, path: Set<string>) => {
    if (path.has(id) || (level.get(id) ?? -1) >= depth) return // 되돌아가는 선(반복)은 무시
    level.set(id, depth)
    const next = new Set(path).add(id)
    edges.filter((e) => e.source === id).forEach((e) => visit(e.target, depth + 1, next))
  }
  roots.forEach((r) => visit(r.id, 0, new Set()))
  flow.forEach((n) => !level.has(n.id) && level.set(n.id, 0))
  const rows = new Map<number, string[]>()
  flow.forEach((n) => rows.set(level.get(n.id)!, [...(rows.get(level.get(n.id)!) ?? []), n.id]))
  const tallest = Math.max(...[...rows.values()].map((r) => r.length))
  return nodes.map((n) => {
    if (n.type === 'note') return n
    const col = level.get(n.id)!
    const row = rows.get(col)!
    const i = row.indexOf(n.id)
    return { ...n, position: { x: 40 + col * GAP.x, y: 40 + (i + (tallest - row.length) / 2) * GAP.y } }
  })
}
