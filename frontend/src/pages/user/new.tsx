// 만들기 시작: 세 갈래 중 하나를 고른다.
// 1) AI로 생성 → draft-edit 로 초안을 받아 에이전트를 만들고, 빌더의 테스트·배포 단계로 간다
// 2) 워크플로로 잇기 → 고르는 즉시 빈 워크플로를 만들고 캔버스 편집기로 간다 (배포한 에이전트들을 순서대로 잇는다)
// 3) 템플릿 고르기 → 관리자 추천 템플릿이나 공개된 에이전트를 복사해 내 초안으로 만들고, 빌더 첫 단계로 간다
// ?pick=text|workflow|template 로 처음 고른 갈래를 정할 수 있다.
// 홈 입력창에서 오면 location.state.text 로 '하는 일'을 채우고, 템플릿 화면에서 오면 ?template=<id> 로 그 템플릿을 미리 고른다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, LayoutTemplate, MessageSquareText, Workflow } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { useLocation, useNavigate, useSearchParams } from 'react-router'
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
import { useNewWorkflow } from '@/features/workflow/use-new-workflow'
import { useT } from '@/lib/i18n'
import { cn, errorMessage, SCOPE } from '@/lib/utils'
import { DraftModelSelect } from '@/features/agents/nl-edit'
import { agentGlyph } from '@/features/agents/agent-glyph'
import { Tile } from '@/features/agents/agent-tile'

type Way = 'text' | 'workflow' | 'template'
const WAYS: { key: Way; title: string; body: string; icon: ReactNode; tone: string; badge?: string }[] = [
  { key: 'text', title: 'AI로 생성', body: '하는 일을 적어 주시면 시스템 프롬프트·모델·도구·서브에이전트를 알아서 채워 드려요', icon: <MessageSquareText />, tone: 'bg-tile-violet', badge: '추천' },
  { key: 'workflow', title: '워크플로로 잇기', body: '만들어 둔 에이전트들을 순서대로 이어 일을 자동으로 넘겨요', icon: <Workflow />, tone: 'bg-tile-green' },
  { key: 'template', title: '템플릿 고르기', body: '관리자가 추천한 템플릿이나 다른 직원이 공개한 에이전트에서 시작해요', icon: <LayoutTemplate />, tone: 'bg-tile-orange' },
]

export default function NewPage() {
  const t = useT()
  const [params, setParams] = useSearchParams()
  const { can } = useCan()
  const ways = WAYS.filter((w) => can(`new.${w.key}`)) // 화면 권한 new.text · new.workflow · new.template
  const way = ways.find((w) => w.key === params.get('pick'))?.key ?? null
  const newWorkflow = useNewWorkflow()
  const pick = (w: Way) => (w === 'workflow' ? newWorkflow.mutate() : setParams({ pick: w }, { replace: true }))

  return (
    <div className="mx-auto max-w-5xl pb-14">
      <PageHeader title={t('새로 만들기')} description={t('무엇을, 어떻게 만들까요? 어떤 방법이든 만든 뒤에 얼마든지 바꿀 수 있어요.')} />
      <div className="grid grid-cols-3 gap-3.5 px-8">
        {!ways.length && <p className="col-span-full text-muted-foreground">{t('만들 수 있는 방법이 없어요. 관리자에게 화면 권한을 요청해 주세요.')}</p>}
        {ways.map((w) => (
          <button key={w.key} type="button" disabled={w.key === 'workflow' && newWorkflow.isPending} onClick={() => pick(w.key)}
            className={cn('group flex flex-col gap-2.5 rounded-[14px] border bg-card p-5 text-left transition hover:border-input hover:shadow-sm',
              way === w.key && 'border-primary bg-accent/30 ring-1 ring-primary hover:border-primary')}>
            <span className={cn('mb-1 grid size-[42px] place-items-center rounded-[10px] text-white [&_svg]:size-5', w.tone)}>{w.icon}</span>
            <span className="flex items-center gap-2 text-[17px] font-bold tracking-tight">{t(w.title)}{w.badge && <Badge className="bg-accent text-accent-foreground">{t(w.badge)}</Badge>}</span>
            <span className="min-h-11 text-[13px] leading-relaxed text-muted-foreground">{t(w.body)}</span>
            <span className="mt-auto inline-flex items-center gap-1 pt-1.5 text-[13px] font-semibold text-accent-foreground">
              {w.key === 'workflow' && newWorkflow.isPending ? t('만드는 중…') : way === w.key ? t('고름') : t('시작하기')}<ArrowRight className="size-[15px] transition-transform group-hover:translate-x-0.5" />
            </span>
          </button>
        ))}
      </div>
      <div className="mt-5 px-8">
        {way === 'text' && <FromText />}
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
  const t = useT()
  const catalog = useCatalog().data
  const done = useCreateAgent()
  const location = useLocation()
  const [name, setName] = useState('')
  const [text, setText] = useState(() => (location.state as { text?: unknown } | null)?.text?.toString() ?? '') // 홈 입력창에서 넘어온 글
  const [model, setModel] = useState<string>()
  const empty = { name, system_prompt: '', model_id: catalog?.default_model ?? null, tools: [], subagents: [], middleware: [] }

  const draft = useMutation({
    mutationFn: async () => {
      const r = await api.agents.draftEdit({ spec: empty, instruction: text, model_id: model })
      return api.agents.create({ name, description: text.split('\n')[0], draft_spec: r.spec })
    },
    ...done('test'),
  })
  const blank = useMutation({ mutationFn: () => api.agents.create({ name }), ...done() })

  return (
    <Panel className="space-y-4 rounded-[14px]">
      <div className="space-y-1.5">
        <Label>{t('이름')}</Label>
        <Input placeholder={t('예: 내규 안내 도우미')} value={name} onChange={(e) => setName(e.target.value)} />
      </div>
      <div className="space-y-1.5">
        <Label>{t('하는 일')}</Label>
        <Textarea rows={5} className="bg-surface-2" value={text} onChange={(e) => setText(e.target.value)}
          placeholder={t('예: 내규에서 근거를 찾아 답하고, 고객 안내 메일 초안을 쓰면 보내기 전에 나한테 물어봐')} />
      </div>
      <DraftModelSelect value={model} onChange={setModel} />
      <div className="flex justify-between">
        <Button variant="ghost" disabled={!name.trim() || blank.isPending} onClick={() => blank.mutate()}>{t('설명 없이 빈 에이전트로 시작')}</Button>
        <Button size="lg" disabled={!name.trim() || !text.trim() || draft.isPending || !catalog} onClick={() => draft.mutate()}>
          {draft.isPending ? t('초안 만드는 중…') : t('초안 만들기')}
        </Button>
      </div>
    </Panel>
  )
}

// 템플릿 고르기: 관리자가 올린 추천 템플릿, 또는 다른 직원이 공개한 에이전트를 복사해 내 초안으로
function FromTemplate() {
  const t = useT()
  const [source, setSource] = useState<'template' | 'agent'>('template')
  return (
    <Panel className="space-y-4 rounded-[14px]">
      <Tabs value={source} onValueChange={(v) => setSource(v as typeof source)}>
        <TabsList variant="line">
          <TabsTrigger value="template">{t('추천 템플릿')}</TabsTrigger>
          <TabsTrigger value="agent">{t('공개된 에이전트 복사')}</TabsTrigger>
        </TabsList>
      </Tabs>
      {source === 'template' ? <TemplatePicker /> : <AgentPicker />}
    </Panel>
  )
}

function TemplatePicker() {
  const t = useT()
  const done = useCreateAgent()
  const [params] = useSearchParams()
  const q = useQuery({ queryKey: ['templates'], queryFn: api.templates.list })
  const [picked, setFrom] = useState<AgentTemplate | null>(null)
  const [typed, setName] = useState<string | null>(null)
  const preset = Number(params.get('template')) // 템플릿 화면에서 고르고 왔으면 그 템플릿을 미리 고른다
  const from = picked ?? q.data?.find((tpl) => tpl.id === preset && tpl.ready) ?? null
  const name = typed ?? from?.name ?? ''
  const create = useMutation({
    mutationFn: () => api.agents.create({ name, description: from!.description ?? undefined, from_template_id: from!.id }),
    ...done(),
  })
  return (
    <>
      <QueryStatus query={q} kind="cards" />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-3">
        {q.data?.map((tpl) => (
          <button key={tpl.id} type="button" disabled={!tpl.ready} onClick={() => { setFrom(tpl); setName(tpl.name) }}
            className={cn('rounded-[14px] border bg-card p-4 text-left transition enabled:hover:border-input disabled:cursor-not-allowed disabled:opacity-60',
              from?.id === tpl.id && 'border-primary bg-accent/30 ring-1 ring-primary hover:border-primary')}>
            <Tile id={tpl.id} icon={LayoutTemplate} size="sm" className="mb-3" />
            <div className="flex items-center gap-2 font-bold">{tpl.name}{!tpl.ready && <Badge variant="secondary">{t('준비 중')}</Badge>}</div>
            <div className="mt-0.5 line-clamp-2 text-xs text-muted-foreground">{tpl.description}</div>
            {tpl.example && <div className="mt-2 truncate rounded-md bg-surface-2 px-2 py-1 text-xs text-muted-foreground">“{tpl.example}”</div>}
          </button>
        ))}
        {q.isSuccess && !q.data.length && <p className="text-sm text-muted-foreground">{t('아직 관리자가 올린 템플릿이 없어요.')}</p>}
      </div>
      {from && (
        <div className="flex gap-2">
          <Input value={name} onChange={(e) => setName(e.target.value)} />
          <Button size="lg" disabled={!name.trim() || create.isPending} onClick={() => create.mutate()}>{t('이 템플릿으로 시작')}</Button>
        </div>
      )}
    </>
  )
}

function AgentPicker() {
  const t = useT()
  const done = useCreateAgent()
  const q = useQuery({ queryKey: ['agents', 'usable'], queryFn: () => api.agents.usable() })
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
          <button key={a.id} type="button" onClick={() => { setFrom(a); setName(t('{name} 사본', { name: a.name })) }}
            className={cn('rounded-[14px] border bg-card p-4 text-left transition hover:border-input', from?.id === a.id && 'border-primary bg-accent/30 ring-1 ring-primary hover:border-primary')}>
            <Tile id={a.id} icon={agentGlyph(a.name, a.description)} size="sm" className="mb-3" />
            <div className="font-bold">{a.name}</div>
            <div className="mt-0.5 line-clamp-2 text-xs text-muted-foreground">{a.description}</div>
            <div className="mt-2 text-xs text-muted-foreground">{t(SCOPE[a.scope])} · {a.owner.name}</div>
          </button>
        ))}
        {q.isSuccess && !q.data.length && <p className="text-sm text-muted-foreground">{t('아직 쓸 수 있는 에이전트가 없어요.')}</p>}
      </div>
      {from && (
        <div className="flex gap-2">
          <Input value={name} onChange={(e) => setName(e.target.value)} />
          <Button size="lg" disabled={!name.trim() || copy.isPending} onClick={() => copy.mutate()}>{t('복사해서 시작')}</Button>
        </div>
      )}
    </>
  )
}
