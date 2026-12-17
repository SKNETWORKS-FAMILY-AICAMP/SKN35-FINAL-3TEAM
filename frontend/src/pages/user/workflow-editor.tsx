// 워크플로 편집기. 같은 그래프를 두 가지로 본다.
// - 단계 목록(기본): 위에서 아래로 읽고, 고른 단계 뒤에 새 단계를 끼워 넣는다.
// - 캔버스: 왼쪽 노드 목록을 끌어다 놓고 선으로 잇는다 (분기가 많을 때). 실행 취소·복사·복제·자동 정렬·오른쪽 클릭 메뉴.
// 오른쪽은 고른 노드 설정과 실행 진행.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  addEdge, Background, BackgroundVariant, Controls, MiniMap, Panel, ReactFlow, ReactFlowProvider, useEdgesState, useNodesState, useReactFlow,
  type Connection, type Edge,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { Bot, CalendarClock, FlaskConical, LayoutGrid, ListOrdered, Network, Play, Redo2, Sparkles, Square, Trash2, Undo2, X } from 'lucide-react'
import { useEffect, useRef, useState, type DragEvent } from 'react'
import { useNavigate, useParams, useSearchParams } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { workflowApi } from '@/api/workflow-extra'
import { useCan, useCatalog } from '@/api/hooks'
import { LoadError, QueryStatus } from '@/components/layout'
import { useCrumb } from '@/components/shell'
import type { Approval, FieldDef, StreamEvent, WorkflowDetail, WorkflowGraph, WorkflowNodeType, XY } from '@/api/types'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { ApprovalCard } from '@/features/approvals/approval-card'
import { Inspector } from '@/features/workflow/inspector'
import { RunHistory } from '@/features/workflow/run-history'
import { toScalars } from '@/features/workflow/run-input-values'
import { RunInputFields } from '@/features/workflow/run-inputs'
import { TriggerSettings } from '@/features/workflow/triggers'
import { Checkbox } from '@/components/ui/checkbox'
import {
  autoLayout, branchesOf, fieldPaths, fromFlow, KINDS, kindOf, nodeTypes, START_ID, TILE, toFlow, toFlowEdge, upstreamOf, type FlowNode, type RunStatus,
} from '@/features/workflow/nodes'
import { orderSteps, StepList } from '@/features/workflow/step-list'
import { useT } from '@/lib/i18n'
import { cn, errorMessage } from '@/lib/utils'
import { useThreadEvents } from '@/providers/stream'
import { DraftModelSelect } from '@/features/agents/nl-edit'

const DND_TYPE = 'application/x-workflow-node'
type AgentRef = { agent_id: number; version_no: number; label: string }
type Palette = { type: WorkflowNodeType; agent?: AgentRef } // 에이전트·반복은 고른 에이전트로 만든다
type Snap = { nodes: FlowNode[]; edges: Edge[]; inputs: FieldDef[] }
type Clip = { nodes: FlowNode[]; edges: Edge[] }

const RUN_LABEL: Record<string, string> = { running: '실행 중', waiting: '승인 대기', completed: '완료', failed: '실패', cancelled: '중단' }
const STEP_GAP = { x: 300, y: 130 } // 단계 목록에서 끼워 넣은 노드를 캔버스에 놓을 때 앞 노드와의 간격 (자리가 차 있으면 아래로)
const HISTORY_MAX = 100 // 실행 취소로 되돌릴 수 있는 횟수
const MERGE_MS = 1000 // 같은 칸을 이어서 고치면 실행 취소 한 번으로 묶는다
const PASTE_OFFSET = 40 // 붙여넣기·복제한 노드를 원래 자리에서 비켜 놓는 거리
const FIT_VIEW = { padding: 0.2, maxZoom: 1 } // 화면 맞춤은 100% 보다 크게 키우지 않는다 (노드가 한두 개일 때 거대하게 보이지 않게)
const MIN_ZOOM = 0.2 // 노드가 많은 워크플로도 한 화면에 다 보이게 (React Flow 기본은 0.5)
const GROUPS = ['에이전트', '흐름 제어', '도구·데이터', '시작·끝', '메모'] as const
// 팔레트·노드 추가에 보일 종류 (시작은 하나뿐이라 빼고, 에이전트는 에이전트마다 따로 보인다)
const ADDABLE = (Object.keys(KINDS) as WorkflowNodeType[]).filter((t) => t !== 'start' && t !== 'agent')

const newEdgeId = () => `e${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`
// 노드 id 는 템플릿에 {{n3.key}} 로 쓰니 짧은 차례 번호로 만든다
function nextIds(existing: string[], count: number) {
  let max = Math.max(0, ...existing.map((id) => Number(/^n(\d+)$/.exec(id)?.[1] ?? 0)))
  return Array.from({ length: count }, () => `n${++max}`)
}

function makeData(p: Palette): FlowNode['data'] | null {
  if (p.type === 'agent' || p.type === 'loop') {
    if (!p.agent) return null
    const ref = { agent_id: p.agent.agent_id, version_no: p.agent.version_no, task: '', outputs: [] }
    return p.type === 'agent' ? { label: p.agent.label, ...ref } : { label: '반복', items: '', concurrency: 1, ...ref, task: '{{item}}' }
  }
  return kindOf(p.type).create?.() ?? null
}

function PaletteItem({ item, children }: { item: Palette; children: React.ReactNode }) {
  const t = useT()
  const k = kindOf(item.type)
  return (
    <div
      draggable
      onDragStart={(e) => { e.dataTransfer.setData(DND_TYPE, JSON.stringify(item)); e.dataTransfer.effectAllowed = 'move' }}
      title={t(k.hint)}
      className="flex h-9 cursor-grab items-center gap-2.5 rounded-lg border bg-card px-2.5 text-[13px] hover:border-input hover:bg-surface-2"
    >
      <span className={cn('grid size-6 shrink-0 place-items-center rounded-md text-white [&_svg]:size-3.5', TILE[item.type])}><k.icon /></span>
      <span className="truncate">{children}</span>
    </div>
  )
}

function MenuItem({ onClick, disabled, shortcut, children }: { onClick: () => void; disabled?: boolean; shortcut?: string; children: React.ReactNode }) {
  return (
    <button type="button" disabled={disabled} onClick={onClick}
      className="flex w-full items-center gap-6 rounded-sm px-2 py-1.5 text-left hover:bg-muted disabled:pointer-events-none disabled:opacity-40">
      <span className="flex-1">{children}</span>{shortcut && <span className="text-xs text-muted-foreground">{shortcut}</span>}
    </button>
  )
}

function Editor({ workflow }: { workflow: WorkflowDetail }) {
  const t = useT()
  const qc = useQueryClient()
  const navigate = useNavigate()
  const { can } = useCan()
  const editable = can('workflows.edit')
  const flow = useReactFlow()
  const [initial] = useState(() => toFlow(workflow.draft_graph)) // 처음 한 번만 (이후는 화면 상태가 원본)
  const [nodes, setNodes, onNodesChange] = useNodesState<FlowNode>(initial.nodes)
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>(initial.edges)
  const [inputs, setInputs] = useState<FieldDef[]>(workflow.draft_graph.inputs)
  const [name, setName] = useState(workflow.name)
  const [dirty, setDirty] = useState(false)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [dialog, setDialog] = useState<'draft' | 'publish' | 'run' | 'test' | 'triggers' | null>(null)
  const [text, setText] = useState('')
  const [runInputs, setRunInputs] = useState<Record<string, string>>({})
  const [testOne, setTestOne] = useState(false) // 시험 실행: 고른 단계 하나만
  const [tab, setTab] = useState('settings')
  // 보기(단계 목록/캔버스)는 주소 ?view= 에 둔다. 새로 만들면 캔버스로 열린다
  const [params, setParams] = useSearchParams()
  const view: 'list' | 'canvas' = params.get('view') === 'canvas' ? 'canvas' : 'list'
  const setView = (v: typeof view) => setParams((p) => { p.set('view', v); return p }, { replace: true })
  const [draftModel, setDraftModel] = useState<string>()
  const catalog = useCatalog().data
  const [run, setRun] = useState<{ threadId: string; test: boolean; status: string; nodes: Record<string, RunStatus>; approvals: Approval[]; log: string[] } | null>(null)
  const [hist, setHist] = useState<{ past: Snap[]; future: Snap[] }>({ past: [], future: [] })
  const lastEdit = useRef<{ key: string; at: number } | null>(null)
  const [clip, setClip] = useState<Clip & { pasted: number }>({ nodes: [], edges: [], pasted: 0 })
  const [menu, setMenu] = useState<{ x: number; y: number; nodeId?: string; at: XY } | null>(null)
  const canvasRef = useRef<HTMLDivElement>(null)

  const agents = useQuery({ queryKey: ['agents', 'usable'], queryFn: () => api.agents.usable() }).data ?? []
  const users = useQuery({ queryKey: ['users', ''], queryFn: () => api.users('') }).data ?? []
  const workflows = useQuery({ queryKey: ['workflows'], queryFn: api.workflows.list }).data ?? []
  const callable = workflows.filter((w) => w.id !== workflow.id && w.latest_release_no)
  const firstAgent: AgentRef | undefined = agents[0] && { agent_id: agents[0].id, version_no: agents[0].latest_version_no!, label: agents[0].name }

  const graph = (): WorkflowGraph => fromFlow(nodes, edges, inputs)

  // ── 실행 취소·다시 실행: 바꾸기 직전 모습을 쌓아 둔다. key 가 같은 연속 입력(글자 치기)은 하나로 묶는다 ──
  const remember = (key?: string) => {
    setDirty(true)
    const now = Date.now()
    if (key && lastEdit.current?.key === key && now - lastEdit.current.at < MERGE_MS) { lastEdit.current.at = now; return }
    lastEdit.current = key ? { key, at: now } : null
    setHist((h) => ({ past: [...h.past.slice(-(HISTORY_MAX - 1)), { nodes, edges, inputs }], future: [] }))
  }
  const restore = (s: Snap) => {
    setNodes(s.nodes)
    setEdges(s.edges)
    setInputs(s.inputs)
    if (!s.nodes.some((n) => n.id === selectedId)) setSelectedId(null)
    lastEdit.current = null
    setDirty(true)
  }
  const undo = () => {
    const prev = hist.past.at(-1)
    if (!prev) return
    setHist({ past: hist.past.slice(0, -1), future: [{ nodes, edges, inputs }, ...hist.future] })
    restore(prev)
  }
  const redo = () => {
    const next = hist.future[0]
    if (!next) return
    setHist({ past: [...hist.past, { nodes, edges, inputs }], future: hist.future.slice(1) })
    restore(next)
  }

  // 화면용 보조 값(에이전트·승인자·도구·받는 사람 이름과 실행 상태)을 노드에 얹는다
  const captionOf = (n: FlowNode): string | undefined => {
    switch (n.type) {
      case 'agent': case 'loop': return agents.find((a) => a.id === n.data.agent_id)?.name
      case 'approval': return users.find((u) => u.id === n.data.approver_user_id)?.name
      case 'tool': return catalog?.tools.find((t) => t.id === n.data.tool_id)?.display_name
      case 'subworkflow': return workflows.find((w) => w.id === n.data.workflow_id)?.name
      case 'notify': return n.data.to_user_ids.map((id) => users.find((u) => u.id === id)?.name ?? id).join(', ') || undefined
    }
  }
  const captions = Object.fromEntries(nodes.map((n) => [n.id, captionOf(n)]))
  const shown = nodes.map((n) => ({ ...n, data: { ...n.data, caption: captions[n.id], status: run?.nodes[n.id] } }) as FlowNode)
  const selected = nodes.find((n) => n.id === selectedId) ?? null
  const upstream = selected ? upstreamOf(selected.id, edges) : new Set<string>()
  const vars = fieldPaths(nodes.filter((n) => upstream.has(n.id)), inputs, t)

  const onConnect = (c: Connection) => {
    remember()
    setEdges((es) => addEdge(toFlowEdge({ id: newEdgeId(), source: c.source, target: c.target, branch: c.sourceHandle ?? undefined }), es))
  }
  const addNodes = (added: FlowNode[], addedEdges: Edge[] = []) => {
    setNodes((ns) => [...ns.map((n) => ({ ...n, selected: false })), ...added.map((n) => ({ ...n, selected: true }))])
    setEdges((es) => [...es.map((e) => ({ ...e, selected: false })), ...addedEdges])
    setSelectedId(added[0]?.id ?? null)
  }

  // 단계 목록: 고른 단계(없으면 맨 끝) 뒤에 끼워 넣는다. 앞 단계의 다음 선은 새 단계 뒤로 옮긴다. 종료 노드를 골랐으면 그 앞에 넣는다.
  const insertStep = (p: Palette) => {
    const data = makeData(p)
    if (!data) return
    const order = orderSteps(graph())
    const anchor = nodes.find((n) => n.id === selectedId) ?? nodes.find((n) => n.id === order.at(-1)?.id)
    const [id] = nextIds(nodes.map((n) => n.id), 1)
    const before = !!anchor && !branchesOf(anchor).length
    const pos = anchor ? { x: anchor.position.x + (before ? 0 : STEP_GAP.x), y: anchor.position.y } : { x: 40, y: 120 }
    if (!before) while (nodes.some((n) => Math.abs(n.position.x - pos.x) < STEP_GAP.x * 0.8 && Math.abs(n.position.y - pos.y) < STEP_GAP.y)) pos.y += STEP_GAP.y
    const node = { id, type: p.type, position: pos, data } as FlowNode
    const exit = branchesOf(node)[0]
    remember()
    if (before) {
      setNodes((ns) => ns.map((n) => (n.id === anchor.id ? { ...n, position: { x: n.position.x + STEP_GAP.x, y: n.position.y } } : n)))
      setEdges((es) => es.map((e) => (e.target === anchor.id ? { ...e, target: id } : e)))
      addNodes([node], exit ? [toFlowEdge({ id: newEdgeId(), source: id, target: anchor.id, branch: exit.id })] : [])
      return
    }
    const branch = anchor && branchesOf(anchor)[0].id
    if (anchor && exit) setEdges((es) => es.map((e) => (e.source === anchor.id && (e.sourceHandle ?? undefined) === branch
      ? toFlowEdge({ id: e.id, source: id, target: e.target, branch: exit.id }) : e)))
    addNodes([node], anchor ? [toFlowEdge({ id: newEdgeId(), source: anchor.id, target: id, branch })] : [])
  }
  // 노드 하나를 지우면 앞 노드와 뒤 노드(첫 갈래)를 바로 잇는다 (단계 목록이 끊기지 않게)
  const deleteNode = (id: string) => {
    const n = nodes.find((x) => x.id === id)
    if (!n || n.type === 'start') return
    const first = branchesOf(n)[0]
    const next = first && edges.find((e) => e.source === id && (e.sourceHandle ?? undefined) === first.id)
    const incoming = edges.filter((e) => e.target === id)
    remember()
    setNodes((ns) => ns.filter((x) => x.id !== id))
    setEdges((es) => [
      ...es.filter((e) => e.source !== id && e.target !== id),
      ...(next ? incoming.map((e) => ({ ...e, id: newEdgeId(), target: next.target })) : []),
    ])
    if (selectedId === id) setSelectedId(null)
  }
  const onDrop = (e: DragEvent) => {
    e.preventDefault()
    const raw = e.dataTransfer.getData(DND_TYPE)
    const data = raw && makeData(JSON.parse(raw) as Palette)
    if (!data) return
    const [id] = nextIds(nodes.map((n) => n.id), 1)
    remember()
    addNodes([{ id, type: (JSON.parse(raw) as Palette).type, position: flow.screenToFlowPosition({ x: e.clientX, y: e.clientY }), data } as FlowNode])
  }

  // ── 복사·붙여넣기·복제 (시작 노드는 빼고, 고른 노드끼리 이은 선도 같이) ──
  const picked = () => {
    const ids = nodes.filter((n) => n.selected).map((n) => n.id)
    return ids.length ? ids : selectedId ? [selectedId] : []
  }
  const take = (ids: string[]): Clip => {
    const ns = nodes.filter((n) => ids.includes(n.id) && n.type !== 'start')
    const keep = new Set(ns.map((n) => n.id))
    return {
      nodes: ns.map((n) => ({ id: n.id, type: n.type, position: n.position, data: structuredClone(n.data) }) as FlowNode),
      edges: edges.filter((e) => keep.has(e.source) && keep.has(e.target)),
    }
  }
  const place = (c: Clip, offset: number) => {
    if (!c.nodes.length) return
    const ids = nextIds(nodes.map((n) => n.id), c.nodes.length)
    const map = new Map(c.nodes.map((n, i) => [n.id, ids[i]]))
    remember()
    addNodes(
      c.nodes.map((n) => ({ ...n, id: map.get(n.id)!, position: { x: n.position.x + offset, y: n.position.y + offset }, data: structuredClone(n.data) }) as FlowNode),
      c.edges.map((e) => toFlowEdge({ id: newEdgeId(), source: map.get(e.source)!, target: map.get(e.target)!, branch: e.sourceHandle ?? undefined })),
    )
  }
  const copy = (ids: string[]) => setClip({ ...take(ids), pasted: 0 })
  const paste = () => {
    place(clip, PASTE_OFFSET * (clip.pasted + 1))
    setClip({ ...clip, pasted: clip.pasted + 1 })
  }
  const duplicate = (ids: string[]) => place(take(ids), PASTE_OFFSET)

  const tidy = (ns = nodes, es = edges) => {
    remember()
    setNodes(autoLayout(ns, es))
    setTimeout(() => flow.fitView(FIT_VIEW), 50) // 옮긴 자리를 잰 뒤에 맞춘다
  }
  const addNote = (at: XY) => {
    const [id] = nextIds(nodes.map((n) => n.id), 1)
    remember()
    addNodes([{ id, type: 'note', position: at, data: kindOf('note').create!(), zIndex: -1 } as FlowNode])
  }

  // 단축키 (글 칸에서 칠 때는 두지 않는다)
  const onKey = (e: KeyboardEvent) => {
    if (!editable || dialog || !(e.metaKey || e.ctrlKey)) return
    if ((e.target as HTMLElement).closest('input, textarea, select, [contenteditable="true"], [role="dialog"]')) return
    const key = e.key.toLowerCase()
    if (key === 'z') { e.preventDefault(); if (e.shiftKey) redo(); else undo() }
    else if (key === 'y') { e.preventDefault(); redo() }
    else if (key === 'c') copy(picked())
    else if (key === 'v') { e.preventDefault(); paste() }
    else if (key === 'd') { e.preventDefault(); duplicate(picked()) }
  }
  const keyRef = useRef(onKey)
  useEffect(() => { keyRef.current = onKey })
  useEffect(() => {
    const h = (e: KeyboardEvent) => keyRef.current(e)
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [])

  const openMenu = (e: React.MouseEvent | MouseEvent, nodeId?: string) => {
    e.preventDefault()
    if (!editable) return
    const r = canvasRef.current!.getBoundingClientRect()
    setMenu({ x: e.clientX - r.left, y: e.clientY - r.top, nodeId, at: flow.screenToFlowPosition({ x: e.clientX, y: e.clientY }) })
  }

  const replaceGraph = (g: WorkflowGraph) => {
    const f = toFlow(g)
    remember()
    setEdges(f.edges)
    setInputs(g.inputs)
    setSelectedId(null)
    tidy(f.nodes, f.edges)
  }

  const onSaved = (w: WorkflowDetail) => {
    qc.setQueryData(['workflow', w.id], w)
    qc.invalidateQueries({ queryKey: ['workflows'] })
    setDirty(false)
  }
  const saveDraft = () => api.workflows.saveDraft(workflow.id, { name, draft_graph: graph() })
  const save = useMutation({
    mutationFn: saveDraft,
    onSuccess: (w) => { onSaved(w); toast.success(t('초안을 저장했어요.')) },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const publish = useMutation({
    mutationFn: async () => {
      if (dirty) onSaved(await saveDraft())
      return api.workflows.publish(workflow.id, { note: text || undefined })
    },
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ['workflow', workflow.id] })
      qc.invalidateQueries({ queryKey: ['workflows'] })
      setDialog(null)
      setText('')
      toast.success(t('v{n} 로 배포했어요.', { n: r.release_no }))
    },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const draft = useMutation({
    mutationFn: () => api.workflows.draftFromText({ prompt: text, model_id: draftModel }),
    onSuccess: (r) => { replaceGraph(r.graph); setDialog(null); setText(''); toast.success(r.summary) },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const watchRun = (threadId: string, test: boolean) => {
    setRun({ threadId, test, status: 'running', nodes: {}, approvals: [], log: [] })
    setDialog(null)
    setTab('run')
    qc.invalidateQueries({ queryKey: ['workflow', workflow.id, 'runs'] })
  }
  const start = useMutation({
    mutationFn: () => api.workflows.run(workflow.id, { inputs: toScalars(workflow.draft_graph.inputs, runInputs) }),
    onSuccess: (r) => watchRun(r.thread_id, false),
    onError: (e) => toast.error(errorMessage(e)),
  })
  // 시험 실행은 서버에 저장된 초안으로 돈다 → 저장 안 한 변경이 있으면 먼저 저장
  const testRun = useMutation({
    mutationFn: async () => {
      if (dirty) onSaved(await saveDraft())
      return workflowApi.testRun(workflow.id, { inputs: toScalars(inputs, runInputs), node_id: testOne && selected ? selected.id : undefined })
    },
    onSuccess: (r) => watchRun(r.thread_id, true),
    onError: (e) => toast.error(errorMessage(e)),
  })
  const stop = useMutation({
    mutationFn: (runId: string) => api.workflows.stop(workflow.id, runId),
    onSuccess: (_, runId) => {
      setRun((current) => current?.threadId === runId ? { ...current, status: 'cancelled', approvals: [] } : current)
      void qc.invalidateQueries({ queryKey: ['workflow', workflow.id, 'runs'] })
      void qc.invalidateQueries({ queryKey: ['workflows'] })
      void qc.invalidateQueries({ queryKey: ['approvals'] })
      toast.success('실행을 멈췄어요.')
    },
    onError: (error) => {
      void qc.invalidateQueries({ queryKey: ['workflow', workflow.id, 'runs'] })
      toast.error(errorMessage(error))
    },
  })
  const remove = useMutation({
    mutationFn: () => api.workflows.remove(workflow.id),
    onSuccess: () => {
      navigate('/workflows', { replace: true })
      qc.removeQueries({ queryKey: ['workflow', workflow.id] })
      void qc.invalidateQueries({ queryKey: ['workflows'] })
      void qc.invalidateQueries({ queryKey: ['approvals'] })
      toast.success('워크플로를 삭제했어요.')
    },
    onError: (error) => toast.error(errorMessage(error)),
  })
  const activeRun = run?.status === 'running' || run?.status === 'waiting'
  const runBusy = start.isPending || testRun.isPending || stop.isPending

  useThreadEvents(run?.threadId, (e: StreamEvent) => setRun((r) => {
    if (!r) return r
    const label = (id: string) => nodes.find((n) => n.id === id)?.data.label ?? id
    switch (e.type) {
      case 'run_started': return { ...r, status: 'running' }
      case 'run_finished':
        qc.invalidateQueries({ queryKey: ['workflow', workflow.id, 'runs'] })
        qc.invalidateQueries({ queryKey: ['workflows'] })
        return { ...r, status: e.status, approvals: e.status === 'cancelled' ? [] : r.approvals,
          log: [...r.log, `${t(r.test ? '시험 실행 {status}' : '실행 {status}', { status: t(RUN_LABEL[e.status] ?? e.status) })}${e.error ? ` · ${e.error}` : ''}`] }
      case 'node': return { ...r, nodes: { ...r.nodes, [e.node_id]: e.status },
        log: e.status === 'running' ? r.log : [...r.log, `${label(e.node_id)}: ${e.status}${e.output ? ` ${JSON.stringify(e.output)}` : ''}`] }
      case 'approval_required': return { ...r, approvals: [e.approval, ...r.approvals] }
      default: return r
    }
  }))

  return (
    <div className="flex h-full flex-col">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b px-5 py-2.5">
        <Input className="h-9 w-auto min-w-48 max-w-xs flex-1 border-transparent bg-transparent px-2 text-base font-bold shadow-none hover:border-input dark:bg-transparent" value={name} onChange={(e) => { setName(e.target.value); setDirty(true) }} />
        <span className="inline-flex items-center gap-1.5 rounded-full border bg-surface-2 px-2.5 py-0.5 text-xs whitespace-nowrap text-strong">
          <i aria-hidden className={cn('size-1.5 rounded-full', workflow.latest_release_no ? 'bg-success' : 'bg-muted-foreground')} />
          {workflow.latest_release_no ? t('배포됨 v{n}', { n: workflow.latest_release_no }) : t('초안')}
        </span>
        {dirty && <Badge variant="secondary" className="rounded-full bg-warning/12 text-warning">{t('저장 안 한 변경')}</Badge>}
        <div className="flex shrink-0 rounded-lg border bg-surface-2 p-0.5">
          {([['list', <ListOrdered key="l" />, '목록'], ['canvas', <Network key="c" />, '캔버스']] as const).map(([v, icon, label]) => (
            <button key={v} type="button" onClick={() => setView(v)}
              className={cn('flex items-center gap-1.5 rounded-md px-3 py-1 text-[13px] whitespace-nowrap text-muted-foreground [&_svg]:size-4', view === v && 'bg-card font-medium text-foreground shadow-xs')}>
              {icon}{t(label)}
            </button>
          ))}
        </div>
        <div className="ml-auto flex shrink-0 gap-2">
          {editable && <>
            <Button variant="ghost" size="icon" title={t('실행 취소 (Ctrl/⌘+Z)')} disabled={!hist.past.length} onClick={undo}><Undo2 /></Button>
            <Button variant="ghost" size="icon" title={t('다시 실행 (Ctrl/⌘+Shift+Z)')} disabled={!hist.future.length} onClick={redo}><Redo2 /></Button>
            <Button variant="outline" disabled={!dirty || save.isPending} onClick={() => save.mutate()}>{t('저장')}</Button>
          </>}
          <Button variant="outline" onClick={() => setDialog('triggers')}><CalendarClock /> {t('트리거')}</Button>
          {can('workflows.run') && <Button variant="outline" disabled={activeRun || runBusy} onClick={() => setDialog('test')}><FlaskConical /> {t('시험 실행')}</Button>}
          {can('workflows.run') && (activeRun && run
            ? <Button variant="outline" disabled={stop.isPending} onClick={() => stop.mutate(run.threadId)}><Square /> {t('멈추기')}</Button>
            : <Button variant="outline" disabled={!workflow.latest_release_no || runBusy} onClick={() => setDialog('run')}><Play /> {t('실행')}</Button>)}
          {can('workflows.publish') && <Button onClick={() => setDialog('publish')}>{t('배포하기')}</Button>}
          {can('workflows.delete') && <Button variant="ghost" size="icon" title={t('워크플로 삭제')} aria-label={t('워크플로 삭제')}
            disabled={remove.isPending || activeRun || runBusy} onClick={() => {
              if (window.confirm(t('‘{name}’ 워크플로와 실행 기록을 삭제할까요?', { name: workflow.name }))) remove.mutate()
            }}><Trash2 /></Button>}
        </div>
      </div>

      <div className={cn('grid min-h-0 flex-1', view === 'list' ? 'grid-cols-[minmax(0,1fr)_300px] xl:grid-cols-[minmax(0,1fr)_340px]' : 'grid-cols-[200px_minmax(0,1fr)_300px] xl:grid-cols-[220px_minmax(0,1fr)_340px]')}>
        {view === 'list' && (
          <div className="overflow-auto bg-background px-6 py-6 xl:px-8">
            <div className="mx-auto max-w-2xl space-y-6">
              <StepList graph={graph()} captions={captions} selectedId={selectedId} status={run?.nodes ?? {}} onSelect={setSelectedId} />
              {editable && (
                <div className="rounded-xl border border-dashed border-input bg-card/60 p-4">
                  <div className="mb-1 font-medium">{t('노드 추가')}</div>
                  <p className="mb-3 text-xs text-muted-foreground">
                    {selected
                      ? t(branchesOf(selected).length ? "'{name}' 뒤에 넣어요. 위에서 단계를 고르면 그 자리에 들어가요." : "'{name}' 앞에 넣어요. 위에서 단계를 고르면 그 자리에 들어가요.", { name: selected.data.label })
                      : t('맨 끝에 넣어요. 위에서 단계를 고르면 그 자리에 들어가요.')}
                  </p>
                  <Select value="" onValueChange={(v) => {
                    const a = agents.find((x) => x.id === Number(v))
                    if (a) insertStep({ type: 'agent', agent: { agent_id: a.id, version_no: a.latest_version_no!, label: a.name } })
                  }}>
                    <SelectTrigger className="mb-2 h-auto w-full rounded-xl bg-card py-2.5"><Bot className="text-primary" /><SelectValue placeholder={t('에이전트 노드 (배포된 버전)')} /></SelectTrigger>
                    <SelectContent>{agents.map((a) => <SelectItem key={a.id} value={String(a.id)}>{a.name} v{a.latest_version_no}</SelectItem>)}</SelectContent>
                  </Select>
                  <div className="grid grid-cols-3 gap-2 lg:grid-cols-4">
                    {ADDABLE.filter((ty) => ty !== 'note').map((ty) => {
                      const k = kindOf(ty)
                      return (
                        <Button key={ty} variant="outline" className="h-auto justify-start py-2" title={t(k.hint)} disabled={ty === 'loop' && !firstAgent}
                          onClick={() => insertStep({ type: ty, agent: firstAgent })}>
                          <span className={cn('grid size-5 place-items-center rounded-md text-white [&_svg]:size-3', TILE[ty])}><k.icon /></span>{t(k.label, undefined, '노드')}
                        </Button>
                      )
                    })}
                  </div>
                  {nodes.length <= 1 && (
                    <button type="button" className="mt-3 inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-primary hover:underline" onClick={() => setDialog('draft')}>
                      <Sparkles className="size-3.5" /> {t('AI로 초안 생성')}
                    </button>
                  )}
                </div>
              )}
            </div>
          </div>
        )}
        {view === 'canvas' && (
          <div className="space-y-4 overflow-auto border-r bg-sidebar p-3">
            {GROUPS.map((g) => (
              <div key={g} className="space-y-1.5">
                <div className="px-0.5 text-xs text-muted-foreground">{t(g === '에이전트' ? '에이전트 (배포된 버전)' : g)}</div>
                {g === '에이전트' && agents.map((a) => (
                  <PaletteItem key={a.id} item={{ type: 'agent', agent: { agent_id: a.id, version_no: a.latest_version_no!, label: a.name } }}>
                    {a.name} <span className="text-xs text-muted-foreground">v{a.latest_version_no}</span>
                  </PaletteItem>
                ))}
                {ADDABLE.filter((ty) => kindOf(ty).group === g && (ty !== 'loop' || firstAgent)).map((ty) => (
                  <PaletteItem key={ty} item={{ type: ty, agent: firstAgent }}>{t(kindOf(ty).label, undefined, '노드')}</PaletteItem>
                ))}
              </div>
            ))}
            <p className="text-xs text-muted-foreground">{t('끌어다 놓고, 노드 오른쪽 점에서 다음 노드 왼쪽 점으로 이어요. 오른쪽 클릭으로 복제·삭제·붙여넣기.')}</p>
            {editable && nodes.length <= 1 && (
              <button type="button" className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-primary hover:underline" onClick={() => setDialog('draft')}>
                <Sparkles className="size-3.5" /> {t('AI로 초안 생성')}
              </button>
            )}
          </div>
        )}
        {view === 'canvas' && (
          <div ref={canvasRef} className="relative bg-background" onDrop={onDrop} onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = 'move' }}>
            <ReactFlow
              nodes={shown}
              edges={edges}
              nodeTypes={nodeTypes}
              onNodesChange={onNodesChange}
              onEdgesChange={onEdgesChange}
              onNodeDragStart={() => remember()}
              onBeforeDelete={async () => { remember(); return true }}
              onConnect={onConnect}
              isValidConnection={(c) => c.source !== c.target}
              onSelectionChange={({ nodes: s }) => setSelectedId(s[0]?.id ?? null)}
              onNodeContextMenu={(e, n) => openMenu(e, n.id)}
              onPaneContextMenu={(e) => openMenu(e)}
              onPaneClick={() => setMenu(null)}
              onMoveStart={() => setMenu(null)}
              nodesDraggable={editable}
              nodesConnectable={editable}
              fitView
              fitViewOptions={FIT_VIEW}
              minZoom={MIN_ZOOM}
              proOptions={{ hideAttribution: true }}
              deleteKeyCode={editable ? ['Backspace', 'Delete'] : null}
              style={{ background: 'transparent' }}
            >
              <Background variant={BackgroundVariant.Dots} gap={16} size={1.2} />
              {/* 시안: 아래 가운데 떠 있는 둥근 조작 줄 */}
              <Controls position="bottom-center" orientation="horizontal" showInteractive={false} className="overflow-hidden rounded-xl! border! shadow-md!" />
              <MiniMap pannable zoomable className="hidden! rounded-lg! border! xl:block!" /> {/* 좁은 화면에서는 캔버스를 가리지 않게 숨긴다 */}
              <Panel position="top-left" className="flex items-center gap-2">
                {run && (
                  <span className="inline-flex items-center gap-1.5 rounded-full border bg-card px-3 py-1 text-xs text-strong shadow-xs">
                    <i aria-hidden className={cn('size-1.5 rounded-full', run.status === 'completed' ? 'bg-success' : run.status === 'failed' ? 'bg-destructive' : run.status === 'running' ? 'bg-primary' : 'bg-warning')} />
                    {t('지금 실행 · {status}', { status: RUN_LABEL[run.status] ? t(RUN_LABEL[run.status]) : run.status })}
                  </span>
                )}
                {editable && <Button variant="outline" size="sm" className="bg-card" onClick={() => tidy()}><LayoutGrid /> {t('자동 정렬')}</Button>}
              </Panel>
            </ReactFlow>
            {menu && (
              <div className="absolute z-20 min-w-44 rounded-lg border bg-popover p-1 text-sm shadow-md" style={{ left: menu.x, top: menu.y }} onContextMenu={(e) => e.preventDefault()}>
                {menu.nodeId ? <>
                  <MenuItem shortcut="Ctrl+D" disabled={menu.nodeId === START_ID} onClick={() => { duplicate([menu.nodeId!]); setMenu(null) }}>{t('복제')}</MenuItem>
                  <MenuItem shortcut="Ctrl+C" disabled={menu.nodeId === START_ID} onClick={() => { copy([menu.nodeId!]); setMenu(null) }}>{t('복사')}</MenuItem>
                  <MenuItem shortcut="Del" disabled={menu.nodeId === START_ID} onClick={() => { deleteNode(menu.nodeId!); setMenu(null) }}>{t('삭제')}</MenuItem>
                </> : <>
                  <MenuItem shortcut="Ctrl+V" disabled={!clip.nodes.length} onClick={() => { paste(); setMenu(null) }}>{t('붙여넣기')}</MenuItem>
                  <MenuItem onClick={() => { addNote(menu.at); setMenu(null) }}>{t('메모 추가')}</MenuItem>
                  <MenuItem onClick={() => { tidy(); setMenu(null) }}>{t('자동 정렬')}</MenuItem>
                </>}
              </div>
            )}
          </div>
        )}

        <Tabs value={tab} onValueChange={setTab} className="flex min-h-0 flex-col gap-0 border-l bg-card">
          {selected && (
            <div className="flex items-center gap-3 border-b px-4 py-3.5">
              {(() => { const k = kindOf(selected.type); return (
                <>
                  <span className={cn('grid size-8 shrink-0 place-items-center rounded-lg text-white [&_svg]:size-4', TILE[selected.type])}><k.icon /></span>
                  <span className="grid min-w-0 flex-1 leading-tight">
                    <small className="text-[11px] tracking-wide text-accent-foreground">{t('{name} 단계', { name: t(k.label, undefined, '노드') })}</small>
                    <strong className="truncate text-[15px] font-bold">{selected.data.label}</strong>
                  </span>
                </>
              ) })()}
              <Button variant="ghost" size="icon-sm" title={t('닫기')} aria-label={t('설정 닫기')} onClick={() => setSelectedId(null)}><X /></Button>
            </div>
          )}
          <TabsList className="m-3 self-start">
            <TabsTrigger value="settings">{t('설정')}</TabsTrigger>
            <TabsTrigger value="run">{t('실행')}{run && ` · ${RUN_LABEL[run.status] ? t(RUN_LABEL[run.status]) : run.status}`}</TabsTrigger>
            <TabsTrigger value="history">{t('기록', undefined, '실행')}</TabsTrigger>
          </TabsList>
          <TabsContent value="settings" className="min-h-0 flex-1 overflow-auto">
            <Inspector
              key={selected?.id}
              node={selected}
              inputs={inputs}
              agents={agents}
              users={users}
              tools={catalog?.tools ?? []}
              workflows={callable}
              vars={vars}
              onInputs={(f) => { remember('inputs'); setInputs(f) }}
              onNode={(data) => {
                if (!selected) return
                remember(`node:${selected.id}`)
                const exits = branchesOf({ type: selected.type, data }).map((b) => b.id)
                setNodes((ns) => ns.map((n) => (n.id === selected.id ? { ...n, data } as FlowNode : n)))
                // 없어진 갈래(지운 다중 분기 case 등)에서 나가던 선은 같이 지운다
                setEdges((es) => es.filter((e) => e.source !== selected.id || exits.includes(e.sourceHandle ?? undefined)))
              }}
              onDelete={() => selected && deleteNode(selected.id)}
            />
          </TabsContent>
          <TabsContent value="run" className="min-h-0 flex-1 space-y-3 overflow-auto p-4">
            {!run && <p className="text-sm text-muted-foreground">{t('실행·시험 실행을 누르면 진행 상황이 여기 나와요.')}</p>}
            {run?.test && <p className="text-xs text-muted-foreground">{t('저장한 초안으로 도는 시험 실행이에요.')}</p>}
            {run?.approvals.map((a) => <ApprovalCard key={a.id} approval={a} compact />)}
            {run && (
              <ol className="space-y-1 text-xs text-muted-foreground">
                {run.log.map((l, i) => <li key={i} className="font-mono">{l}</li>)}
              </ol>
            )}
          </TabsContent>
          <TabsContent value="history" className="min-h-0 flex-1 overflow-auto p-4">
            <RunHistory workflowId={workflow.id} activeId={run?.threadId}
              onStop={can('workflows.run') ? (id) => stop.mutate(id) : undefined} stopping={stop.isPending} />
          </TabsContent>
        </Tabs>
      </div>

      <Dialog open={dialog === 'draft'} onOpenChange={(o) => setDialog(o ? 'draft' : null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('AI로 워크플로 초안 생성')}</DialogTitle>
            <DialogDescription>{t('배포된 에이전트로 단계를 짜서 지금 워크플로를 통째로 바꿔요. 저장 전이라 마음에 안 들면 다시 불러오면 돼요.')}</DialogDescription>
          </DialogHeader>
          <DraftModelSelect value={draftModel} onChange={setDraftModel} />
          <Textarea rows={5} placeholder={t('예: 시장동향 보고를 만들고, 팀장 확인을 받은 뒤 메일로 보내 줘')} value={text} onChange={(e) => setText(e.target.value)} />
          <DialogFooter><Button disabled={!text.trim() || draft.isPending} onClick={() => draft.mutate()}>{draft.isPending ? t('만드는 중…') : t('초안 만들기')}</Button></DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={dialog === 'publish'} onOpenChange={(o) => setDialog(o ? 'publish' : null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('v{n} 로 배포할까요?', { n: (workflow.latest_release_no ?? 0) + 1 })}</DialogTitle>
            <DialogDescription>{t('실행은 배포 버전으로만 돌아요. 에이전트 노드의 버전도 지금 고른 대로 굳어요.')}</DialogDescription>
          </DialogHeader>
          <Input placeholder={t('배포 메모 (선택)')} value={text} onChange={(e) => setText(e.target.value)} />
          <DialogFooter><Button disabled={publish.isPending} onClick={() => publish.mutate()}>{t('배포')}</Button></DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={dialog === 'run'} onOpenChange={(o) => setDialog(o ? 'run' : null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('v{n} 실행', { n: workflow.latest_release_no ?? '' })}</DialogTitle>
            <DialogDescription>{dirty || workflow.updated_at > (workflow.releases[0]?.published_at ?? '')
              ? t('배포 안 한 변경은 들어가지 않아요. 사람 승인 노드에 닿으면 멈추고 승인 대기함에 쌓여요.')
              : t('사람 승인 노드에 닿으면 멈추고 승인 대기함에 쌓여요.')}</DialogDescription>
          </DialogHeader>
          <RunInputFields fields={workflow.draft_graph.inputs} values={runInputs} onChange={setRunInputs} />
          <DialogFooter><Button disabled={start.isPending} onClick={() => start.mutate()}>{t('실행')}</Button></DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={dialog === 'test'} onOpenChange={(o) => setDialog(o ? 'test' : null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('시험 실행')}</DialogTitle>
            <DialogDescription>{dirty
              ? t('배포하지 않고 지금 초안으로 돌려 봐요. 저장 안 한 변경은 먼저 저장해요. 실행 통계에는 들어가지 않아요.')
              : t('배포하지 않고 지금 초안으로 돌려 봐요. 실행 통계에는 들어가지 않아요.')}</DialogDescription>
          </DialogHeader>
          {selected && selected.id !== START_ID && (
            <label className="flex items-center gap-2 text-sm">
              <Checkbox checked={testOne} onCheckedChange={(v) => setTestOne(v === true)} />
              {t("고른 단계 '{name}'만 돌리기", { name: selected.data.label })}
            </label>
          )}
          <RunInputFields fields={inputs} values={runInputs} onChange={setRunInputs} />
          <DialogFooter><Button disabled={testRun.isPending} onClick={() => testRun.mutate()}>{testRun.isPending ? t('시작하는 중…') : t('시험 실행')}</Button></DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={dialog === 'triggers'} onOpenChange={(o) => setDialog(o ? 'triggers' : null)}>
        <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>{t('트리거')}</DialogTitle>
            <DialogDescription>{t('켜 둔 트리거가 없으면 직접 실행할 때만 돌아요.')}</DialogDescription>
          </DialogHeader>
          <TriggerSettings workflowId={workflow.id} fields={workflow.draft_graph.inputs} released={!!workflow.latest_release_no} canEdit={can('workflows.triggers')} />
        </DialogContent>
      </Dialog>
    </div>
  )
}

export default function WorkflowEditorPage() {
  const { workflowId } = useParams()
  const q = useQuery({ queryKey: ['workflow', workflowId], queryFn: () => api.workflows.get(workflowId!), retry: false })
  const data = q.data
  useCrumb(data?.name)
  if (q.error) return <LoadError message={errorMessage(q.error)} back="/workflows" onRetry={q.refetch} />
  if (!data) return <QueryStatus query={q} kind="page" />
  return (
    <ReactFlowProvider>
      <Editor key={data.id} workflow={data} />
    </ReactFlowProvider>
  )
}
