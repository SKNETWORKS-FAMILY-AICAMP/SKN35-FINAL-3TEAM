// 만들기 시작: 세 갈래 중 하나를 고른다.
// 1) 말로 설명하기 → draft-edit 로 초안을 받아 에이전트를 만들고, 빌더의 시험·게시 단계로 간다
// 2) 워크플로로 잇기 → 워크플로를 만들고 워크플로 편집기로 간다 (게시한 에이전트들을 순서대로 잇는다)
// 3) 템플릿 고르기 → 관리자 추천 템플릿이나 공개된 에이전트를 복사해 내 초안으로 만들고, 빌더 첫 단계로 간다
// ?pick=text|workflow|template 로 처음 고른 갈래를 정할 수 있다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, LayoutTemplate, MessageSquareText, Workflow } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCan, useCatalog } from '@/api/hooks'
import type { AgentSummary, AgentTemplate } from '@/api/types'
import { PageHeader, Panel, QueryStatus } from '@/components/layout'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { cn, errorMessage, SCOPE } from '@/lib/utils'
import { config } from '@/config'

type Way = 'text' | 'workflow' | 'template'
const WAYS: { key: Way; title: string; body: string; icon: ReactNode; tone: string; badge?: string }[] = [
  { key: 'text', title: '말로 설명하기', body: '하는 일을 적어 주시면 지시문·모델·도구·팀원을 알아서 채워 드려요', icon: <MessageSquareText />, tone: 'bg-accent text-primary', badge: '추천' },
  { key: 'workflow', title: '워크플로로 잇기', body: '만들어 둔 에이전트들을 순서대로 이어 일을 자동으로 넘겨요', icon: <Workflow />, tone: 'bg-success/10 text-success' },
  { key: 'template', title: '템플릿 고르기', body: '관리자가 추천한 템플릿이나 다른 직원이 공개한 에이전트에서 시작해요', icon: <LayoutTemplate />, tone: 'bg-warning/10 text-warning' },
]

export default function NewPage() {
  return config.useMock ? <MockNewPage /> : <LiveNewPage />
}

function LiveNewPage() {
  const [name, setName] = useState('')
  const [prompt, setPrompt] = useState('')
  const done = useCreateAgent()
  const create = useMutation({
    mutationFn: () => api.agents.create({ name: name.trim(), draft_spec: {
      name: name.trim(), system_prompt: prompt.trim(), model_id: null, tools: [], subagents: [], middleware: [],
    } }),
    ...done(),
  })
  return <div className="mx-auto max-w-3xl">
    <PageHeader title="개인 에이전트 만들기" />
    <Panel className="mx-8 space-y-4">
      <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); create.mutate() }}>
        <div className="space-y-1.5"><Label htmlFor="new-name">이름</Label>
          <Input id="new-name" required maxLength={100} value={name} onChange={(event) => setName(event.target.value)} /></div>
        <div className="space-y-1.5"><Label htmlFor="new-prompt">지시문</Label>
          <Textarea id="new-prompt" rows={5} value={prompt} onChange={(event) => setPrompt(event.target.value)} /></div>
        <Button disabled={!name.trim() || create.isPending}>초안 만들기</Button>
      </form>
    </Panel>
  </div>
}

function MockNewPage() {
  const [params, setParams] = useSearchParams()
  const { can } = useCan()
  const ways = WAYS.filter((w) => can(`new.${w.key}`)) // 화면 권한 new.text · new.workflow · new.template
  const way = ways.find((w) => w.key === params.get('pick'))?.key ?? null
  const pick = (w: Way) => setParams({ pick: w }, { replace: true })

  return (
    <div className="mx-auto max-w-5xl pb-14">
      <PageHeader title="무엇을, 어떻게 만들까요?" description="어떤 방법이든 만든 뒤에 얼마든지 바꿀 수 있어요." />
      <div className="grid grid-cols-3 gap-3.5 px-8">
        {!ways.length && <p className="col-span-full text-muted-foreground">만들 수 있는 방법이 없어요. 관리자에게 화면 권한을 요청해 주세요.</p>}
        {ways.map((w) => (
          <button key={w.key} type="button" onClick={() => pick(w.key)}
            className={cn('group flex flex-col gap-2.5 rounded-xl border bg-card p-[22px] text-left transition hover:-translate-y-px hover:border-primary/40 hover:shadow-md',
              way === w.key && 'border-primary ring-3 ring-ring/20 hover:border-primary')}>
            <span className={cn('mb-1 grid size-11 place-items-center rounded-xl [&_svg]:size-[22px]', w.tone)}>{w.icon}</span>
            <span className="flex items-center gap-2 text-base font-extrabold">{w.title}{w.badge && <Badge className="bg-accent text-accent-foreground">{w.badge}</Badge>}</span>
            <span className="min-h-11 text-[13.5px] leading-relaxed text-muted-foreground">{w.body}</span>
            <span className="mt-auto inline-flex items-center gap-1 pt-1.5 text-[13px] font-bold text-accent-foreground">
              {way === w.key ? '고름' : '시작하기'}<ArrowRight className="size-[15px] transition-transform group-hover:translate-x-0.5" />
            </span>
          </button>
        ))}
      </div>
      <div className="mt-5 px-8">
        {way === 'text' && <FromText />}
        {way === 'workflow' && <NewWorkflow />}
        {way === 'template' && <FromTemplate />}
      </div>
    </div>
  )
}

function useCreateAgent() {
  const navigate = useNavigate()
  const qc = useQueryClient()
  return (step?: string) => ({
    onSuccess: (a: { id: number }) => {
      qc.invalidateQueries({ queryKey: ['agents'] })
      navigate(`/agents/${a.id}${step ? `?step=${step}` : ''}`)
    },
    onError: (e: unknown) => toast.error(errorMessage(e)),
  })
}

function FromText() {
  const catalog = useCatalog().data
  const done = useCreateAgent()
  const [name, setName] = useState('')
  const [text, setText] = useState('')
  const empty = { name, system_prompt: '', model_id: catalog?.default_model ?? null, tools: [], subagents: [], middleware: [] }

  const draft = useMutation({
    mutationFn: async () => {
      const r = await api.agents.draftEdit({ spec: empty, instruction: text })
      return api.agents.create({ name, description: text.split('\n')[0], draft_spec: r.spec })
    },
    ...done('test'),
  })
  const blank = useMutation({ mutationFn: () => api.agents.create({ name }), ...done() })

  return (
    <Panel className="space-y-4">
      <div className="space-y-1.5">
        <Label>이름</Label>
        <Input placeholder="예: 만기 안내 도우미" value={name} onChange={(e) => setName(e.target.value)} />
      </div>
      <div className="space-y-1.5">
        <Label>하는 일</Label>
        <Textarea rows={4} value={text} onChange={(e) => setText(e.target.value)}
          placeholder="예: 이번 달 만기 도래 여신을 조회해서 안내문 초안을 만들고, 보내기 전에 나한테 물어봐" />
      </div>
      <div className="flex justify-between">
        <Button variant="ghost" disabled={!name.trim() || blank.isPending} onClick={() => blank.mutate()}>설명 없이 빈 에이전트로 시작</Button>
        <Button size="lg" disabled={!name.trim() || !text.trim() || draft.isPending || !catalog} onClick={() => draft.mutate()}>
          {draft.isPending ? '초안 만드는 중…' : '초안 만들기'}
        </Button>
      </div>
    </Panel>
  )
}

function NewWorkflow() {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [name, setName] = useState('')
  const usable = useQuery({ queryKey: ['agents', 'usable'], queryFn: () => api.agents.list('usable') }).data
  const create = useMutation({
    mutationFn: () => api.workflows.create(name),
    onSuccess: (w) => { qc.invalidateQueries({ queryKey: ['workflows'] }); navigate(`/workflows/${w.id}`) },
    onError: (e) => toast.error(errorMessage(e)),
  })
  return (
    <Panel className="space-y-4">
      <p className="text-sm text-muted-foreground">
        워크플로의 칸은 게시한 에이전트(버전 고정)·사람 확인·값에 따라 나누기 세 가지예요.
        지금 이을 수 있는 에이전트는 <b className="text-foreground">{usable?.length ?? 0}개</b>예요. 편집기에서 말로 설명해 초안을 통째로 만들 수도 있어요.
      </p>
      <div className="flex gap-2">
        <Input placeholder="예: 만기 안내 일괄 발송" value={name} onChange={(e) => setName(e.target.value)} />
        <Button size="lg" disabled={!name.trim() || create.isPending} onClick={() => create.mutate()}>워크플로 만들기</Button>
      </div>
    </Panel>
  )
}

// 템플릿 고르기: 관리자가 올린 추천 템플릿, 또는 다른 직원이 공개한 에이전트를 복사해 내 초안으로
function FromTemplate() {
  const [source, setSource] = useState<'template' | 'agent'>('template')
  return (
    <Panel className="space-y-4">
      <Tabs value={source} onValueChange={(v) => setSource(v as typeof source)}>
        <TabsList variant="line">
          <TabsTrigger value="template">추천 템플릿</TabsTrigger>
          <TabsTrigger value="agent">공개된 에이전트 복사</TabsTrigger>
        </TabsList>
      </Tabs>
      {source === 'template' ? <TemplatePicker /> : <AgentPicker />}
    </Panel>
  )
}

function TemplatePicker() {
  const done = useCreateAgent()
  const q = useQuery({ queryKey: ['templates'], queryFn: api.templates.list })
  const [from, setFrom] = useState<AgentTemplate | null>(null)
  const [name, setName] = useState('')
  const create = useMutation({
    mutationFn: () => api.agents.create({ name, description: from!.description ?? undefined, from_template_id: from!.id }),
    ...done(),
  })
  return (
    <>
      <QueryStatus query={q} kind="cards" />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-3">
        {q.data?.map((t) => (
          <button key={t.id} type="button" disabled={!t.ready} onClick={() => { setFrom(t); setName(t.name) }}
            className={cn('rounded-xl border bg-card p-4 text-left transition enabled:hover:border-input enabled:hover:shadow-md disabled:cursor-not-allowed disabled:opacity-60',
              from?.id === t.id && 'border-primary ring-3 ring-ring/20 hover:border-primary')}>
            <div className="flex items-center gap-2 font-bold">{t.name}{!t.ready && <Badge variant="secondary">준비 중</Badge>}</div>
            <div className="mt-0.5 line-clamp-2 text-xs text-muted-foreground">{t.description}</div>
            {t.example && <div className="mt-2 truncate rounded-md bg-muted px-2 py-1 text-xs text-muted-foreground">“{t.example}”</div>}
          </button>
        ))}
        {q.isSuccess && !q.data.length && <p className="text-sm text-muted-foreground">아직 관리자가 올린 템플릿이 없어요.</p>}
      </div>
      {from && (
        <div className="flex gap-2">
          <Input value={name} onChange={(e) => setName(e.target.value)} />
          <Button size="lg" disabled={!name.trim() || create.isPending} onClick={() => create.mutate()}>이 템플릿으로 시작</Button>
        </div>
      )}
    </>
  )
}

function AgentPicker() {
  const done = useCreateAgent()
  const q = useQuery({ queryKey: ['agents', 'usable'], queryFn: () => api.agents.list('usable') })
  const [from, setFrom] = useState<AgentSummary | null>(null)
  const [name, setName] = useState('')
  const copy = useMutation({
    mutationFn: () => api.agents.create({ name, description: from!.description ?? undefined, from_agent_id: from!.id }),
    ...done(),
  })
  return (
    <>
      <QueryStatus query={q} kind="cards" />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-3">
        {q.data?.map((a) => (
          <button key={a.id} type="button" onClick={() => { setFrom(a); setName(`${a.name} 사본`) }}
            className={cn('rounded-xl border bg-card p-4 text-left transition hover:border-input hover:shadow-md', from?.id === a.id && 'border-primary ring-3 ring-ring/20 hover:border-primary')}>
            <div className="font-bold">{a.name}</div>
            <div className="mt-0.5 line-clamp-2 text-xs text-muted-foreground">{a.description}</div>
            <div className="mt-2 text-xs text-muted-foreground">{SCOPE[a.scope]} · {a.owner.name} · v{a.latest_version_no}</div>
          </button>
        ))}
        {q.isSuccess && !q.data.length && <p className="text-sm text-muted-foreground">아직 쓸 수 있는 에이전트가 없어요.</p>}
      </div>
      {from && (
        <div className="flex gap-2">
          <Input value={name} onChange={(e) => setName(e.target.value)} />
          <Button size="lg" disabled={!name.trim() || copy.isPending} onClick={() => copy.mutate()}>복사해서 시작</Button>
        </div>
      )}
    </>
  )
}
