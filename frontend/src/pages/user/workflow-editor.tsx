// 워크플로 편집기. 같은 그래프를 두 가지로 본다.
// - 단계 목록(기본): 위에서 아래로 읽고, 고른 단계 뒤에 새 단계를 끼워 넣는다.
// - 캔버스: 왼쪽 칸 목록을 끌어다 놓고 선으로 잇는다 (분기가 많을 때).
// 오른쪽은 고른 칸 설정과 실행 진행.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  addEdge, Background, Controls, MiniMap, ReactFlow, ReactFlowProvider, useEdgesState, useNodesState, useReactFlow,
  type Connection, type Edge,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { Bot, GitFork, ListOrdered, Network, Play, ShieldCheck, Sparkles } from 'lucide-react'
import { useState, type DragEvent } from 'react'
import { useParams } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCan, useCatalog } from '@/api/hooks'
import { LoadError, QueryStatus } from '@/components/layout'
import { useCrumb } from '@/components/shell'
import type { Approval, FieldDef, StreamEvent, WorkflowDetail, WorkflowGraph } from '@/api/types'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { ApprovalCard } from '@/features/approvals/approval-card'
import { Inspector } from '@/features/workflow/inspector'
import { fieldPaths, fromFlow, nodeTypes, toFlow, toFlowEdge, type FlowNode, type RunStatus } from '@/features/workflow/nodes'
import { orderSteps, StepList } from '@/features/workflow/step-list'
import { cn, errorMessage } from '@/lib/utils'
import { useThreadEvents } from '@/providers/stream'

const DND_TYPE = 'application/x-workflow-node'
type Palette = { type: 'agent'; agent_id: number; version_no: number; label: string } | { type: 'approval' | 'condition' }

const RUN_LABEL: Record<string, string> = { running: '실행 중', waiting: '승인 대기', completed: '완료', failed: '실패', cancelled: '중단' }

const newId = () => `n${Date.now().toString(36)}`
const newEdgeId = () => `e${Date.now().toString(36)}${Math.random().toString(36).slice(2, 5)}`
const STEP_GAP = { x: 300, y: 130 } // 단계 목록에서 끼워 넣은 칸을 캔버스에 놓을 때 앞 칸과의 간격 (자리가 차 있으면 아래로)

function newNode(p: Palette, position: { x: number; y: number }): FlowNode {
  const id = newId()
  if (p.type === 'agent')
    return { id, type: 'agent', position, data: { label: p.label, agent_id: p.agent_id, version_no: p.version_no, task: '', outputs: [] } }
  if (p.type === 'approval')
    return { id, type: 'approval', position, data: { label: '승인', approver_user_id: null, message: '' } }
  return { id, type: 'condition', position, data: { label: '조건', match: 'all', rules: [] } }
}

function PaletteItem({ item, icon, children }: { item: Palette; icon: React.ReactNode; children: React.ReactNode }) {
  return (
    <div
      draggable
      onDragStart={(e) => { e.dataTransfer.setData(DND_TYPE, JSON.stringify(item)); e.dataTransfer.effectAllowed = 'move' }}
      className="flex cursor-grab items-center gap-2 rounded-md border bg-card px-2 py-1.5 text-sm hover:bg-muted"
    >
      {icon}<span className="truncate">{children}</span>
    </div>
  )
}

function Editor({ workflow }: { workflow: WorkflowDetail }) {
  const qc = useQueryClient()
  const { can } = useCan()
  const flow = useReactFlow()
  const [initial] = useState(() => toFlow(workflow.draft_graph)) // 처음 한 번만 (이후는 화면 상태가 원본)
  const [nodes, setNodes, onNodesChange] = useNodesState<FlowNode>(initial.nodes)
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>(initial.edges)
  const [inputs, setInputs] = useState<FieldDef[]>(workflow.draft_graph.inputs)
  const [name, setName] = useState(workflow.name)
  const [dirty, setDirty] = useState(false)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [dialog, setDialog] = useState<'draft' | 'publish' | 'run' | null>(null)
  const [text, setText] = useState('')
  const [runInputs, setRunInputs] = useState<Record<string, string>>({})
  const [tab, setTab] = useState('settings')
  const [view, setView] = useState<'list' | 'canvas'>('list')
  const [draftModel, setDraftModel] = useState<string>()
  const catalog = useCatalog().data
  const [run, setRun] = useState<{ threadId: string; status: string; nodes: Record<string, RunStatus>; approvals: Approval[]; log: string[] } | null>(null)

  const agents = useQuery({ queryKey: ['agents', 'usable'], queryFn: () => api.agents.list('usable') }).data ?? []
  const users = useQuery({ queryKey: ['users', ''], queryFn: () => api.users('') }).data ?? []

  const graph = (): WorkflowGraph => fromFlow(nodes, edges, inputs)
  const touch = () => setDirty(true)

  // 화면용 보조 값(에이전트 이름·승인자 이름·실행 상태)을 칸에 얹는다
  const shown = nodes.map((n) => {
    const caption = n.type === 'agent' ? agents.find((a) => a.id === n.data.agent_id)?.name
      : n.type === 'approval' ? (users.find((u) => u.id === n.data.approver_user_id)?.name ?? '실행한 사람') : undefined
    return { ...n, data: { ...n.data, caption, status: run?.nodes[n.id] } } as FlowNode
  })
  const selected = nodes.find((n) => n.id === selectedId) ?? null

  const onConnect = (c: Connection) => {
    const branch = c.sourceHandle === 'true' || c.sourceHandle === 'false' ? c.sourceHandle : undefined
    setEdges((es) => addEdge(toFlowEdge({ id: newEdgeId(), source: c.source, target: c.target, branch }), es))
    touch()
  }
  // 단계 목록: 고른 단계(없으면 맨 끝) 뒤에 끼워 넣는다. 앞 단계의 다음 선은 새 단계 뒤로 옮긴다.
  const insertStep = (p: Palette) => {
    const order = orderSteps(graph())
    const anchor = nodes.find((n) => n.id === selectedId) ?? nodes.find((n) => n.id === order.at(-1)?.id)
    const pos = anchor ? { x: anchor.position.x + STEP_GAP.x, y: anchor.position.y } : { x: 40, y: 120 }
    while (nodes.some((n) => Math.abs(n.position.x - pos.x) < STEP_GAP.x * 0.8 && Math.abs(n.position.y - pos.y) < STEP_GAP.y)) pos.y += STEP_GAP.y
    const node = newNode(p, pos)
    setNodes((ns) => [...ns.map((n) => ({ ...n, selected: false })), { ...node, selected: true }])
    if (anchor) {
      const branch = anchor.type === 'condition' ? 'true' : undefined
      setEdges((es) => [
        ...es.map((e) => (e.source === anchor.id && (e.sourceHandle ?? undefined) === branch
          ? toFlowEdge({ id: e.id, source: node.id, target: e.target }) : e)),
        toFlowEdge({ id: newEdgeId(), source: anchor.id, target: node.id, branch }),
      ])
    }
    setSelectedId(node.id)
    touch()
  }
  // 칸을 지우면 앞 칸과 뒤 칸을 바로 잇는다 (단계 목록이 끊기지 않게)
  const deleteSelected = () => {
    const incoming = edges.filter((e) => e.target === selectedId)
    const next = edges.find((e) => e.source === selectedId && e.sourceHandle !== 'false')
    setNodes((ns) => ns.filter((n) => n.id !== selectedId))
    setEdges((es) => [
      ...es.filter((e) => e.source !== selectedId && e.target !== selectedId),
      ...(next ? incoming.map((e) => toFlowEdge({ id: newEdgeId(), source: e.source, target: next.target,
        branch: e.sourceHandle === 'true' || e.sourceHandle === 'false' ? e.sourceHandle : undefined })) : []),
    ])
    setSelectedId(null)
    touch()
  }
  const onDrop = (e: DragEvent) => {
    e.preventDefault()
    const raw = e.dataTransfer.getData(DND_TYPE)
    if (!raw) return
    const node = newNode(JSON.parse(raw) as Palette, flow.screenToFlowPosition({ x: e.clientX, y: e.clientY }))
    setNodes((ns) => [...ns.map((n) => ({ ...n, selected: false })), { ...node, selected: true }])
    setSelectedId(node.id)
    touch()
  }
  const replaceGraph = (g: WorkflowGraph) => {
    const f = toFlow(g)
    setNodes(f.nodes)
    setEdges(f.edges)
    setInputs(g.inputs)
    setSelectedId(null)
    touch()
    setTimeout(() => flow.fitView({ padding: 0.2 }), 50) // 새 칸 크기를 잰 뒤에 맞춘다
  }

  const onSaved = (w: WorkflowDetail) => {
    qc.setQueryData(['workflow', w.id], w)
    qc.invalidateQueries({ queryKey: ['workflows'] })
    setDirty(false)
  }
  const saveDraft = () => api.workflows.saveDraft(workflow.id, { name, draft_graph: graph() })
  const save = useMutation({
    mutationFn: saveDraft,
    onSuccess: (w) => { onSaved(w); toast.success('초안을 저장했어요.') },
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
      toast.success(`r${r.release_no} 로 게시했어요.`)
    },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const draft = useMutation({
    mutationFn: () => api.workflows.draftFromText({ prompt: text, model_id: draftModel }),
    onSuccess: (r) => { replaceGraph(r.graph); setDialog(null); setText(''); toast.success(r.summary) },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const start = useMutation({
    mutationFn: () => api.workflows.run(workflow.id, {
      inputs: Object.fromEntries(workflow.draft_graph.inputs.map((f) => [f.key, f.type === 'number' ? Number(runInputs[f.key]) : f.type === 'boolean' ? runInputs[f.key] === 'true' : runInputs[f.key] ?? ''])),
    }),
    onSuccess: (r) => { setRun({ threadId: r.thread_id, status: 'running', nodes: {}, approvals: [], log: [] }); setDialog(null); setTab('run') },
    onError: (e) => toast.error(errorMessage(e)),
  })

  useThreadEvents(run?.threadId, (e: StreamEvent) => setRun((r) => {
    if (!r) return r
    const label = (id: string) => nodes.find((n) => n.id === id)?.data.label ?? id
    switch (e.type) {
      case 'run_started': return { ...r, status: 'running' }
      case 'run_finished': return { ...r, status: e.status, log: [...r.log, `실행 ${RUN_LABEL[e.status]}`] }
      case 'node': return { ...r, nodes: { ...r.nodes, [e.node_id]: e.status },
        log: e.status === 'running' ? r.log : [...r.log, `${label(e.node_id)}: ${e.status}${e.output ? ` ${JSON.stringify(e.output)}` : ''}`] }
      case 'approval_required': return { ...r, approvals: [e.approval, ...r.approvals] }
      default: return r
    }
  }))

  return (
    <div className="flex h-full flex-col">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b bg-card px-6 py-3">
        <Input className="h-9 w-auto min-w-48 max-w-xs flex-1 border-transparent px-2 text-lg font-bold shadow-none hover:border-input" value={name} onChange={(e) => { setName(e.target.value); touch() }} />
        <span className="text-sm whitespace-nowrap text-muted-foreground">{workflow.latest_release_no ? `게시본 r${workflow.latest_release_no}` : '게시 전'}</span>
        {dirty && <Badge variant="secondary">저장 안 한 변경</Badge>}
        <div className="flex shrink-0 rounded-lg bg-muted p-0.5">
          {([['list', <ListOrdered key="l" />, '단계 목록'], ['canvas', <Network key="c" />, '캔버스']] as const).map(([v, icon, label]) => (
            <button key={v} type="button" onClick={() => setView(v)}
              className={cn('flex items-center gap-1.5 rounded-md px-3 py-1 text-sm whitespace-nowrap text-muted-foreground [&_svg]:size-4', view === v && 'bg-card font-semibold text-foreground shadow-xs')}>
              {icon}{label}
            </button>
          ))}
        </div>
        <div className="ml-auto flex shrink-0 gap-2">
          {can('workflows.edit') && <>
            <Button variant="outline" onClick={() => setDialog('draft')}><Sparkles /> 말로 초안 만들기</Button>
            <Button variant="outline" disabled={!dirty || save.isPending} onClick={() => save.mutate()}>초안 저장</Button>
          </>}
          {can('workflows.publish') && <Button variant="outline" onClick={() => setDialog('publish')}>게시</Button>}
          {can('workflows.run') && <Button disabled={!workflow.latest_release_no} onClick={() => setDialog('run')}><Play /> 실행</Button>}
        </div>
      </div>

      <div className={cn('grid min-h-0 flex-1', view === 'list' ? 'grid-cols-[minmax(0,1fr)_300px] xl:grid-cols-[minmax(0,1fr)_340px]' : 'grid-cols-[180px_minmax(0,1fr)_300px] xl:grid-cols-[220px_minmax(0,1fr)_340px]')}>
        {view === 'list' && (
          <div className="overflow-auto px-6 py-6 xl:px-8">
            <div className="mx-auto max-w-2xl space-y-6">
              <StepList graph={graph()} agents={agents} users={users} selectedId={selectedId} status={run?.nodes ?? {}} onSelect={setSelectedId} />
              <div className="rounded-xl border border-dashed border-input bg-card/60 p-4">
                <div className="mb-1 font-bold">단계 추가</div>
                <p className="mb-3 text-xs text-muted-foreground">{selected ? `'${selected.data.label}' 뒤에` : '맨 끝에'} 넣어요. 위에서 단계를 고르면 그 뒤에 들어가요.</p>
                <div className="grid grid-cols-3 gap-2">
                  <Select value="" onValueChange={(v) => {
                    const a = agents.find((x) => x.id === Number(v))
                    if (a) insertStep({ type: 'agent', agent_id: a.id, version_no: a.latest_version_no!, label: a.name })
                  }}>
                    <SelectTrigger className="h-auto w-full rounded-xl bg-card py-2.5"><Bot className="text-primary" /><SelectValue placeholder="에이전트에게 맡기기" /></SelectTrigger>
                    <SelectContent>{agents.map((a) => <SelectItem key={a.id} value={String(a.id)}>{a.name} v{a.latest_version_no}</SelectItem>)}</SelectContent>
                  </Select>
                  <Button variant="outline" className="h-auto py-2.5" onClick={() => insertStep({ type: 'approval' })}><ShieldCheck className="text-warning" /> 사람 확인 받기</Button>
                  <Button variant="outline" className="h-auto py-2.5" onClick={() => insertStep({ type: 'condition' })}><GitFork className="text-flow" /> 값에 따라 나누기</Button>
                </div>
              </div>
            </div>
          </div>
        )}
        {view === 'canvas' && (
        <div className="space-y-4 overflow-auto border-r bg-card p-3">
          <div className="space-y-1.5">
            <div className="text-xs text-muted-foreground">딥에이전트 (게시된 버전)</div>
            {agents.map((a) => (
              <PaletteItem key={a.id} item={{ type: 'agent', agent_id: a.id, version_no: a.latest_version_no!, label: a.name }} icon={<Bot className="size-4" />}>
                {a.name} <span className="text-xs text-muted-foreground">v{a.latest_version_no}</span>
              </PaletteItem>
            ))}
          </div>
          <div className="space-y-1.5">
            <div className="text-xs text-muted-foreground">흐름</div>
            <PaletteItem item={{ type: 'approval' }} icon={<ShieldCheck className="size-4" />}>승인 칸</PaletteItem>
            <PaletteItem item={{ type: 'condition' }} icon={<GitFork className="size-4" />}>조건 칸</PaletteItem>
          </div>
          <p className="text-xs text-muted-foreground">끌어다 캔버스에 놓고, 칸 오른쪽 점에서 다음 칸 왼쪽 점으로 이어요.</p>
        </div>

        )}
        {view === 'canvas' && (
        <div onDrop={onDrop} onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = 'move' }}>
          <ReactFlow
            nodes={shown}
            edges={edges}
            nodeTypes={nodeTypes}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onNodeDragStop={touch}
            onNodesDelete={touch}
            onEdgesDelete={touch}
            onConnect={onConnect}
            onSelectionChange={({ nodes: s }) => setSelectedId(s[0]?.id ?? null)}
            fitView
            deleteKeyCode={['Backspace', 'Delete']}
          >
            <Background />
            <Controls />
            <MiniMap pannable zoomable />
          </ReactFlow>
        </div>
        )}

        <Tabs value={tab} onValueChange={setTab} className="flex min-h-0 flex-col border-l bg-card">
          <TabsList className="m-3">
            <TabsTrigger value="settings">설정</TabsTrigger>
            <TabsTrigger value="run">실행{run && ` · ${RUN_LABEL[run.status] ?? run.status}`}</TabsTrigger>
          </TabsList>
          <TabsContent value="settings" className="min-h-0 flex-1 overflow-auto">
            <Inspector
              node={selected}
              inputs={inputs}
              agents={agents}
              users={users}
              fields={fieldPaths(nodes, inputs)}
              onInputs={(f) => { setInputs(f); touch() }}
              onNode={(data) => { setNodes((ns) => ns.map((n) => (n.id === selectedId ? { ...n, data } as FlowNode : n))); touch() }}
              onDelete={deleteSelected}
            />
          </TabsContent>
          <TabsContent value="run" className="min-h-0 flex-1 space-y-3 overflow-auto p-4">
            {!run && <p className="text-sm text-muted-foreground">실행을 누르면 진행 상황이 여기 나와요.</p>}
            {run?.approvals.map((a) => <ApprovalCard key={a.id} approval={a} compact />)}
            {run && (
              <ol className="space-y-1 text-xs text-muted-foreground">
                {run.log.map((l, i) => <li key={i} className="font-mono">{l}</li>)}
              </ol>
            )}
          </TabsContent>
        </Tabs>
      </div>

      <Dialog open={dialog === 'draft'} onOpenChange={(o) => setDialog(o ? 'draft' : null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>말로 워크플로 초안 만들기</DialogTitle>
            <DialogDescription>게시된 에이전트로 단계를 짜서 지금 워크플로를 통째로 바꿔요. 저장 전이라 마음에 안 들면 다시 불러오면 돼요.</DialogDescription>
          </DialogHeader>
          <div className="flex items-center gap-2 text-sm">
            <span className="text-muted-foreground">초안 짜는 모델</span>
            <Select value={draftModel ?? catalog?.default_model ?? ''} onValueChange={setDraftModel}>
              <SelectTrigger className="w-56"><SelectValue /></SelectTrigger>
              <SelectContent>{catalog?.models.map((m) => <SelectItem key={m.id} value={m.id}>{m.label}{m.external ? ' · 외부' : ''}</SelectItem>)}</SelectContent>
            </Select>
          </div>
          <Textarea rows={5} placeholder="예: 시장동향 보고를 만들고, 팀장 확인을 받은 뒤 메일로 보내 줘" value={text} onChange={(e) => setText(e.target.value)} />
          <DialogFooter><Button disabled={!text.trim() || draft.isPending} onClick={() => draft.mutate()}>{draft.isPending ? '만드는 중…' : '초안 만들기'}</Button></DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={dialog === 'publish'} onOpenChange={(o) => setDialog(o ? 'publish' : null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>r{(workflow.latest_release_no ?? 0) + 1} 로 게시할까요?</DialogTitle>
            <DialogDescription>실행은 게시본으로만 돌아요. 칸의 딥에이전트 버전도 지금 고른 대로 굳어요.</DialogDescription>
          </DialogHeader>
          <Input placeholder="게시 메모 (선택)" value={text} onChange={(e) => setText(e.target.value)} />
          <DialogFooter><Button disabled={publish.isPending} onClick={() => publish.mutate()}>게시</Button></DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={dialog === 'run'} onOpenChange={(o) => setDialog(o ? 'run' : null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>r{workflow.latest_release_no} 실행</DialogTitle>
            <DialogDescription>{dirty || workflow.updated_at > (workflow.releases[0]?.published_at ?? '') ? '게시 안 한 변경은 들어가지 않아요. ' : ''}승인 칸에 닿으면 멈추고 승인 대기함에 쌓여요.</DialogDescription>
          </DialogHeader>
          {workflow.draft_graph.inputs.map((f) => (
            <div key={f.key} className="space-y-1">
              <Label>{f.key} <span className="text-xs text-muted-foreground">{f.description}</span></Label>
              <Input value={runInputs[f.key] ?? ''} onChange={(e) => setRunInputs((r) => ({ ...r, [f.key]: e.target.value }))} />
            </div>
          ))}
          <DialogFooter><Button disabled={start.isPending} onClick={() => start.mutate()}>실행</Button></DialogFooter>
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
