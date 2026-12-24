// 답이 나오기까지의 흐름 그래프 (React Flow). 답을 기다리는 동안 지금 칸·지나온 길을 칠하고, 끝난 답에서는 다시 보기로 쓴다.
// 칸은 고정 위치. 서버가 보내는 진행 단계(step 이벤트, 서버 services/run_steps.py)의 stage 로 칸을 정한다.
import {
  Background, Handle, Position, ReactFlow, useNodesState, useReactFlow, type Edge, type Node, type NodeProps,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { useEffect, useMemo, useRef, type RefObject } from 'react'
import type { RunStage, RunStep } from '@/api/types'
import { cn } from '@/lib/utils'

type Spot = 'start' | RunStage
// 칸 크기는 모두 고정한다 (글 줄 수에 따라 키가 달라지면 선이 꺾인다).
// 세 줄(가운데 열 x=175)을 기준으로 열 중심 75·250·425, 줄 사이(36)는 선 꺾임 여유(EDGE_OFFSET×2)보다 넓게 둔다. 채팅 답 아래에 440×300 (그래프 비율) 으로 맞춘다.
const NODE_WIDTH = 150
const NODE_HEIGHT = 56
const TERMINAL_WIDTH = 80
const TERMINAL_HEIGHT = 28
const EDGE_OFFSET = 16
const COLUMN = [0, 175, 350]
const ROW = [64, 156, 248]
const SPOTS: Record<Spot, { label: string; sub?: string; x: number; y: number; terminal?: boolean }> = {
  start: { label: '시작', x: COLUMN[1] + (NODE_WIDTH - TERMINAL_WIDTH) / 2, y: 0, terminal: true },
  plan: { label: '계획', sub: '다음에 할 일 정하기', x: COLUMN[1], y: ROW[0] },
  search: { label: '조회·검색', sub: '문서·메일·데이터 읽기', x: COLUMN[0], y: ROW[1] },
  subagent: { label: '서브에이전트', sub: '맡겨서 처리', x: COLUMN[1], y: ROW[1] },
  tool: { label: '작업 실행', sub: '쓰기·발송', x: COLUMN[2], y: ROW[1] },
  approval: { label: '사람 승인', sub: '승인해야 실행', x: COLUMN[2], y: ROW[2] },
  answer: { label: '답 작성', sub: '최종 답 쓰기', x: COLUMN[1], y: ROW[2] },
  done: { label: '완료', x: COLUMN[1] + (NODE_WIDTH - TERMINAL_WIDTH) / 2, y: ROW[2] + NODE_HEIGHT + 36, terminal: true },
}
// 늘 그리는 길 (점선: 상황에 따라 지나는 길). 실제로 지나간 길은 여기 없어도 더한다 (예: 검색 → 다시 계획)
const BASE_EDGES: [Spot, Spot, boolean?][] = [
  ['start', 'plan'], ['plan', 'search'], ['plan', 'subagent', true], ['plan', 'tool', true], ['tool', 'approval', true],
  ['search', 'answer'], ['subagent', 'answer', true], ['tool', 'answer', true], ['answer', 'done'],
]
const KIND_STAGE: Record<RunStep['kind'], RunStage> = { tool: 'tool', subagent: 'subagent', todo: 'plan', model: 'answer' }

export const stageOf = (s: RunStep): RunStage => s.stage ?? KIND_STAGE[s.kind]

// 단계 → 지나간 칸 순서. 같은 칸이 이어지면 하나로 본다 (검색 두 번 → ×2)
function walk(steps: RunStep[]) {
  const path: Spot[] = ['start']
  const visits: Partial<Record<Spot, number>> = {}
  for (const step of steps) {
    const stage = stageOf(step)
    if (path[path.length - 1] !== stage) path.push(stage)
    if (!step.nested) visits[stage] = (visits[stage] ?? 0) + 1
  }
  return { path, visits }
}

// 한 줄 요약: 처음 지나간 순서대로 한 번씩 (예: 계획 → 조회·검색 → 답 작성 → 완료)
export function summarizeFlow(steps: RunStep[]) {
  const seen = [...new Set(walk(steps).path.filter((s) => s !== 'start'))]
  return seen.map((s) => SPOTS[s].label).join(' → ')
}

type State = 'idle' | 'visited' | 'active' | 'waiting' | 'problem'
type FlowData = { label: string; sub?: string; detail?: string; terminal?: boolean; state: State; visits: number }
type FlowNode = Node<FlowData, 'spot'>

const STATE_CLASS: Record<State, string> = {
  idle: 'border-dashed text-muted-foreground opacity-60',
  visited: 'border-primary/50 bg-primary/5',
  active: 'border-primary bg-primary/10 ring-2 ring-primary/25',
  waiting: 'border-warning bg-warning/10 ring-2 ring-warning/25',
  problem: 'border-destructive bg-destructive/5',
}
const SIDES = [['t', Position.Top], ['b', Position.Bottom], ['l', Position.Left], ['r', Position.Right]] as const

function SpotNode({ data }: NodeProps<FlowNode>) {
  return (
    <div title={data.detail}
      style={data.terminal ? { width: TERMINAL_WIDTH, height: TERMINAL_HEIGHT } : { width: NODE_WIDTH, height: NODE_HEIGHT }}
      className={cn('relative flex flex-col items-center justify-center rounded-lg border bg-card px-2.5 text-center text-[11px] leading-tight',
        data.terminal && 'rounded-full', STATE_CLASS[data.state])}>
      {SIDES.map(([id, position]) => (
        <span key={id}>
          <Handle type="target" id={`${id}-in`} position={position} isConnectable={false} className="!opacity-0" />
          <Handle type="source" id={`${id}-out`} position={position} isConnectable={false} className="!opacity-0" />
        </span>
      ))}
      <div className="max-w-full truncate font-semibold text-strong">{data.label}</div>
      {data.sub && <div className="max-w-full truncate text-[10px] text-muted-foreground">{data.sub}</div>}
      {data.detail && <div className="mt-0.5 max-w-full truncate text-[10px] text-primary">{data.detail}</div>}
      {data.visits > 1 && (
        <span className="absolute -top-2 -right-2 rounded-full bg-primary px-1.5 text-[10px] text-primary-foreground">×{data.visits}</span>
      )}
    </div>
  )
}
const nodeTypes = { spot: SpotNode }

function center(id: Spot) {
  const s = SPOTS[id]
  return { x: s.x + (s.terminal ? TERMINAL_WIDTH : NODE_WIDTH) / 2, y: s.y }
}
function sides(source: Spot, target: Spot): [string, string] {
  const a = center(source), b = center(target)
  if (Math.abs(a.y - b.y) < 20) return b.x > a.x ? ['r', 'l'] : ['l', 'r']
  if (b.y < a.y) return Math.abs(a.x - b.x) < 20 ? ['r', 'r'] : ['t', 'b']
  return ['b', 't']
}

const FIT = { padding: '3%' as const }

// 그래프 칸 크기가 바뀌면(말풍선 폭·창 크기) 다시 맞춘다
function FitOnResize({ box }: { box: RefObject<HTMLDivElement | null> }) {
  const { fitView } = useReactFlow()
  useEffect(() => {
    if (!box.current) return
    const observer = new ResizeObserver(() => { void fitView(FIT) })
    observer.observe(box.current)
    return () => observer.disconnect()
  }, [box, fitView])
  return null
}

export function AgentFlow({ steps, finished = false }: { steps: RunStep[]; finished?: boolean }) {
  const computed = useMemo(() => {
    const { path, visits } = walk(steps)
    const last: Partial<Record<Spot, RunStep>> = {}
    for (const step of steps) last[stageOf(step)] = step
    const current = finished ? null : path[path.length - 1]
    const walked = new Set(path.slice(1).map((id, i) => `${path[i]}->${id}`))
    const lastEdge = path.length > 1 ? `${path[path.length - 2]}->${path[path.length - 1]}` : null

    const nodes: FlowNode[] = (Object.keys(SPOTS) as Spot[]).map((id) => {
      const info = SPOTS[id]
      const step = last[id]
      let state: State = id === 'start' || visits[id] ? 'visited' : 'idle'
      if (step?.status === 'failed') state = 'problem'
      if (id === current && step) state = step.status === 'waiting' ? 'waiting' : step.status === 'failed' ? 'problem' : 'active'
      if (step?.status === 'waiting') state = 'waiting'
      const detail = step && ['search', 'subagent', 'tool', 'approval'].includes(id)
        ? [step.label, step.detail].filter(Boolean).join(' · ') : undefined
      return { id, type: 'spot', position: { x: info.x, y: info.y }, draggable: false, selectable: false,
        data: { label: info.label, sub: info.sub, terminal: info.terminal, detail, state, visits: visits[id] ?? 0 } }
    })

    const pairs = BASE_EDGES.map(([source, target, optional]) => ({ source, target, optional: !!optional }))
    for (const key of walked) {
      const [source, target] = key.split('->') as [Spot, Spot]
      if (!pairs.some((p) => p.source === source && p.target === target)) pairs.push({ source, target, optional: true })
    }
    const edges: Edge[] = pairs.map(({ source, target, optional }) => {
      const id = `${source}->${target}`
      const [from, to] = sides(source, target)
      const on = walked.has(id)
      return { id, source, target, type: 'smoothstep', sourceHandle: `${from}-out`, targetHandle: `${to}-in`,
        pathOptions: { offset: EDGE_OFFSET, borderRadius: 6 },
        animated: id === lastEdge && current !== null,
        style: { stroke: on ? 'var(--primary)' : 'var(--border)', strokeWidth: on ? 2 : 1.25,
          strokeDasharray: !on && optional ? '4 4' : undefined } }
    })
    return { nodes, edges }
  }, [steps, finished])

  // 칸 위치는 그대로, 상태(data)만 바꾼다. React Flow 가 잰 크기(measured)를 지키려고 노드 상태를 이어 쓴다
  const [nodes, setNodes, onNodesChange] = useNodesState<FlowNode>(computed.nodes)
  useEffect(() => {
    setNodes((prev) => prev.map((n) => ({ ...n, data: computed.nodes.find((c) => c.id === n.id)?.data ?? n.data })))
  }, [computed.nodes, setNodes])

  const box = useRef<HTMLDivElement>(null)
  return (
    <div ref={box} role="img" aria-label={`진행 과정: ${summarizeFlow(steps) || '시작'}`}
      className="h-[300px] w-[440px] max-w-full overflow-hidden rounded-xl border bg-card">
      <ReactFlow nodes={nodes} edges={computed.edges} nodeTypes={nodeTypes} onNodesChange={onNodesChange}
        fitView fitViewOptions={FIT} nodesConnectable={false} nodesDraggable={false} elementsSelectable={false}
        panOnDrag={false} zoomOnScroll={false} zoomOnPinch={false} zoomOnDoubleClick={false} panOnScroll={false}
        preventScrolling={false} proOptions={{ hideAttribution: true }}>
        <Background gap={16} size={1} />
        <FitOnResize box={box} />
      </ReactFlow>
    </div>
  )
}

export function FlowLegend() {
  const dot = 'inline-block size-2 rounded-full'
  return (
    <div className="flex flex-wrap gap-3 px-1 text-[10px] text-muted-foreground">
      <span className="flex items-center gap-1"><i className={cn(dot, 'bg-primary')} /> 지금·지나감</span>
      <span className="flex items-center gap-1"><i className={cn(dot, 'bg-warning')} /> 승인 대기</span>
      <span className="flex items-center gap-1"><i className={cn(dot, 'bg-destructive')} /> 막힘·실패</span>
      <span className="flex items-center gap-1"><i className="inline-block w-3 border-t border-dashed border-muted-foreground" /> 상황에 따라</span>
    </div>
  )
}
