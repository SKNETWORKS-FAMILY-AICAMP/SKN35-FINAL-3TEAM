// 워크플로 편집기. 같은 그래프를 두 가지로 본다.
// - 캔버스(기본): 왼쪽 목록을 누르면 고른 칸 뒤에, 끌어다 놓으면 그 자리에 들어간다. 실행 취소·복사·복제·자동 정렬·오른쪽 클릭 메뉴.
// - 단계 목록: 위에서 아래로 읽고, 고른 단계 뒤에 새 단계를 끼워 넣는다.
// 위쪽 줄은 저장·시험 실행·(게시 뒤) 실행·게시하기만 두고, 트리거는 시작 단계 설정에, 버전 기록·복제·공유·삭제는 ⋯ 메뉴에 둔다.
// 오른쪽은 고른 단계의 설정과 결과, 아래는 실행 패널(이번 실행 결과·실행 기록).
// 시험 실행은 창을 띄우지 않는다: 위쪽 '시험 실행'은 처음부터, 고른 단계 위 '이 단계만 실행'은 지난 실행의 앞 단계 값으로 그 단계만 돌린다. 넣을 값은 시작 단계의 '시험 값' 탭에 둔다.
// 주소에 ?run= 이 있으면 편집 대신 그 실행을 그때 그래프 위에 보여 준다. 공유받은 워크플로는 실행만 하는 화면(SharedWorkflowView)을 연다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  addEdge, MiniMap, NodeToolbar, Panel, Position, ReactFlow, ReactFlowProvider, useEdgesState, useNodesState, useReactFlow, useViewportStore, type Connection, type Edge,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import {
  Bot, Copy, FlaskConical, History, LayoutGrid, ListOrdered, MoreHorizontal, Network, Pencil, Play, Plus, Redo2, Share2, Sparkles, Square, Trash2, TriangleAlert, Undo2, X,
} from 'lucide-react'
import { useEffect, useRef, useState, type DragEvent } from 'react'
import { useLocation, useNavigate, useParams, useSearchParams } from 'react-router'
import { toast } from 'sonner'
import { api, ApiRequestError } from '@/api/client'
import { isActive, TRIGGER_LABEL, workflowApi, type WorkflowRunDetail } from '@/api/workflows'
import { useCan, useMe } from '@/api/hooks'
import { LoadError, QueryStatus } from '@/components/layout'
import { useCrumb } from '@/components/shell'
import type { FieldDef, WorkflowDetail, WorkflowGraph, XY } from '@/api/types'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { CanvasDecor, dressEdges, EDGE_COLOR, FIT_VIEW, MIN_ZOOM, PastRunCanvas } from '@/features/workflow/canvas'
import { findProblems, reach, references, type Problem } from '@/features/workflow/checks'
import { Inspector } from '@/features/workflow/inspector'
import { useWorkflowNames } from '@/features/workflow/names'
import { NewAgentDialog, type AgentRef } from '@/features/workflow/new-agent-dialog'
import { ADDABLE, AddBeside, agentItem, DND_TYPE, PaletteList, useAgentOrigin, type PaletteItem } from '@/features/workflow/palette'
import { RunDialog } from '@/features/workflow/run-dialog'
import { fromScalars, inputsReady, toScalars, type Scalar } from '@/features/workflow/run-input-values'
import { applyEvent, loadRun, newRun, resultsOf, stepNeeds, stepStatuses, useRunRecord, type RunView } from '@/features/workflow/run-model'
import { ApprovalPrompt, RunPanel, type PanelTab } from '@/features/workflow/run-panel'
import { ShareDialog } from '@/features/workflow/share-dialog'
import { SharedWorkflowView, useCopyWorkflow } from '@/features/workflow/shared-workflow'
import { StartTest, StepTest } from '@/features/workflow/step-result'
import { TriggerSettings } from '@/features/workflow/triggers'
import { VersionsDialog } from '@/features/workflow/versions-dialog'
import {
  autoLayout, branchesOf, fieldPaths, forwardEdges, fromFlow, inputNames, joinsOf, kindOf, nextKey, nodeTypes, START_ID, TILE, toFlow, toFlowEdge, upstreamOf, type FlowNode,
} from '@/features/workflow/nodes'
import { orderSteps, StepList } from '@/features/workflow/step-list'
import { useT } from '@/lib/i18n'
import { cn, errorMessage } from '@/lib/utils'
import { useThreadEvents } from '@/providers/stream'
import { DraftModelSelect } from '@/features/agents/nl-edit'
import { useConfirm, useLeaveGuard } from '@/components/confirm-dialog'

type Snap = { nodes: FlowNode[]; edges: Edge[]; inputs: FieldDef[] }
type Clip = { nodes: FlowNode[]; edges: Edge[] }

const STEP_GAP = { x: 300, y: 130 } // 끼워 넣은 노드를 캔버스에 놓을 때 앞 노드와의 간격 (자리가 차 있으면 아래로)
const EDGE_ROOM = 24 // 고른 칸이 캔버스 가장자리에서 떨어져 있어야 하는 거리 (화면 픽셀)
const TOOLBAR_ROOM = 60 // 고른 칸 위에 뜨는 실행 단추까지 보이려면 위쪽에 있어야 하는 거리
const FLOATING = 'bg-card shadow-md dark:bg-card dark:hover:bg-muted' // 고른 칸 위에 뜨는 단추. 다른 칸을 덮으므로 어두운 화면에서도 비치지 않게
const HISTORY_MAX = 100 // 실행 취소로 되돌릴 수 있는 횟수
const MERGE_MS = 1000 // 같은 칸을 이어서 고치면 실행 취소 한 번으로 묶는다
const PASTE_OFFSET = 40 // 붙여넣기·복제한 노드를 원래 자리에서 비켜 놓는 거리
const newEdgeId = () => `e${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`
// 노드 id 는 템플릿에 {{n3.key}} 로 쓰니 짧은 차례 번호로 만든다
function nextIds(existing: string[], count: number) {
  let max = Math.max(0, ...existing.map((id) => Number(/^n(\d+)$/.exec(id)?.[1] ?? 0)))
  return Array.from({ length: count }, () => `n${++max}`)
}

function makeData(p: PaletteItem): FlowNode['data'] | null {
  if (p.type === 'agent') {
    if (!p.agent) return null
    return { label: p.agent.label, agent_id: p.agent.agent_id, version_no: p.agent.version_no, task: '', outputs: [] }
  }
  return kindOf(p.type).create?.() ?? null
}

// 돌리면 다른 직원에게 알림이나 승인 요청이 가는 단계인지
const reachesOthers = (n: FlowNode, me?: number) =>
  (n.type === 'notify' && n.data.to_user_ids.some((id) => id !== me)) || (n.type === 'approval' && !!n.data.approver_user_id && n.data.approver_user_id !== me)

function MenuItem({ onClick, disabled, shortcut, children }: { onClick: () => void; disabled?: boolean; shortcut?: string; children: React.ReactNode }) {
  return (
    <button type="button" disabled={disabled} onClick={onClick}
      className="flex w-full items-center gap-6 rounded-sm px-2 py-1.5 text-left hover:bg-muted disabled:pointer-events-none disabled:opacity-40">
      <span className="flex-1">{children}</span>{shortcut && <span className="text-xs text-muted-foreground">{shortcut}</span>}
    </button>
  )
}

function Editor({ workflow }: { workflow: WorkflowDetail }) {
  const [ask, askDialog] = useConfirm()
  const openedAt = useRef(workflow.updated_at) // 이 창이 고치고 있는 초안의 저장 시각 (목록을 다시 읽어도 바뀌지 않는다)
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
  const titleRef = useRef<HTMLInputElement>(null)
  const fresh = (useLocation().state as { fresh?: boolean } | null)?.fresh // 막 만든 워크플로면 이름부터 고치게 골라 둔다
  useEffect(() => { if (fresh) titleRef.current?.select() }, [fresh])
  const [dirty, setDirty] = useState(false)
  const leaveDialog = useLeaveGuard(dirty)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [dialog, setDialog] = useState<'draft' | 'publish' | 'run' | 'agent' | 'versions' | 'share' | null>(null)
  const [text, setText] = useState('')
  const [runInputs, setRunInputs] = useState<Record<string, string>>({}) // 시험 값. 처음에는 지난 실행에 넣은 값
  const [side, setSide] = useState<'settings' | 'result'>('settings') // 오른쪽 칸의 탭
  // 보기(단계 목록/캔버스)는 주소 ?view= 에 둔다. 기본은 캔버스
  const [params, setParams] = useSearchParams()
  const pastId = params.get('run') // 실행 기록에서 고른 실행 (알림·목록에서 바로 열 수도 있다)
  const showPast = (id: string | null) => setParams((p) => { if (id) p.set('run', id); else p.delete('run'); return p })
  const record = useRunRecord(workflow.id, pastId)
  const [panel, setPanel] = useState<{ open: boolean; tab: PanelTab }>({ open: !!pastId, tab: pastId ? 'history' : 'run' })
  const [opened, setOpened] = useState<'more' | 'problems' | null>(null) // 머리줄에서 펼친 목록
  const view: 'list' | 'canvas' = params.get('view') === 'list' ? 'list' : 'canvas'
  const setView = (v: typeof view) => setParams((p) => { p.set('view', v); return p }, { replace: true })
  const [draftModel, setDraftModel] = useState<string>()
  const [run, setRun] = useState<RunView | null>(null) // 이 화면에서 시작했거나 지금 돌고 있는 실행
  const [last, setLast] = useState<RunView | null>(null) // 화면을 열기 전에 마지막으로 돌린 실행
  // 새로 고쳐도 돌고 있던 실행을 다시 이어 보이고, 끝난 실행이면 그때 넣은 값과 단계 결과를 시험에 다시 쓴다
  useEffect(() => {
    void workflowApi.runs(workflow.id, 1)
      .then(async ([row]) => {
        if (!row) return
        const loaded = await loadRun(workflow.id, row.id)
        if (isActive(row.status)) setRun((r) => r ?? loaded)
        else setLast(loaded)
        setRunInputs((v) => (Object.keys(v).length ? v : fromScalars(loaded.inputs)))
      })
      .catch(() => { /* 실행 기록 탭에서 이유를 보여 준다 */ })
  }, [workflow.id])
  const latest = run ?? last // 단계 결과를 보이고 앞 단계 값을 가져올 실행
  const results = resultsOf(latest)
  const takenIds = () => [...nodes.map((n) => n.id), ...results.keys()] // 지운 단계의 결과가 새 단계에 붙지 않게 결과에 남은 id 도 피한다
  const [hist, setHist] = useState<{ past: Snap[]; future: Snap[] }>({ past: [], future: [] })
  const lastEdit = useRef<{ key: string; at: number } | null>(null)
  const [clip, setClip] = useState<Clip & { pasted: number }>({ nodes: [], edges: [], pasted: 0 })
  const [menu, setMenu] = useState<{ x: number; y: number; nodeId?: string; at: XY } | null>(null)
  const canvasRef = useRef<HTMLDivElement>(null)
  // 설정 칸이나 실행 패널이 열려 캔버스가 줄면 고른 칸이 가려진다 → 배율은 그대로 두고 보일 만큼만 옮긴다
  const width = useViewportStore((v) => v.width)
  const height = useViewportStore((v) => v.height)
  useEffect(() => {
    const n = selectedId ? flow.getNode(selectedId) : undefined
    if (!n?.measured || n.dragging) return
    const { x, y, zoom } = flow.getViewport()
    const shift = (from: number, size: number, room: number, before = EDGE_ROOM) => {
      const end = from + size * zoom
      return from < before ? before - from : end > room - EDGE_ROOM ? Math.max(room - EDGE_ROOM - end, before - from) : 0
    }
    const dx = shift(n.position.x * zoom + x, n.measured.width ?? 0, width)
    const dy = shift(n.position.y * zoom + y, n.measured.height ?? 0, height, TOOLBAR_ROOM)
    if (dx || dy) void flow.setViewport({ x: x + dx, y: y + dy, zoom }, { duration: 200 })
  }, [flow, selectedId, width, height])

  const me = useMe().data
  const names = useWorkflowNames()
  const agents = names.agents ?? []
  const others = names.workflows?.filter((w) => w.id !== workflow.id)
  const originOf = useAgentOrigin()
  const triggers = useQuery({ queryKey: ['workflow', workflow.id, 'triggers'], queryFn: () => workflowApi.triggers(workflow.id) }).data ?? []
  const onTriggers = triggers.filter((x) => x.enabled).map((x) => t(TRIGGER_LABEL[x.kind]))

  const graph = (): WorkflowGraph => fromFlow(nodes, edges, inputs)

  // ── 실행 취소·다시 실행: 바꾸기 직전 모습을 쌓아 둔다. key 가 같은 연속 입력(글자 치기)은 하나로 묶는다 ──
  const remember = (key?: string) => {
    setDirty(true)
    const now = Date.now()
    if (key && lastEdit.current?.key === key && now - lastEdit.current.at < MERGE_MS) { lastEdit.current.at = now; return }
    lastEdit.current = key ? { key, at: now } : null
    setHist((h) => {
      const top = h.past.at(-1)
      const kept = top?.nodes === nodes && top.edges === edges && top.inputs === inputs // 한 번에 두 곳을 바꿨으면(받을 값 만들고 단계에 넣기) 한 번만 쌓는다
      return { past: kept ? h.past : [...h.past.slice(-(HISTORY_MAX - 1)), { nodes, edges, inputs }], future: [] }
    })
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

  // 화면용 보조 값(이름·고칠 곳·실행 상태)을 노드에 얹는다
  const captionOf = (n: FlowNode) => (n.type === 'start' ? (onTriggers.length ? t('직접 실행 · {list}', { list: onTriggers.join(', ') }) : undefined) : names.captionOf(n))
  const captions = Object.fromEntries(nodes.map((n) => [n.id, captionOf(n)]))
  const problems = editable ? findProblems(nodes, edges, inputs, { agents: names.agents, tools: names.tools, workflows: others, triggers }, t) : []
  const stepStatus = stepStatuses(run)
  const startId = nodes.find((n) => n.type === 'start')?.id ?? START_ID
  const joins = joinsOf(edges, startId)
  const shown = nodes.map((n) => ({ ...n, data: { ...n.data, caption: captions[n.id], names: inputNames(inputs), status: stepStatus[n.id], problem: problems.find((x) => x.nodeId === n.id)?.text, first: joins.has(n.id) && n.data.wait === 'any' } }) as FlowNode)
  const selected = nodes.find((n) => n.id === selectedId) ?? null
  const upstream = selected ? upstreamOf(selected.id, edges) : new Set<string>()
  const seen = Object.fromEntries([...results].map(([id, step]) => [id, step.output])) // 지난 실행에서 본 결과 값
  const vars = fieldPaths(nodes.filter((n) => upstream.has(n.id)), inputs, t, seen)

  const usedBy = (key: string) => nodes.filter((n) => references(n).some((path) => path.split('.').slice(0, 2).join('.') === `input.${key}`)).map((n) => n.data.label)
  // 실행 입력의 key 는 이름이 영문이면 그대로, 아니면 value, value2 … 뺀 값의 자리나 시험 값이 새 값에 붙지 않게 전에 쓰던 key 도 피한다
  const newInput = (name: string, type: FieldDef['type']): FieldDef => {
    const used = nodes.flatMap(references).filter((path) => path.startsWith('input.')).map((path) => path.split('.')[1])
    return { key: nextKey(/^[A-Za-z_]\w{0,59}$/.test(name) ? name : 'value', [...inputs.map((f) => f.key), ...used, ...Object.keys(runInputs)]), type, description: name }
  }

  const onConnect = (c: Connection) => {
    remember()
    setEdges((es) => addEdge(toFlowEdge({ id: newEdgeId(), source: c.source, target: c.target, branch: c.sourceHandle ?? undefined }), es))
  }
  const addNodes = (added: FlowNode[], addedEdges: Edge[] = []) => {
    setNodes((ns) => [...ns.map((n) => ({ ...n, selected: false })), ...added.map((n) => ({ ...n, selected: true }))])
    setEdges((es) => [...es.map((e) => ({ ...e, selected: false })), ...addedEdges])
    setSelectedId(added[0]?.id ?? null)
    setSide('settings')
  }

  // 고른 단계(없으면 맨 끝) 뒤에 끼워 넣는다. 앞 단계의 다음 선은 새 단계 뒤로 옮긴다. 종료 노드를 골랐으면 그 앞에 넣는다.
  const insertStep = (p: PaletteItem) => {
    const data = makeData(p)
    if (!data) return
    const order = orderSteps(graph())
    const anchor = nodes.find((n) => n.id === selectedId) ?? nodes.find((n) => n.id === order.at(-1)?.id)
    const [id] = nextIds(takenIds(), 1)
    const before = !!anchor && !branchesOf(anchor).length
    if (p.type === 'note') return addNote({ x: (anchor?.position.x ?? 0) + PASTE_OFFSET, y: (anchor?.position.y ?? 0) + STEP_GAP.y }) // 메모는 잇지 않는다
    const branch = anchor && !before ? branchesOf(anchor)[0].id : undefined
    const next = before ? anchor : anchor && nodes.find((n) => n.id === edges.find((e) => e.source === anchor.id && (e.sourceHandle ?? undefined) === branch)?.target)
    // 사이에 끼울 때는 뒤 칸들을 오른쪽으로 밀고 그 자리에 놓는다
    const room = next && (before || next.position.x > anchor!.position.x) ? next.position : undefined
    const push = (n: FlowNode) => (room && n.position.x >= room.x ? { ...n, position: { x: n.position.x + STEP_GAP.x, y: n.position.y } } : n)
    // 여러 단계가 모이는 앞에 끼울 때는 고른 단계와 같은 줄에 (다른 갈래의 선이 지나는 자리를 피한다)
    const pos = room ? { x: room.x, y: !before && joins.has(next!.id) ? anchor!.position.y : room.y } : anchor ? { x: anchor.position.x + STEP_GAP.x, y: anchor.position.y } : { x: 40, y: 120 }
    while (nodes.map(push).some((n) => Math.abs(n.position.x - pos.x) < STEP_GAP.x * 0.8 && Math.abs(n.position.y - pos.y) < STEP_GAP.y)) pos.y += STEP_GAP.y
    const node = { id, type: p.type, position: pos, data } as FlowNode
    const exit = branchesOf(node)[0]
    if (view === 'canvas') setTimeout(() => void flow.setCenter(pos.x + STEP_GAP.x / 2, pos.y + STEP_GAP.y / 2, { zoom: flow.getZoom(), duration: 200 }), 50) // 배율은 그대로 두고 새 칸이 보이게 옮긴다
    remember()
    if (room) setNodes((ns) => ns.map(push))
    if (before) {
      setEdges((es) => es.map((e) => (e.target === anchor.id ? { ...e, target: id } : e)))
      addNodes([node], exit ? [toFlowEdge({ id: newEdgeId(), source: id, target: anchor.id, branch: exit.id })] : [])
      return
    }
    if (anchor && exit) setEdges((es) => es.map((e) => (e.source === anchor.id && (e.sourceHandle ?? undefined) === branch
      ? toFlowEdge({ id: e.id, source: id, target: e.target, branch: exit.id }) : e)))
    addNodes([node], anchor ? [toFlowEdge({ id: newEdgeId(), source: anchor.id, target: id, branch })] : [])
  }
  // 고른 단계와 동시에 할 단계를 옆에 넣는다. 앞 단계(되돌아오는 선은 빼고)와 다음 단계(첫 갈래)에 똑같이 잇는다
  const insertBeside = (beside: FlowNode, p: PaletteItem) => {
    const data = makeData(p)
    if (!data) return
    const [id] = nextIds(takenIds(), 1)
    const node = { id, type: p.type, position: { ...beside.position }, data } as FlowNode
    while (nodes.some((n) => Math.abs(n.position.x - node.position.x) < STEP_GAP.x * 0.8 && Math.abs(n.position.y - node.position.y) < STEP_GAP.y)) node.position.y += STEP_GAP.y
    const [from, exit] = [branchesOf(beside)[0], branchesOf(node)[0]]
    remember()
    addNodes([node], [
      ...forwardEdges(edges, startId).filter((e) => e.target === beside.id).map((e) => ({ source: e.source, target: id, branch: e.sourceHandle ?? undefined })),
      ...edges.filter((e) => e.source === beside.id && (e.sourceHandle ?? undefined) === from?.id).map((e) => ({ source: id, target: e.target, branch: exit?.id })),
    ].map((e) => toFlowEdge({ id: newEdgeId(), ...e })))
  }
  // 노드 하나를 지우면 앞 노드와 뒤 노드들(첫 갈래)을 바로 잇는다 (단계 목록이 끊기지 않게). 동시에 하던 다른 단계를 거쳐 이미 닿으면 잇지 않는다
  const deleteNode = (id: string) => {
    const n = nodes.find((x) => x.id === id)
    if (!n || n.type === 'start') return
    const first = branchesOf(n)[0]
    const next = first ? edges.filter((e) => e.source === id && (e.sourceHandle ?? undefined) === first.id).map((e) => e.target) : []
    const incoming = edges.filter((e) => e.target === id)
    const rest = edges.filter((e) => e.source !== id && e.target !== id)
    const reached = (from: Edge) => reach(rest, rest.filter((e) => e.source === from.source && e.sourceHandle === from.sourceHandle).map((e) => e.target))
    remember()
    setNodes((ns) => ns.filter((x) => x.id !== id))
    setEdges((es) => [
      ...es.filter((e) => e.source !== id && e.target !== id),
      ...incoming.flatMap((e) => next.filter((target) => !reached(e).has(target)).map((target) => ({ ...e, id: newEdgeId(), target }))),
    ])
    if (selectedId === id) setSelectedId(null)
  }
  const onDrop = (e: DragEvent) => {
    e.preventDefault()
    const raw = e.dataTransfer.getData(DND_TYPE)
    const data = raw && makeData(JSON.parse(raw) as PaletteItem)
    if (!data) return
    const [id] = nextIds(takenIds(), 1)
    remember()
    addNodes([{ id, type: (JSON.parse(raw) as PaletteItem).type, position: flow.screenToFlowPosition({ x: e.clientX, y: e.clientY }), data } as FlowNode])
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
    const ids = nextIds(takenIds(), c.nodes.length)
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
    const [id] = nextIds(takenIds(), 1)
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

  // 그래프를 통째로 바꾼다 (AI 초안은 자리가 없어 정렬하고, 지난 버전은 그때 자리 그대로)
  const replaceGraph = (g: WorkflowGraph, arrange: boolean) => {
    const f = toFlow(g)
    remember()
    setEdges(f.edges)
    setInputs(g.inputs)
    setSelectedId(null)
    if (arrange) return tidy(f.nodes, f.edges)
    setNodes(f.nodes)
    setTimeout(() => flow.fitView(FIT_VIEW), 50)
  }

  const onSaved = (w: WorkflowDetail) => {
    openedAt.current = w.updated_at
    qc.setQueryData(['workflow', w.id], w)
    qc.invalidateQueries({ queryKey: ['workflows'] })
    setDirty(false)
  }
  // 이 창이 연 뒤에 다른 창이 저장했으면 덮어쓸지 묻는다. 그만두면 저장하지 않고, 고친 것은 이 창에 남는다
  const saveDraft = async () => {
    const send = (base?: string) => api.workflows.saveDraft(workflow.id, { name, draft_graph: graph(), base_updated_at: base })
    try { return await send(openedAt.current) } catch (e) {
      if (!(e instanceof ApiRequestError && e.status === 409) || !await ask({
        title: t('다른 창에서 먼저 저장한 내용이 있어요. 덮어쓸까요?'), description: t('덮어쓰면 다른 창에서 저장한 내용은 사라져요. 취소하면 저장하지 않고, 지금 고친 것은 이 창에 남아요.'), action: t('덮어쓰기'),
      })) throw e
      return send()
    }
  }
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
      toast.success(t('v{n} 으로 게시했어요.', { n: r.release_no }))
    },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const draft = useMutation({
    mutationFn: () => api.workflows.draftFromText({ prompt: text, model_id: draftModel }),
    onSuccess: (r) => {
      replaceGraph(r.graph, true)
      setDialog(null)
      setText('')
      // 요약은 모델이 쓴 글이라 "매일 9시에 보내요"처럼 예약된 듯 말하기도 한다. 켠 트리거가 없으면 사실을 같이 알린다
      toast.success(r.summary, onTriggers.length ? undefined : { closeButton: true, duration: Infinity,
        description: t('아직은 직접 실행할 때만 돌아요. 정한 시각이나 새 메일·문서에 맞춰 저절로 돌게 하려면 시작 단계에서 켜고 게시해 주세요.') })
    },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const loadVersion = useMutation({
    mutationFn: (no: number) => workflowApi.release(workflow.id, no),
    onSuccess: (r) => {
      showPast(null)
      replaceGraph(r.graph, false)
      setDialog(null)
      toast.success(t('v{n}을 초안으로 불러왔어요. 확인하고 저장하거나 게시해 주세요.', { n: r.release_no }))
    },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const askLoad = async (no: number) => {
    if (!dirty || await ask({ title: t('저장 안 한 변경이 있어요. v{n}을 불러올까요?', { n: no }), description: t('불러온 뒤에도 실행 취소로 되돌릴 수 있어요.'), action: t('불러오기'), destructive: false })) loadVersion.mutate(no)
  }
  const copyWorkflow = useCopyWorkflow()
  const duplicateWorkflow = async () => {
    try {
      if (dirty) onSaved(await saveDraft()) // 복제는 서버에 저장된 초안으로 한다
      copyWorkflow.mutate(workflow.id)
    } catch (e) { toast.error(errorMessage(e)) }
  }
  // 단계를 고르고 오른쪽 칸의 그 탭을 연다
  const show = (id: string, tab: typeof side) => {
    if (pastId) showPast(null)
    setSelectedId(id)
    setSide(tab)
    setNodes((ns) => ns.map((n) => ({ ...n, selected: n.id === id })))
  }
  const follow = useRef<{ runId: string; selectedId: string | null } | null>(null) // 처음부터 돌린 시험 실행. 끝나면 마지막 단계의 결과를 연다
  const watchRun = (threadId: string, test: boolean, values: Record<string, Scalar>, only?: FlowNode) => {
    setRun(newRun(threadId, test, values, only && [...results.values()].filter((s) => s.id !== only.id && s.id !== startId)))
    setRunInputs((v) => ({ ...v, ...fromScalars(values) }))
    setDialog(null)
    if (pastId) showPast(null)
    setPanel((p) => ({ open: p.open || !test, tab: 'run' })) // 시험 결과는 단계마다 오른쪽 칸에서 본다
    follow.current = test && !only ? { runId: threadId, selectedId } : null
    if (test && selectedId !== startId) setSide('result')
    void qc.invalidateQueries({ queryKey: ['workflow', workflow.id, 'runs'] })
  }
  // 시험 실행은 서버에 저장된 초안으로 돈다 → 저장 안 한 변경이 있으면 먼저 저장
  const testRun = useMutation({
    mutationFn: async ({ inputs: sent, only }: { inputs: Record<string, Scalar>; only?: FlowNode }) => {
      if (dirty) onSaved(await saveDraft())
      return workflowApi.testRun(workflow.id, { inputs: sent, ...(only && { node_id: only.id, from_run_id: latest?.threadId }) })
    },
    onSuccess: (r, { inputs: sent, only }) => watchRun(r.thread_id, true, sent, only),
    onError: (e) => toast.error(errorMessage(e)),
  })
  // only 를 주면 그 단계만, 아니면 처음부터. 채울 값이 있으면 돌리지 않고 채울 자리를 연다
  const startTest = async (only?: FlowNode, values = runInputs) => {
    const needs = only && stepNeeds(only, inputs, results)
    if (needs?.missing || !inputsReady(needs?.fields ?? inputs, values)) return show(only?.id ?? startId, 'result')
    const others = (only ? [only] : nodes).filter((n) => reachesOthers(n, me?.id)).map((n) => n.data.label)
    if (others.length && !await ask({
      title: t('다른 직원에게 실제로 전달돼요. 실행할까요?'), description: t('알림이나 승인 요청을 보내는 단계: {list}', { list: others.join(', ') }), action: t('실행'), destructive: false,
    })) return
    testRun.mutate({ inputs: toScalars(inputs.filter((f) => inputsReady([f], values)), values), only })
  }
  const rerun = (d: WorkflowRunDetail) => {
    const values = { ...runInputs, ...fromScalars(d.inputs) }
    setRunInputs(values)
    if (d.trigger === 'test' || !workflow.latest_release_no) void startTest(undefined, values)
    else setDialog('run')
  }
  const stop = useMutation({
    mutationFn: (runId: string) => api.workflows.stop(workflow.id, runId),
    onSuccess: (_, runId) => {
      follow.current = null
      setRun((current) => current?.threadId === runId ? { ...current, status: 'cancelled', approvals: [] } : current)
      void qc.invalidateQueries({ queryKey: ['workflow', workflow.id, 'runs'] })
      void qc.invalidateQueries({ queryKey: ['workflows'] })
      void qc.invalidateQueries({ queryKey: ['approvals'] })
      toast.success(t('실행을 멈췄어요.'))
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
      toast.success(t('워크플로를 삭제했어요.'))
    },
    onError: (error) => toast.error(errorMessage(error)),
  })
  const activeRun = !!run && isActive(run.status)
  const runBusy = testRun.isPending || stop.isPending

  useThreadEvents(run?.threadId, (e) => {
    setRun((r) => r && applyEvent(r, e))
    if (e.type === 'run_finished') {
      void qc.invalidateQueries({ queryKey: ['workflow', workflow.id, 'runs'] })
      void qc.invalidateQueries({ queryKey: ['workflows'] })
    }
  })

  // 처음부터 돌린 시험 실행이 끝나면 멈춘 단계나 마지막 단계의 결과를 연다. 보고 있던 단계가 있으면 멈췄을 때만 옮긴다
  useEffect(() => {
    const from = follow.current
    if (!run || run.threadId !== from?.runId || isActive(run.status)) return
    follow.current = null
    const failed = run.steps.find((s) => s.status === 'failed')
    const watching = !!selectedId && selectedId !== startId
    const target = failed ?? (watching ? undefined : run.steps.at(-1))
    if (target && selectedId === from.selectedId && !pastId && !dialog) show(target.id, 'result')
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 끝난 순간에 한 번만 본다
  }, [run?.status])

  const goTo = (p: Problem) => {
    setOpened(null)
    setDialog(null)
    show(p.nodeId, 'settings')
    if (view === 'canvas') setTimeout(() => void flow.fitView({ ...FIT_VIEW, nodes: [{ id: p.nodeId }] }), 50)
  }
  const problemList = (
    <ul className="space-y-0.5">
      {problems.map((p, i) => (
        <li key={i}>
          <button type="button" onClick={() => goTo(p)} className="w-full rounded-md px-2 py-1.5 text-left text-sm hover:bg-muted">
            <b className="font-medium">{nodes.find((n) => n.id === p.nodeId)?.data.label}</b><span className="text-destructive">: {p.text}</span>
          </button>
        </li>
      ))}
    </ul>
  )
  const closeOnLeave = (e: React.FocusEvent<HTMLDivElement>) => { if (!e.currentTarget.contains(e.relatedTarget)) setOpened(null) }
  const menuItem = 'flex w-full items-center gap-2 rounded-sm px-2 py-1.5 text-left hover:bg-muted disabled:opacity-40 [&_svg]:size-4'
  const canvas = view === 'canvas' && !pastId
  const list = view === 'list' && !pastId
  const inspecting = selected && !pastId
  const testable = can('workflows.run') && selected?.type !== 'note'
  const canBeside = editable && !!selected && !['start', 'end', 'note'].includes(selected.type)
  const tabbed = selected?.type !== 'note' && (testable || selected?.id !== startId)

  return (
    <div className="flex h-full flex-col">
      {/* 좁으면 글자를 줄여 한 줄을 지킨다 (줄이 늘면 캔버스가 밀린다) */}
      <div className="@container relative z-10 flex flex-wrap items-center gap-x-3 gap-y-2 border-b px-5 py-2.5">
        <label className="group flex max-w-sm min-w-24 flex-1 items-center gap-1 rounded-md border border-transparent pr-2 hover:border-input focus-within:border-ring focus-within:ring-3 focus-within:ring-ring/20" title={t('눌러서 이름 바꾸기')}>
          <Input ref={titleRef} aria-label={t('워크플로 이름')} readOnly={!editable} maxLength={100}
            className="h-9 border-0 bg-transparent px-2 text-base font-bold shadow-none focus-visible:ring-0 dark:bg-transparent"
            value={name} onChange={(e) => { setName(e.target.value); setDirty(true) }}
            onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur() }}
            onBlur={() => { if (!name.trim()) setName(workflow.name) }} />
          {editable && <Pencil aria-hidden className="size-3.5 shrink-0 text-muted-foreground group-focus-within:hidden" />}
        </label>
        <span className="inline-flex items-center gap-1.5 rounded-full border bg-surface-2 px-2.5 py-0.5 text-xs whitespace-nowrap text-strong">
          <i aria-hidden className={cn('size-1.5 rounded-full', workflow.latest_release_no ? 'bg-success' : 'bg-muted-foreground')} />
          {workflow.latest_release_no ? t('게시됨 v{n}', { n: workflow.latest_release_no }) : t('초안')}
        </span>
        {dirty && <Badge variant="secondary" className="hidden rounded-full bg-warning/12 text-warning @6xl:inline-flex">{t('저장 안 한 변경')}</Badge>}
        <div className="flex shrink-0 rounded-lg border bg-surface-2 p-0.5">
          {([['canvas', <Network key="c" />, '캔버스'], ['list', <ListOrdered key="l" />, '목록']] as const).map(([v, icon, label]) => (
            <button key={v} type="button" title={t(label)} aria-label={t(label)} aria-pressed={view === v} onClick={() => setView(v)}
              className={cn('flex items-center gap-1.5 rounded-md px-3 py-1 text-[13px] whitespace-nowrap text-muted-foreground [&_svg]:size-4', view === v && 'bg-card font-medium text-foreground shadow-xs')}>
              {icon}<span className="hidden @5xl:inline">{t(label)}</span>
            </button>
          ))}
        </div>
        <div className="ml-auto flex shrink-0 items-center gap-2">
          {problems.length > 0 && (
            <div className="relative" onBlur={closeOnLeave}>
              <Button variant="outline" className="border-destructive/50 text-destructive hover:text-destructive" aria-expanded={opened === 'problems'} onClick={() => setOpened(opened === 'problems' ? null : 'problems')}>
                <TriangleAlert /> {t('고칠 곳 {n}', { n: problems.length })}
              </Button>
              {opened === 'problems' && (
                <div className="absolute top-full right-0 z-30 mt-1 max-h-80 w-80 overflow-auto rounded-lg border bg-popover p-1.5 shadow-md">
                  <p className="px-2 py-1 text-xs text-muted-foreground">{t('게시 전에 고칠 곳 {n}개', { n: problems.length })}</p>
                  {problemList}
                </div>
              )}
            </div>
          )}
          {editable && <Button variant="outline" disabled={!dirty || save.isPending} onClick={() => save.mutate()} title={dirty ? t('저장 안 한 변경') : undefined}>
            {dirty && <i aria-hidden className="size-1.5 rounded-full bg-warning @6xl:hidden" />}{save.isPending ? t('저장 중…') : t('저장')}
          </Button>}
          {can('workflows.run') && (activeRun && run
            ? <Button variant="outline" disabled={stop.isPending} onClick={() => stop.mutate(run.threadId)}><Square /> {t('멈추기')}</Button>
            : <>
              <Button variant="outline" disabled={runBusy} title={t('지금 초안을 처음부터 돌려 봐요. 넣을 값은 시작 단계에서 바꿔요.')} onClick={() => void startTest()}><FlaskConical /> {t('시험 실행')}</Button>
              {workflow.latest_release_no && <Button variant="outline" disabled={runBusy} onClick={() => setDialog('run')}><Play /> {t('실행')}</Button>}
            </>)}
          {can('workflows.publish') && <Button onClick={() => setDialog('publish')}>{t('게시하기')}</Button>}
          <div className="relative" onBlur={closeOnLeave}>
            <Button variant="ghost" size="icon" aria-label={t('더 보기')} aria-expanded={opened === 'more'} onClick={() => setOpened(opened === 'more' ? null : 'more')}><MoreHorizontal /></Button>
            {opened === 'more' && (
              <div className="absolute top-full right-0 z-30 mt-1 min-w-44 rounded-lg border bg-popover p-1 text-sm shadow-md" onClick={() => setOpened(null)}>
                <button type="button" className={menuItem} onClick={() => setDialog('versions')}><History /> {t('버전 기록')}</button>
                {editable && <button type="button" className={menuItem} disabled={copyWorkflow.isPending} onClick={() => void duplicateWorkflow()}><Copy /> {t('복제')}</button>}
                {can('workflows.publish') && <button type="button" className={menuItem} onClick={() => setDialog('share')}><Share2 /> {t('공유')}</button>}
                {can('workflows.delete') && (
                  <button type="button" disabled={remove.isPending || activeRun || runBusy} className={cn(menuItem, 'text-destructive hover:bg-destructive/10')}
                    onClick={async () => {
                      if (await ask({ title: t('‘{name}’ 워크플로와 실행 기록을 삭제할까요?', { name: workflow.name }) })) remove.mutate()
                    }}><Trash2 /> {t('워크플로 삭제')}</button>
                )}
              </div>
            )}
          </div>
        </div>
      </div>

      <div className={cn('grid min-h-0 flex-1', !canvas
        ? (inspecting ? 'grid-cols-[minmax(0,1fr)_320px] xl:grid-cols-[minmax(0,1fr)_380px]' : 'grid-cols-1')
        : (inspecting ? 'grid-cols-[210px_minmax(0,1fr)_320px] xl:grid-cols-[240px_minmax(0,1fr)_380px]' : 'grid-cols-[210px_minmax(0,1fr)] xl:grid-cols-[240px_minmax(0,1fr)]'))}>
        {canvas && (
          <PaletteList agents={agents} editable={editable} onAdd={insertStep} onNewAgent={editable && can('new') ? () => setDialog('agent') : undefined}
            where={selected ? t(branchesOf(selected).length ? "누르면 '{name}' 뒤에 들어가요." : "누르면 '{name}' 앞에 들어가요.", { name: selected.data.label }) : t('누르면 맨 끝에 들어가요.')}>
            <p className="text-xs text-muted-foreground">{t('단계 오른쪽 점에서 다음 단계 왼쪽 점으로 이어요. 오른쪽 클릭으로 복제·삭제·붙여넣기.')}</p>
            <details className="text-xs text-muted-foreground">
              <summary className="cursor-pointer">{t('단축키')}</summary>
              <ul className="mt-2 space-y-1">
                <li>{t('Ctrl/⌘ + Z · Shift + Z 실행 취소 · 다시 실행')}</li>
                <li>{t('Ctrl/⌘ + C · V · D 복사 · 붙여넣기 · 복제')}</li>
                <li>{t('Delete 지우기 · Shift + 끌기 여러 개 고르기')}</li>
                <li>{t('노드·빈 곳 오른쪽 클릭 메뉴')}</li>
              </ul>
            </details>
            {editable && nodes.length <= 1 && (
              <button type="button" className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-primary hover:underline" onClick={() => setDialog('draft')}>
                <Sparkles className="size-3.5" /> {t('AI로 초안 생성')}
              </button>
            )}
          </PaletteList>
        )}
        <div className="flex min-h-0 flex-col">
        {pastId && (
          <PastRunCanvas key={pastId} graph={record.detail?.graph} status={stepStatuses(record.run)}
            title={!record.detail ? t('지난 실행을 불러오고 있어요') : record.detail.trigger === 'test' ? t('지난 시험 실행을 보고 있어요') : t('지난 실행을 보고 있어요 · v{n}', { n: record.detail.release_no })}
            action={<Button size="sm" variant="outline" onClick={() => showPast(null)}>{t('편집으로 돌아가기')}</Button>} />
        )}
        {list && (
          <div className="min-h-0 flex-1 overflow-auto bg-background px-6 py-6 xl:px-8">
            <div className="mx-auto max-w-2xl space-y-6">
              <StepList graph={graph()} captions={captions} selectedId={selectedId} status={stepStatus} onSelect={setSelectedId} />
              {editable && (
                <div className="rounded-xl border border-dashed border-input bg-card/60 p-4">
                  <div className="mb-1 font-medium">{t('단계 추가')}</div>
                  <p className="mb-3 text-xs text-muted-foreground">
                    {selected
                      ? t(branchesOf(selected).length ? "'{name}' 뒤에 넣어요. 위에서 단계를 고르면 그 자리에 들어가요." : "'{name}' 앞에 넣어요. 위에서 단계를 고르면 그 자리에 들어가요.", { name: selected.data.label })
                      : t('맨 끝에 넣어요. 위에서 단계를 고르면 그 자리에 들어가요.')}
                  </p>
                  <Select value="" onValueChange={(v) => {
                    const a = agents.find((x) => x.id === Number(v))
                    if (a) insertStep(agentItem(a))
                  }}>
                    <SelectTrigger className="mb-2 h-auto w-full rounded-xl bg-card py-2.5"><Bot className="text-primary" /><SelectValue placeholder={t('에이전트 단계')} /></SelectTrigger>
                    <SelectContent>{agents.map((a) => <SelectItem key={a.id} value={String(a.id)}>{a.name} <span className="text-xs text-muted-foreground">{originOf(a)}</span></SelectItem>)}</SelectContent>
                  </Select>
                  {can('new') && (
                    <button type="button" className="mb-3 inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-primary hover:underline" onClick={() => setDialog('agent')}>
                      <Plus className="size-3.5" /> {t('쓸 에이전트가 없으면 새로 만들기')}
                    </button>
                  )}
                  <div className="grid grid-cols-3 gap-2 lg:grid-cols-4">
                    {ADDABLE.filter((ty) => ty !== 'note').map((ty) => {
                      const k = kindOf(ty)
                      return (
                        <Button key={ty} variant="outline" className="h-auto justify-start py-2" title={t(k.hint)} onClick={() => insertStep({ type: ty })}>
                          <span className={cn('grid size-5 place-items-center rounded-md text-white [&_svg]:size-3', TILE[ty])}><k.icon /></span>{t(k.label, undefined, '노드')}
                        </Button>
                      )
                    })}
                  </div>
                  {canBeside && <AddBeside agents={agents} className="mt-3" onAdd={(p) => insertBeside(selected, p)} />}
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
        {canvas && (
          <div ref={canvasRef} className="relative min-h-0 flex-1 bg-background" onDrop={onDrop} onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = 'move' }}>
            <ReactFlow
              nodes={shown}
              edges={dressEdges(edges, shown, stepStatus, t)}
              connectionLineStyle={{ strokeWidth: 2, stroke: EDGE_COLOR.on }}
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
              <CanvasDecor />
              {/* 좁은 화면이나 실행 패널을 연 동안에는 캔버스를 가리지 않게 숨긴다 */}
              {!panel.open && <MiniMap pannable zoomable className="hidden! rounded-lg! border! xl:block!" />}
              <Panel position="top-left" className="flex items-center gap-2">
                {editable && <>
                  <div className="flex rounded-lg border bg-card shadow-xs">
                    <Button variant="ghost" size="icon-sm" title={t('실행 취소 (Ctrl/⌘+Z)')} aria-label={t('실행 취소')} disabled={!hist.past.length} onClick={undo}><Undo2 /></Button>
                    <Button variant="ghost" size="icon-sm" title={t('다시 실행 (Ctrl/⌘+Shift+Z)')} aria-label={t('다시 실행')} disabled={!hist.future.length} onClick={redo}><Redo2 /></Button>
                  </div>
                  <Button variant="outline" size="sm" className="bg-card" onClick={() => tidy()}><LayoutGrid /> {t('자동 정렬')}</Button>
                </>}
              </Panel>
              {selected && (testable || canBeside) && picked().length === 1 && (
                <NodeToolbar nodeId={selected.id} isVisible position={Position.Top} className="flex gap-1.5">
                  {testable && (
                    <Button size="sm" variant="outline" className={FLOATING} disabled={activeRun || runBusy} onClick={() => void startTest(selected.id === startId ? undefined : selected)}>
                      <Play /> {selected.id === startId ? t('처음부터 실행') : t('이 단계만 실행')}
                    </Button>
                  )}
                  {canBeside && <AddBeside agents={agents} className={FLOATING} onAdd={(p) => insertBeside(selected, p)} />}
                </NodeToolbar>
              )}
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

          <RunPanel run={run} record={record} graph={graph()} tab={pastId ? 'history' : panel.tab} open={panel.open}
            onTab={(tab) => { if (tab === 'run' && pastId) showPast(null); setPanel((x) => ({ ...x, tab })) }} onOpen={(open) => setPanel((x) => ({ ...x, open }))}
            workflowId={workflow.id} canStop={can('workflows.run')} stopping={stop.isPending} onStop={(id) => stop.mutate(id)}
            pickedId={pastId} onPick={(id) => { showPast(id); setPanel({ open: true, tab: 'history' }) }} onRerun={can('workflows.run') ? rerun : undefined} />
        </div>

        {inspecting && (
          <aside className="flex min-h-0 flex-col border-l bg-card">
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
              <Button variant="ghost" size="icon-sm" title={t('닫기')} aria-label={t('설정 닫기')} onClick={() => { setSelectedId(null); setNodes((ns) => ns.map((n) => (n.selected ? { ...n, selected: false } : n))) }}><X /></Button>
            </div>
            {tabbed && (
              <Tabs value={side} onValueChange={(v) => setSide(v as typeof side)} className="border-b px-3 py-1">
                <TabsList variant="line">
                  <TabsTrigger value="settings">{t('설정')}</TabsTrigger>
                  <TabsTrigger value="result">{selected.id === startId ? t('시험 값') : t('결과')}</TabsTrigger>
                </TabsList>
              </Tabs>
            )}
            <div className="min-h-0 flex-1 overflow-auto">
              {tabbed && side === 'result' ? (selected.id === startId
                ? <StartTest fields={inputs} values={runInputs} onValues={setRunInputs} busy={activeRun || runBusy} onRun={() => void startTest()} />
                : <StepTest key={selected.id} node={selected} graph={graph()} fields={inputs} labels={vars} view={latest} values={runInputs} onValues={setRunInputs}
                    busy={activeRun || runBusy} onRun={testable ? () => void startTest(selected) : undefined} onRunAll={() => void startTest()} />
              ) : <Inspector
                key={selected.id}
                node={selected}
                before={joins.get(selected.id)?.map((id) => nodes.find((n) => n.id === id)?.data.label ?? id)}
                inputs={inputs}
                usedBy={usedBy}
                newInput={newInput}
                agents={agents}
                users={names.users}
                tools={names.tools ?? []}
                workflows={(others ?? []).filter((w) => w.latest_release_no)}
                vars={vars}
                triggers={<TriggerSettings workflowId={workflow.id} fields={inputs} released={!!workflow.latest_release_no} canEdit={can('workflows.triggers')} />}
                onInputs={(f) => { remember('inputs'); setInputs(f) }}
                onConvert={(type, data) => {
                  if (!selected) return
                  remember(`node:${selected.id}`)
                  setNodes((ns) => ns.map((x) => (x.id === selected.id ? { ...x, type, data } as FlowNode : x)))
                }}
                onNode={(data) => {
                  if (!selected) return
                  remember(`node:${selected.id}`)
                  const exits = branchesOf({ type: selected.type, data }).map((b) => b.id)
                  setNodes((ns) => ns.map((n) => (n.id === selected.id ? { ...n, data } as FlowNode : n)))
                  // 없어진 갈래(지운 다중 분기 case 등)에서 나가던 선은 같이 지운다
                  setEdges((es) => es.filter((e) => e.source !== selected.id || exits.includes(e.sourceHandle ?? undefined)))
                }}
                onDelete={() => selected && deleteNode(selected.id)}
              />}
            </div>
          </aside>
        )}
      </div>

      <Dialog open={dialog === 'draft'} onOpenChange={(o) => setDialog(o ? 'draft' : null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('AI로 워크플로 초안 생성')}</DialogTitle>
            <DialogDescription>{t('게시된 에이전트로 단계를 짜서 지금 워크플로를 통째로 바꿔요. 저장 전이라 마음에 안 들면 다시 불러오면 돼요.')}</DialogDescription>
          </DialogHeader>
          <DraftModelSelect value={draftModel} onChange={setDraftModel} />
          <Textarea rows={5} placeholder={t('예: 시장동향 보고를 만들고, 팀장 확인을 받은 뒤 메일로 보내 줘')} value={text} onChange={(e) => setText(e.target.value)} />
          <DialogFooter><Button disabled={!text.trim() || draft.isPending} onClick={() => draft.mutate()}>{draft.isPending ? t('만드는 중…') : t('초안 만들기')}</Button></DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={dialog === 'publish'} onOpenChange={(o) => setDialog(o ? 'publish' : null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('v{n} 으로 게시할까요?', { n: (workflow.latest_release_no ?? 0) + 1 })}</DialogTitle>
            <DialogDescription>{t('실행과 트리거는 게시한 버전으로만 돌아요. 에이전트 단계의 버전도 지금 고른 대로 고정돼요.')}</DialogDescription>
          </DialogHeader>
          {problems.length > 0 && (
            <div className="max-h-52 overflow-auto rounded-lg border border-destructive/40 bg-destructive/5 p-1.5">
              <p className="px-2 py-1 text-xs text-muted-foreground">{t('게시 전에 고칠 곳 {n}개', { n: problems.length })}</p>
              {problemList}
            </div>
          )}
          <Input placeholder={t('무엇을 바꿨는지 메모 (선택)')} value={text} onChange={(e) => setText(e.target.value)} />
          <DialogFooter><Button disabled={publish.isPending} onClick={() => publish.mutate()}>{publish.isPending ? t('게시하는 중…') : problems.length ? t('그래도 게시') : t('게시하기')}</Button></DialogFooter>
        </DialogContent>
      </Dialog>

      {dialog === 'run' && workflow.latest_release_no && (
        <RunDialog workflowId={workflow.id} releaseNo={workflow.latest_release_no} fields={workflow.releases[0].inputs} initial={runInputs} onClose={() => setDialog(null)}
          note={dirty || workflow.updated_at > workflow.releases[0].published_at ? t('게시하지 않은 변경은 들어가지 않아요.') : undefined} onStarted={(id, values) => watchRun(id, false, values)} />
      )}
      {dialog === 'versions' && <VersionsDialog releases={workflow.releases} editable={editable} loading={loadVersion.isPending} onLoad={(no) => void askLoad(no)} onClose={() => setDialog(null)} />}
      {dialog === 'share' && <ShareDialog workflowId={workflow.id} dirty={dirty || workflow.updated_at > (workflow.releases[0]?.published_at ?? '')} onClose={() => setDialog(null)} />}

      {run && <ApprovalPrompt approvals={run.approvals} />}
      {askDialog}
      {leaveDialog}
      <NewAgentDialog open={dialog === 'agent'} onOpenChange={(o) => setDialog(o ? 'agent' : null)} onCreated={(a: AgentRef) => insertStep({ type: 'agent', agent: a })} />
    </div>
  )
}

export default function WorkflowEditorPage() {
  const { workflowId } = useParams()
  const q = useQuery({ queryKey: ['workflow', workflowId], queryFn: () => api.workflows.get(workflowId!), retry: false })
  const data = q.data
  // 내 것이 아니면 공유받은 워크플로인지 본다 (같이 불러 와서 내 것이 아니라는 답을 기다리지 않는다)
  const shared = useQuery({ queryKey: ['workflows', 'shared'], queryFn: workflowApi.shared })
  const received = data ? undefined : shared.data?.find((w) => w.id === workflowId)
  useCrumb(data?.name ?? received?.name)
  if (received) return <SharedWorkflowView key={received.id} workflow={received} />
  if (q.error && !shared.isLoading) return <LoadError message={errorMessage(q.error)} back="/workflows" onRetry={q.refetch} />
  if (!data) return <QueryStatus query={{ ...q, isPending: true, isError: false }} kind="page" />
  return (
    <ReactFlowProvider>
      <Editor key={data.id} workflow={data} />
    </ReactFlowProvider>
  )
}
