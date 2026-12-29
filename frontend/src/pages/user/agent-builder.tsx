// 에이전트 편집 (피그마 U06): 왼쪽 에이전트 목록 · 가운데 설정 카드(시스템 프롬프트·서브에이전트·모델·도구·미들웨어·지식) · 오른쪽 AI 수정/테스트/설정.
// 도구 '+ 추가'는 도구 추가 창(U07). 설정 저장과 사용 가능 저장을 각각 지원한다. 고른 값은 카탈로그(GET /api/catalog)에서 온다.
// 오른쪽은 테스트 탭부터 연다 (새로 만든 직후 ?step=test 로 와도 같다).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { LucideIcon } from 'lucide-react'
import {
  BookOpen, ChevronRight, Cpu, LayoutTemplate, Layers, Play, Plug, Plus, RotateCcw, Search, Share2, ShieldCheck, SlidersHorizontal, Sparkles, Trash2, UserRoundX, UsersRound, Wrench, X,
} from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { Link, NavLink, useNavigate, useParams } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCan, useCatalog, useMe, useStartChat } from '@/api/hooks'
import type { AgentDetail, AgentSpec, Catalog } from '@/api/types'
import { meApi } from '@/api/me'
import { LoadError, QueryStatus } from '@/components/layout'
import { useCrumb } from '@/components/shell'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import { AGENT_TABS, useAgentLists, type AgentView } from '@/features/agents/agent-lists'
import { agentGlyph } from '@/features/agents/agent-glyph'
import { StatusPill, Tile } from '@/features/agents/agent-tile'
import { ToolTile } from '@/features/templates/template-icon'
import { NlEdit } from '@/features/agents/nl-edit'
import { ApprovalPanel, KnowledgeStep, ModelParamsPanel, SafetyStep, TeamStep, ToolBrowser } from '@/features/agents/spec-steps'
import { ChatPanel } from '@/features/chat/chat-panel'
import { ConnectionNotice } from '@/features/connections/connection-notice'
import { KoreanOnly, useT } from '@/lib/i18n'
import { cn, errorMessage, formatTime, SCOPE } from '@/lib/utils'

interface Draft {
  name: string
  description: string | null
  draft_spec: AgentSpec
}

type Side = 'ai' | 'test' | 'settings'
type Picker = 'tools' | 'team' | 'middleware' | 'knowledge' | null

const NO_PROMPT = '시스템 프롬프트를 적어 주세요. 비어 있으면 저장할 수 없어요.'
const toDraft = (a: AgentDetail): Draft => ({ name: a.name, description: a.description, draft_spec: a.draft_spec })

export default function AgentBuilderPage() {
  const agentId = Number(useParams().agentId)
  const catalogQuery = useCatalog()
  const catalog = catalogQuery.data
  const q = useQuery({ queryKey: ['agent', agentId], queryFn: () => api.agents.get(agentId), retry: false })
  const agent = q.data
  useCrumb(agent?.name)

  let body: ReactNode
  if (q.error) body = <LoadError message={errorMessage(q.error)} back="/agents" onRetry={q.refetch} />
  else if (agent && !agent.can_manage) body = <ReadOnlyAgent agent={agent} />
  else if (catalogQuery.error) body = <LoadError message={errorMessage(catalogQuery.error)} back="/agents" onRetry={catalogQuery.refetch} />
  else if (!agent || !catalog) body = <QueryStatus query={{ ...q, isPending: true }} kind="page" />
  else body = <Builder key={agent.id} agent={agent} catalog={catalog} blockedReason={agent.edit_block_reason} />

  return (
    <div className="@container flex h-full min-h-0">
      <AgentRail currentId={agentId} />
      <div className="min-w-0 flex-1">{body}</div>
    </div>
  )
}

// 왼쪽 에이전트 목록 (넓을 때만). 탭·검색은 이 화면 안에서만
function AgentRail({ currentId }: { currentId: number }) {
  const t = useT()
  const { can } = useCan()
  const { query, lists } = useAgentLists()
  const [view, setView] = useState<AgentView>(AGENT_TABS[0].key)
  const [text, setText] = useState('')
  const q = text.trim().toLowerCase()
  const items = (lists[view] ?? []).filter((a) => !q || a.name.toLowerCase().includes(q))
  return (
    <aside className="hidden w-[248px] shrink-0 flex-col border-r bg-sidebar @[1150px]:flex">
      <div className="flex items-center justify-between px-4 pt-4 pb-3">
        <h2 className="text-lg font-bold tracking-tight">{t('에이전트')}</h2>
        {can('new') && (
          <Button variant="outline" size="icon-sm" asChild title={t('새로 만들기')}>
            <Link to="/new" aria-label={t('새로 만들기')}><Plus /></Link>
          </Button>
        )}
      </div>
      <div className="space-y-2.5 px-4 pb-3">
        <div className="relative">
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <Input className="h-9 bg-surface-2 pl-9 text-[13px]" placeholder={t('에이전트 검색')} value={text} onChange={(e) => setText(e.target.value)} aria-label={t('에이전트 검색')} />
        </div>
        <div role="tablist" className="flex rounded-lg bg-surface-2 p-1">
          {AGENT_TABS.map((tab) => (
            <button key={tab.key} type="button" role="tab" aria-selected={tab.key === view} onClick={() => setView(tab.key)}
              className={cn('flex-1 truncate rounded-md px-1.5 py-1 text-xs text-muted-foreground', tab.key === view && 'bg-card font-semibold text-foreground shadow-xs')}>
              {t(tab.label)}
            </button>
          ))}
        </div>
      </div>
      <nav className="min-h-0 flex-1 space-y-1 overflow-y-auto px-2.5">
        {query.isPending && <p className="px-2 py-3 text-xs text-muted-foreground">{t('불러오는 중…')}</p>}
        {query.isError && <p className="px-2 py-3 text-xs text-destructive">{t('목록을 불러오지 못했어요.')}</p>}
        {query.isSuccess && !items.length && <p className="px-2 py-3 text-xs text-muted-foreground">{q ? t('맞는 에이전트가 없어요.') : t('없어요.')}</p>}
        {items.map((a) => (
          <NavLink key={a.id} to={`/agents/${a.id}`}
            className={cn('flex items-center gap-2.5 rounded-[10px] border border-transparent px-2 py-2 hover:bg-surface-3/60',
              a.id === currentId && 'border-border bg-surface-3 hover:bg-surface-3')}>
            <Tile id={a.id} icon={agentGlyph(a.name, a.description)} size="sm" />
            <span className="grid min-w-0 leading-tight">
              <span className="truncate text-sm font-medium">{a.name}</span>
              <span className="truncate text-xs text-muted-foreground">{a.version ? t('저장됨') : t('초안')} · {formatTime(a.updated_at)}</span>
            </span>
          </NavLink>
        ))}
      </nav>
      {can('templates') && (
        <div className="p-3">
          <Link to="/templates" className="flex h-10 items-center gap-2 rounded-[10px] border bg-card px-3 text-[13px] hover:bg-muted">
            <LayoutTemplate className="size-4 text-muted-foreground" aria-hidden />
            <span className="flex-1">{t('템플릿 둘러보기')}</span>
            <ChevronRight className="size-4 text-muted-foreground" aria-hidden />
          </Link>
        </div>
      )}
    </aside>
  )
}

function ReadOnlyAgent({ agent }: { agent: AgentDetail }) {
  const t = useT()
  const qc = useQueryClient()
  const { can } = useCan()
  const navigate = useNavigate()
  const [copyOpen, setCopyOpen] = useState(false)
  const pendingShare = agent.versions.length > 0 && !agent.can_request_share
  const [copyName, setCopyName] = useState(`${agent.name} 사본`)
  const copy = useMutation({
    mutationFn: () => api.agents.create({ name: copyName.trim(), description: agent.description ?? undefined, from_agent_id: agent.id }),
    onSuccess: (created) => {
      qc.invalidateQueries({ queryKey: ['agents'] })
      setCopyOpen(false)
      toast.success(t('내 에이전트로 복사했어요.'))
      navigate(`/agents/${created.id}`)
    },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const promotion = useMutation({
    mutationFn: () => api.agents.requestShare(agent.id, { requested_scope: 'company' }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['agent', agent.id] })
      qc.invalidateQueries({ queryKey: ['share-requests'] })
      toast.success(t('소속 팀장에게 전사 공유 승인을 요청했습니다.'))
    },
    onError: (e) => toast.error(errorMessage(e)),
  })
  return (
    <div className="mx-auto max-w-2xl px-8 py-10">
      <section className="rounded-[14px] border bg-card p-6">
        <div className="flex items-start gap-4">
          <Tile id={agent.id} icon={agentGlyph(agent.name, agent.description)} size="lg" />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-[22px] font-bold tracking-tight">{agent.name}</h1>
              <span className="rounded-full border bg-surface-2 px-2.5 py-0.5 text-xs">{t(SCOPE[agent.scope])}</span>
            </div>
            <p className="mt-1 text-[13px] text-muted-foreground">{t('만든 사람 {name}', { name: agent.owner.name })} · {formatTime(agent.updated_at)}</p>
          </div>
        </div>
        {agent.description && <p className="mt-4 text-sm text-strong">{agent.description}</p>}
        <div className="mt-5 flex gap-2">
          {agent.latest_version_no && <ChatButton agentId={agent.id}>{t('대화하기')}</ChatButton>}
          {agent.latest_version_no && can('new') && <Button variant="outline" onClick={() => setCopyOpen(true)}>{t('내 에이전트로 복사해 수정')}</Button>}
          {agent.scope === 'dept' && agent.can_request_share &&
            <Button variant="outline" disabled={promotion.isPending} onClick={() => promotion.mutate()}>{t('전사 공유 요청')}</Button>}
        </div>
        {pendingShare && <p className="mt-3 rounded-lg bg-warning/10 px-3 py-2 text-sm text-warning">{t('공유 승인 대기 중에는 원본 설정을 바꿀 수 없어요. 승인이 끝나면 만든 사람과 관리자가 다시 수정할 수 있어요.')}</p>}
      </section>
      <Dialog open={copyOpen} onOpenChange={setCopyOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('내 에이전트로 복사')}</DialogTitle>
            <DialogDescription>{t('공유된 원본은 그대로 유지되고, 복사본을 수정할 수 있어요.')}</DialogDescription>
          </DialogHeader>
          <Input aria-label={t('에이전트 이름')} value={copyName} onChange={(e) => setCopyName(e.target.value)} maxLength={120} />
          <DialogFooter>
            <Button variant="outline" onClick={() => setCopyOpen(false)}>{t('취소')}</Button>
            <Button disabled={!copyName.trim() || copy.isPending} onClick={() => copy.mutate()}>{copy.isPending ? t('복사하는 중…') : t('복사 후 수정')}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

function Builder({ agent, catalog, blockedReason }: { agent: AgentDetail; catalog: Catalog; blockedReason?: string | null }) {
  const t = useT()
  const agentId = agent.id
  const qc = useQueryClient()
  const { can } = useCan()
  const [side, setSide] = useState<Side>('test') // 시안처럼 테스트 탭부터
  const [picker, setPicker] = useState<Picker>(null)
  const [draft, setDraft] = useState<Draft>(() => toDraft(agent)) // 화면에서 고치는 초안 (저장 전까지 서버 값과 따로)
  const [dirty, setDirty] = useState(false)
  const [dialog, setDialog] = useState<'publish' | 'share' | 'template' | 'stop-share' | 'delete' | null>(null)
  const navigate = useNavigate()
  const [note, setNote] = useState('')
  const [shareScope, setShareScope] = useState<'dept' | 'company'>('dept')
  const [testRound, setTestRound] = useState(0) // 올리면 시험 대화를 새로 시작

  const edit = (d: Partial<Draft>) => {
    setDraft((cur) => ({ ...cur, ...d }))
    setDirty(true)
  }
  const spec = draft.draft_spec
  const noPrompt = !spec.system_prompt.trim() // 비어 있으면 에이전트가 할 일을 몰라 저장(게시)을 막고 빨갛게 표시한다
  const setSpec = (s: AgentSpec) => edit({ draft_spec: s })

  const onSaved = (a: AgentDetail) => {
    qc.setQueryData(['agent', agentId], a)
    qc.invalidateQueries({ queryKey: ['agents'] })
    setDirty(false)
  }
  const saveDraft = () => api.agents.saveDraft(agentId, { ...draft, draft_spec: { ...draft.draft_spec, name: draft.name } })
  const save = useMutation({
    mutationFn: saveDraft,
    onSuccess: (a) => { onSaved(a); toast.success(t('초안을 저장했어요.')) },
    onError: (e) => toast.error(errorMessage(e)),
  })
  // 저장 안 한 변경이 있으면 먼저 저장 (배포·테스트는 저장된 초안으로 돈다)
  const saveIfDirty = async () => {
    if (dirty) onSaved(await saveDraft())
  }
  const publish = useMutation({
    mutationFn: async () => { await saveIfDirty(); return api.agents.publish(agentId, {}) },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['agent', agentId] })
      qc.invalidateQueries({ queryKey: ['agents'] })
      setDialog(null)
      setNote('')
      toast.success(t('저장했어요. 이제 대화에서 쓸 수 있어요.'))
    },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const share = useMutation({
    mutationFn: () => api.agents.requestShare(agentId, { requested_scope: shareScope, comment: note || undefined }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['agent', agentId] })
      qc.invalidateQueries({ queryKey: ['share-requests'] })
      setDialog(null); setNote(''); toast.success(t('공유 승인을 요청했어요.'))
    },
    onError: (e) => toast.error(errorMessage(e)),
  })

  // 내 에이전트를 템플릿으로 (POST /api/agents/:id/template): 서버는 내가 만든 active 에이전트이고 배포한 판이 있을 때만 받는다.
  // 마지막 배포 판으로 꺼진 템플릿을 만들고, 관리자가 켜야 템플릿 목록에 나온다.
  const me = useMe().data
  const canTemplate = !!me && agent.owner.id === me.id && agent.status === 'active' && !!agent.latest_version_no
  const toTemplate = useMutation({
    mutationFn: () => meApi.templates.fromAgent(agentId),
    onSuccess: () => { setDialog(null); toast.success(t('템플릿으로 등록했어요. 관리자가 켜면 템플릿 목록에 나와요.')) },
    onError: (e) => toast.error(errorMessage(e)),
  })

  // 에이전트 삭제: 게시 버전·공유 기록까지 지운다. 워크플로나 다른 에이전트가 쓰고 있으면 서버가 409 로 막는다
  const remove = useMutation({
    mutationFn: () => api.agents.remove(agentId),
    onSuccess: () => {
      setDialog(null)
      qc.removeQueries({ queryKey: ['agent', agentId] })
      qc.invalidateQueries({ queryKey: ['agents'] })
      toast.success(t('에이전트를 삭제했어요.'))
      navigate('/agents', { replace: true })
    },
    onError: (e) => toast.error(errorMessage(e)),
  })

  // 공유 그만하기: 관리할 수 있는 사람(전사는 관리자, 부서는 부서장)만. 만든 사람만 쓰게 되어 이 화면을 더 못 볼 수 있어 목록으로 간다
  const stopShare = useMutation({
    mutationFn: () => api.agents.stopShare(agentId),
    onSuccess: () => {
      setDialog(null)
      qc.removeQueries({ queryKey: ['agent', agentId] })
      qc.invalidateQueries({ queryKey: ['agents'] })
      toast.success(t('공유를 그만뒀어요.'))
      navigate('/agents', { replace: true })
    },
    onError: (e) => toast.error(errorMessage(e)),
  })

  const canEdit = can('agents.edit') && !blockedReason
  const modelId = spec.model_id ?? catalog.default_model
  const model = catalog.models.find((m) => m.id === modelId)
  const tools = spec.tools.map((id) => catalog.tools.find((tl) => tl.id === id) ?? { id, display_name: id, description: t('카탈로그에 없는 도구'), effect: 'read' as const, needs_approval: false })
  const mates = spec.subagents.map((s) => {
    if (typeof s === 'string') return catalog.subagents.find((x) => x.id === s) ?? { id: s, label: s, description: '', tools: [] }
    const agent = catalog.published_agents.find((x) => x.id === s.agent_id)
    return { id: `agent-${s.agent_id}`, label: `${s.name ?? agent?.name ?? s.agent_id} v${s.version_no}`, description: s.description ?? agent?.description ?? '', tools: agent?.tools ?? [] }
  })
  // 목록에 없는 키(예전에 고르던 사용자 기억처럼 이제 항상 켜지는 것)는 보이지 않는다. 서버도 건너뛴다
  const middleware = spec.middleware.flatMap((m) => { const o = catalog.middleware.find((x) => x.key === m.key); return o ? [{ ...m, label: o.label }] : [] })
  const knowledgeTool = catalog.tools.some((tl) => tl.uses_knowledge && spec.tools.includes(tl.id))
  // 공유 안내: 고정한 개인 문서는 공유받은 사람이 실행하면 그 사람에게 보이는 것만 검색된다 (서버가 실행자 기준으로 거른다)
  const knowledgeDocs = useQuery({ queryKey: ['documents', ''], queryFn: () => api.documents(''), enabled: dialog === 'share' && !!spec.knowledge?.length })
  const personalDocs = knowledgeDocs.data?.filter((d) => d.scope === 'personal' && spec.knowledge?.includes(d.id)).length ?? 0
  const status = dirty ? t('저장 안 한 변경') : agent.has_unpublished_changes ? t('대화에 반영 안 한 변경') : t('저장됨')
  const setTools = (ids: string[]) => setSpec({ ...spec, tools: ids, interrupt_on: spec.interrupt_on?.filter((id) => ids.includes(id)) })

  return (
    <div className="flex h-full min-h-0">
      {/* 가운데: 설정 카드 */}
      <div className="@container/center min-w-0 flex-1 overflow-y-auto">
        <div className="sticky top-0 z-10 flex flex-wrap items-center justify-end gap-2 border-b bg-background/90 px-6 py-2.5 backdrop-blur">
          <span className="mr-auto inline-flex items-center gap-1.5 text-xs text-muted-foreground">
            <i aria-hidden className={cn('size-1.5 rounded-full', dirty ? 'bg-warning' : 'bg-success')} />{status}
          </span>
          {can('agents.share') && agent.can_request_share &&
            <Button variant="ghost" size="icon-sm" title={t('공유 요청', undefined, '단추')} aria-label={t('공유 요청', undefined, '단추')} disabled={!agent.latest_version_no} onClick={() => setDialog('share')}><Share2 /></Button>}
          {canTemplate &&
            <Button variant="ghost" size="icon-sm" title={t('템플릿으로 등록')} aria-label={t('템플릿으로 등록')} onClick={() => setDialog('template')}><LayoutTemplate /></Button>}
          {canEdit && agent.scope !== 'personal' &&
            <Button variant="ghost" size="icon-sm" title={t('공유 그만하기')} aria-label={t('공유 그만하기')} onClick={() => setDialog('stop-share')}><UserRoundX /></Button>}
          {canEdit &&
            <Button variant="ghost" size="icon-sm" title={t('에이전트 삭제')} aria-label={t('에이전트 삭제')} onClick={() => setDialog('delete')}><Trash2 /></Button>}
          {canEdit && <Button variant="outline" size="sm" disabled={!dirty || save.isPending} onClick={() => save.mutate()}>{t('임시 저장')}</Button>}
          {canEdit && can('agents.publish') && <Button size="sm" disabled={noPrompt} title={noPrompt ? t(NO_PROMPT) : undefined} onClick={() => setDialog('publish')}>{t('저장하기')}</Button>}
        </div>

        <div className="mx-auto max-w-[760px] space-y-4 px-6 py-6">
          {blockedReason && <p className="rounded-lg bg-warning/10 px-3 py-2 text-sm text-warning">{blockedReason}</p>}
          <header className="flex items-start gap-4">
            <Tile id={agent.id} icon={agentGlyph(draft.name, draft.description)} size="lg" />
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <Input aria-label={t('에이전트 이름')} className="h-9 w-auto min-w-40 max-w-md flex-1 border-transparent bg-transparent px-1.5 text-[22px] font-bold tracking-tight shadow-none hover:border-input focus-visible:bg-card md:text-[22px]"
                  value={draft.name} onChange={(e) => edit({ name: e.target.value })} disabled={!canEdit} />
                {agent.status === 'disabled' && <StatusPill tone="muted">{t('꺼짐')}</StatusPill>}
                <span className="rounded-full border bg-surface-2 px-2.5 py-0.5 text-xs">{t(SCOPE[agent.scope])}</span>
              </div>
              <Input aria-label={t('한 줄 설명')} placeholder={t('한 줄 설명 (목록에 보여요)')} disabled={!canEdit}
                className="mt-0.5 h-7 border-transparent bg-transparent px-1.5 text-[13px] text-muted-foreground shadow-none hover:border-input focus-visible:bg-card md:text-[13px]"
                value={draft.description ?? ''} onChange={(e) => edit({ description: e.target.value || null })} />
            </div>
          </header>

          {/* 시스템 프롬프트 */}
          <Card>
            <div className="mb-3 flex items-start justify-between gap-3">
              <div>
                <p className="text-[11px] font-medium tracking-[0.08em] text-accent-foreground uppercase">Instructions</p>
                <h2 className="text-base font-bold">{t('시스템 프롬프트')}</h2>
              </div>
              <button type="button" onClick={() => setSide('ai')} className="inline-flex h-6 items-center gap-1 rounded-full bg-accent px-2.5 text-xs font-medium text-accent-foreground hover:opacity-80">
                <Sparkles className="size-3" aria-hidden />{t('AI로 다듬기')}
              </button>
            </div>
            <Textarea rows={11} disabled={!canEdit} value={spec.system_prompt} onChange={(e) => setSpec({ ...spec, system_prompt: e.target.value })}
              placeholder={t('에이전트가 할 일과 꼭 지킬 규칙을 적어요.')} aria-label={t('시스템 프롬프트')} aria-invalid={noPrompt || undefined}
              className={cn('min-h-56 resize-y rounded-[10px] border bg-surface-2 p-4 font-mono text-[13px] leading-relaxed',
                noPrompt && 'border-destructive focus-visible:ring-destructive/30')} />
            <div className="mt-2.5 flex justify-between text-xs text-muted-foreground">
              {noPrompt
                ? <span role="alert" className="text-destructive">{t(NO_PROMPT)}</span>
                : <span>{t('에이전트가 할 일과 꼭 지킬 규칙을 적어요.')}</span>}
              <span className="tabular-nums">{t('{n}자', { n: spec.system_prompt.length.toLocaleString() })}</span>
            </div>
          </Card>

          <div className="grid gap-4 @[560px]/center:grid-cols-2">
            {/* 서브에이전트 */}
            <Card>
              <CardHead icon={UsersRound} title={t('서브에이전트')} sub={t('일을 나눠 맡을 에이전트')}
                action={canEdit && <Button variant="outline" size="icon-sm" title={t('서브에이전트 고르기')} aria-label={t('서브에이전트 고르기')} onClick={() => setPicker('team')}><Plus /></Button>} />
              {mates.length ? (
                <div className="mt-3 flex flex-wrap gap-1.5">
                  {mates.map((m) => (
                    <span key={m.id} title={m.description} className="inline-flex h-6 items-center gap-1.5 rounded-full bg-accent px-2.5 text-xs font-medium text-accent-foreground">
                      <i aria-hidden className="size-1.5 rounded-full bg-primary" />{m.label}
                    </span>
                  ))}
                </div>
              ) : <Empty>{t('없음 · 메인 에이전트가 혼자 처리해요')}</Empty>}
            </Card>

            {/* 모델 */}
            <Card>
              <CardHead icon={Cpu} title={t('모델')} sub={t('에이전트가 쓰는 언어 모델')} />
              <Select value={modelId} disabled={!canEdit} onValueChange={(v) => v !== modelId && setSpec({ ...spec, model_id: v, model_params: undefined })}>
                <SelectTrigger className="mt-3 h-10 w-full bg-card" aria-label={t('모델')}><SelectValue /></SelectTrigger>
                <SelectContent>
                  {catalog.models.map((m) => (
                    <SelectItem key={m.id} value={m.id} disabled={m.available === false && m.id !== modelId}>
                      {m.label}{m.external ? t(' · 외부') : t(' · 사내')}{m.id === catalog.default_model ? t(' · 기본') : ''}{m.available === false ? t(' · 설정 없음') : ''}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {model && (
                <p className="mt-2 text-xs text-muted-foreground">
                  {model.external
                    ? (model.max_doc_grade == null ? t('외부 모델 · 사내 문서는 보내지 않아요.') : t('외부 모델 · {n}등급 문서까지만 보내요.', { n: model.max_doc_grade }))
                    : t('사내 모델 · 등급 문서도 다룰 수 있어요.')}
                  {model.params && <button type="button" className="ml-1 text-accent-foreground hover:underline" onClick={() => setSide('settings')}>{t('파라미터')}</button>}
                </p>
              )}
            </Card>
          </div>

          <div className="grid gap-4 @[560px]/center:grid-cols-2">
            {/* 도구 */}
            <Card>
              <CardHead icon={Wrench} title={t('도구')} sub={t('외부 시스템·사내 데이터 연결')}
                action={canEdit && <AddButton onClick={() => setPicker('tools')} />} />
              <div className="mt-3 space-y-2">
                {tools.map((tl) => {
                  const approval = tl.effect !== 'read' || tl.needs_approval || spec.interrupt_on?.includes(tl.id)
                  return (
                    <Row key={tl.id} tile={<ToolTile tool={tl} catalog={catalog} />} title={tl.display_name} sub={tl.description}
                      badge={approval && <StatusPill tone="warning" className="h-5 px-2 text-[11px]">{t('승인', undefined, '배지')}</StatusPill>}
                      onRemove={canEdit ? () => setTools(spec.tools.filter((id) => id !== tl.id)) : undefined} />
                  )
                })}
                {!tools.length && <Empty>{t('연결한 도구가 없어요')}</Empty>}
                <ConnectionNotice tools={[...spec.tools, ...mates.flatMap((m) => m.tools)]} />
              </div>
            </Card>

            {/* 미들웨어 */}
            <Card>
              <CardHead icon={Layers} title={t('미들웨어')} sub={t('실행 흐름 제어·보호')}
                action={canEdit && catalog.middleware.length > 0 && <AddButton onClick={() => setPicker('middleware')} />} />
              <div className="mt-3 space-y-2">
                {middleware.map((m) => (
                  <Row key={m.key} tile={<Tile id={m.key} icon={ShieldCheck} size="sm" />} title={m.label}
                    sub={Object.entries(m.params).map(([k, v]) => `${k} ${v}`).join(' · ') || undefined}
                    onRemove={canEdit ? () => setSpec({ ...spec, middleware: spec.middleware.filter((x) => x.key !== m.key) }) : undefined} />
                ))}
                {!middleware.length && <Empty>{t('더한 미들웨어가 없어요')}</Empty>}
                <p className="truncate pt-1 text-xs text-muted-foreground" title={t('권한 검사·문서 등급·개인정보 가리기·쓰기 전 승인은 늘 켜져 있어요.')}>{t('권한·문서 등급·개인정보·쓰기 승인은 늘 켜져 있어요.')}</p>
              </div>
            </Card>
          </div>

          {/* 지식 (시안에 없는 카드: 서버의 knowledge 설정을 쓰려고 둔다) */}
          <Card>
            <CardHead icon={BookOpen} title={t('지식')} sub={t('답할 때 참고할 사내 문서')}
              action={canEdit && <Button variant="outline" size="sm" onClick={() => setPicker('knowledge')}>{t('문서 고르기')}</Button>} />
            <p className="mt-3 text-[13px] text-strong">
              {spec.knowledge?.length ? t('사내 문서 검색은 고른 문서 안에서만 해요. 채팅에 붙인 파일은 따로 읽어요.') : t('고른 문서 없음 · 권한 안의 전체 사내 문서에서 찾아요.')}
            </p>
            {!knowledgeTool && <p className="mt-2 rounded-lg bg-warning/10 px-3 py-2 text-xs text-warning">{t('문서 검색 도구를 연결하지 않았어요. 도구에서 사내 문서 도구를 골라야 지식을 찾아 써요.')}</p>}
          </Card>
        </div>
      </div>

      {/* 오른쪽: AI 수정 · 테스트 · 설정 */}
      <aside className="flex w-[360px] shrink-0 flex-col border-l bg-card max-lg:hidden">
        <div role="tablist" className="flex shrink-0 gap-5 border-b px-5">
          {([['ai', 'AI 수정', Sparkles], ['test', '테스트', Play], ['settings', '설정', SlidersHorizontal]] as const).map(([key, label, Icon]) => (
            <button key={key} type="button" role="tab" aria-selected={side === key} onClick={() => setSide(key)}
              className={cn('-mb-px flex items-center gap-1.5 border-b-2 border-transparent py-3.5 text-sm text-muted-foreground hover:text-foreground',
                side === key && 'border-primary font-semibold text-foreground')}>
              <Icon className="size-4" aria-hidden />{t(label)}
            </button>
          ))}
        </div>

        {side === 'test' && (
          <div className="flex min-h-0 flex-1 flex-col">
            <div className="flex items-center gap-2 px-4 py-2.5 text-xs text-muted-foreground">
              {dirty ? t('고친 초안 · 보내면 저장해요') : t('저장한 초안으로 시험해요')}
              <Button variant="ghost" size="sm" className="ml-auto" onClick={() => setTestRound((n) => n + 1)}><RotateCcw /> {t('새로')}</Button>
            </div>
            <div className="min-h-0 flex-1">
              <KoreanOnly>
                <ChatPanel key={testRound} disabled={!canEdit} agentId={agentId} agentName={draft.name}
                  placeholder="테스트 메시지 입력…"
                  send={async (text, threadId) => {
                    await saveIfDirty()
                    return api.agents.testRun(agentId, { message: text, thread_id: threadId ?? undefined })
                  }}
                />
              </KoreanOnly>
            </div>
          </div>
        )}
        {side === 'ai' && (
          <div className="min-h-0 flex-1 overflow-y-auto p-5">
            <p className="mb-3 text-[13px] text-muted-foreground">{t('말로 요청하면 지금 초안을 고쳐 줘요. 확인한 뒤 저장을 눌러 주세요.')}</p>
            <NlEdit spec={spec} onApply={setSpec} />
          </div>
        )}
        {side === 'settings' && (
          <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-5">
            {model?.params ? <ModelParamsPanel spec={spec} model={model} onChange={setSpec} /> : <p className="text-[13px] text-muted-foreground">{t('이 모델은 조정할 파라미터가 없어요.')}</p>}
            <ApprovalPanel spec={spec} catalog={catalog} onChange={setSpec} />
            {agent.latest_version_no && <ChatButton agentId={agent.id}>{t('대화하기')}</ChatButton>}
          </div>
        )}
      </aside>

      {/* 고르기 창들 */}
      <ToolPicker open={picker === 'tools'} onOpenChange={(o) => setPicker(o ? 'tools' : null)} catalog={catalog} selected={spec.tools} onApply={setTools} />
      <PickerDialog open={picker === 'team'} onOpenChange={(o) => setPicker(o ? 'team' : null)} title={t('서브에이전트')} description={t('메인 에이전트가 맡길 일이 있는 서브에이전트만 골라요.')}>
        <TeamStep spec={spec} catalog={catalog} onChange={setSpec} agentId={agent.id} />
      </PickerDialog>
      <PickerDialog open={picker === 'middleware'} onOpenChange={(o) => setPicker(o ? 'middleware' : null)} title={t('미들웨어')} description={t('권한 검사·문서 등급·개인정보 가리기·쓰기 전 승인은 늘 켜져 있어요. 여기서는 더할 것만 골라요.')}>
        <SafetyStep spec={spec} catalog={catalog} onChange={setSpec} />
      </PickerDialog>
      <PickerDialog open={picker === 'knowledge'} onOpenChange={(o) => setPicker(o ? 'knowledge' : null)} title={t('지식 문서')} description={t('고른 문서 안에서만 찾아 답해요. 비워 두면 권한 안의 전체 사내 문서를 찾아요.')}>
        <KnowledgeStep spec={spec} catalog={catalog} onChange={setSpec} />
      </PickerDialog>

      <Dialog open={dialog === 'publish'} onOpenChange={(o) => setDialog(o ? 'publish' : null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('에이전트를 저장할까요?')}</DialogTitle>
            <DialogDescription>{t('지금 설정을 저장하면 대화와 워크플로에서 사용할 수 있어요.')}</DialogDescription>
          </DialogHeader>
          <DialogFooter><Button onClick={() => publish.mutate()} disabled={publish.isPending || noPrompt}>{t('저장하기')}</Button></DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={dialog === 'share'} onOpenChange={(o) => setDialog(o ? 'share' : null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('공유 요청', undefined, '단추')}</DialogTitle>
            <DialogDescription>{t('부서 공유는 우리 부서장이, 전사 공유는 관리자가 승인하면 다른 사람도 이 에이전트를 쓸 수 있어요.')}</DialogDescription>
          </DialogHeader>
          <Select value={shareScope} onValueChange={(v) => setShareScope(v as 'dept' | 'company')}>
            <SelectTrigger className="w-40"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="dept">{t('부서에 공유')}</SelectItem>
              <SelectItem value="company">{t('전사에 공유')}</SelectItem>
            </SelectContent>
          </Select>
          {personalDocs > 0 && (
            <p className="rounded-lg bg-warning/10 px-3 py-2 text-xs text-warning">
              {t('지식에 고른 개인 문서 {n}개는 공유받은 사람이 쓸 때 검색되지 않아요. 그 사람에게도 공유된 문서만 찾아요.', { n: personalDocs })}
            </p>
          )}
          <Textarea placeholder={t('요청 사유 (선택)')} value={note} onChange={(e) => setNote(e.target.value)} />
          <DialogFooter><Button onClick={() => share.mutate()} disabled={share.isPending}>{t('요청')}</Button></DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={dialog === 'template'} onOpenChange={(o) => setDialog(o ? 'template' : null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('템플릿으로 등록할까요?')}</DialogTitle>
            <DialogDescription>
              {t('마지막으로 저장한 설정으로 우리 부서 템플릿이 만들어져요. 임시 저장만 한 변경은 반영되지 않아요. 처음엔 꺼진 상태라, 관리자가 켜면 템플릿 목록에 나와요.')}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter><Button onClick={() => toTemplate.mutate()} disabled={toTemplate.isPending}>{t('등록')}</Button></DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={dialog === 'stop-share'} onOpenChange={(o) => setDialog(o ? 'stop-share' : null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('‘{name}’ 공유를 그만둘까요?', { name: agent.name })}</DialogTitle>
            <DialogDescription>
              {t('만든 사람({owner})만 쓸 수 있게 돼요. 다른 사람은 이 에이전트로 새 대화를 하거나 나누던 대화를 이어 갈 수 없어요. 설정과 저장된 버전은 그대로 남고, 다시 공유하려면 승인을 새로 받아야 해요.', { owner: agent.owner.name })}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDialog(null)}>{t('취소')}</Button>
            <Button variant="destructive" onClick={() => stopShare.mutate()} disabled={stopShare.isPending}>{stopShare.isPending ? t('공유를 그만두는 중…') : t('공유 그만하기')}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={dialog === 'delete'} onOpenChange={(o) => setDialog(o ? 'delete' : null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('‘{name}’ 에이전트를 삭제할까요?', { name: agent.name })}</DialogTitle>
            <DialogDescription>
              {t('게시된 설정과 공유 기록까지 모두 지워지고 되돌릴 수 없어요. 이 에이전트와 나눈 대화는 목록에 ‘삭제됨’으로 남고 더 이어서 쓸 수 없어요. 워크플로나 다른 에이전트에서 쓰고 있으면 지울 수 없어요.')}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDialog(null)}>{t('취소')}</Button>
            <Button variant="destructive" onClick={() => remove.mutate()} disabled={remove.isPending}>{remove.isPending ? t('삭제하는 중…') : t('삭제')}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

    </div>
  )
}

const Card = ({ children }: { children: ReactNode }) => <section className="rounded-[14px] border bg-card p-[18px]">{children}</section>

function CardHead({ icon: Icon, title, sub, action }: { icon: LucideIcon; title: string; sub: string; action?: ReactNode }) {
  return (
    <div className="flex items-start gap-3">
      <span aria-hidden className="grid size-8 shrink-0 place-items-center rounded-lg border bg-surface-2 text-strong"><Icon className="size-4" /></span>
      <div className="min-w-0 flex-1">
        <h2 className="text-[15px] font-bold">{title}</h2>
        <p className="text-xs text-muted-foreground">{sub}</p>
      </div>
      {action}
    </div>
  )
}

function AddButton({ onClick }: { onClick: () => void }) {
  const t = useT()
  return <Button variant="secondary" size="sm" className="border-input bg-surface-3 hover:bg-surface-3/70" onClick={onClick}><Plus /> {t('추가')}</Button>
}

const Empty = ({ children }: { children: ReactNode }) => <p className="mt-3 rounded-[10px] border border-dashed px-3 py-4 text-center text-xs text-muted-foreground">{children}</p>

function Row({ tile, title, sub, badge, onRemove }: { tile: ReactNode; title: string; sub?: string | null; badge?: ReactNode; onRemove?: () => void }) {
  const t = useT()
  return (
    <div className="flex items-center gap-3 rounded-[10px] border bg-surface-2/60 px-3 py-2.5">
      {tile}
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-1.5"><span className="truncate text-sm font-semibold">{title}</span>{badge}</span>
        {sub && <span className="block truncate text-xs text-muted-foreground">{sub}</span>}
      </span>
      {onRemove && <Button variant="ghost" size="icon-xs" title={t('빼기')} aria-label={t('{name} 빼기', { name: title })} onClick={onRemove}><X /></Button>}
    </div>
  )
}

function PickerDialog({ open, onOpenChange, title, description, children }: { open: boolean; onOpenChange: (o: boolean) => void; title: string; description: string; children: ReactNode }) {
  const t = useT()
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle className="text-xl">{title}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>
        {children}
        <DialogFooter><Button onClick={() => onOpenChange(false)}>{t('닫기')}</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

// 도구 추가 창 (피그마 U07): 창 안에서 고르고 '추가하기'를 눌러야 초안에 들어간다
function ToolPicker({ open, onOpenChange, catalog, selected, onApply }: {
  open: boolean; onOpenChange: (o: boolean) => void; catalog: Catalog; selected: string[]; onApply: (ids: string[]) => void
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[85vh] flex-col gap-0 overflow-hidden p-0 sm:max-w-[900px]">
        {open && <ToolPickerBody catalog={catalog} initial={selected} onCancel={() => onOpenChange(false)} onApply={(ids) => { onApply(ids); onOpenChange(false) }} />}
      </DialogContent>
    </Dialog>
  )
}

function ToolPickerBody({ catalog, initial, onCancel, onApply }: { catalog: Catalog; initial: string[]; onCancel: () => void; onApply: (ids: string[]) => void }) {
  const t = useT()
  const [picked, setPicked] = useState(initial)
  return (
    <>
      <DialogHeader className="px-6 pt-6 pb-4">
        <DialogTitle className="text-xl">{t('도구 추가')}</DialogTitle>
        <DialogDescription>{t('에이전트가 쓸 도구를 고르세요. 승인 필요 도구는 실행 직전에 사용자에게 먼저 물어봐요.')}</DialogDescription>
      </DialogHeader>
      <div className="min-h-0 flex-1 overflow-y-auto border-t px-6 py-5">
        <ToolBrowser catalog={catalog} selected={picked} onChange={setPicked} />
      </div>
      <div className="flex flex-wrap items-center gap-3 border-t bg-surface-2 px-6 py-4">
        <span className="mr-auto inline-flex items-center gap-1.5 text-[13px] text-muted-foreground"><Plug className="size-4" aria-hidden />{t('찾는 도구가 없으면 관리자에게 MCP 서버 연결을 요청하세요')}</span>
        <span className="text-[13px] font-medium text-accent-foreground">{t('{n}개 선택됨', { n: picked.length })}</span>
        <Button variant="ghost" onClick={onCancel}>{t('취소')}</Button>
        <Button onClick={() => onApply(picked)}>{t('추가하기')}</Button>
      </div>
    </>
  )
}

function ChatButton({ agentId, children }: { agentId: number; children: string }) {
  const startChat = useStartChat()
  return <Button disabled={startChat.isPending} onClick={() => startChat.mutate(agentId)}>{children}</Button>
}
