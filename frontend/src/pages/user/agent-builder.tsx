// 딥에이전트 빌더 (단계형): 역할 → 모델 → 도구 → 서브에이전트 → 미들웨어 → 테스트·배포.
// 단계는 순서대로 가도 되고 위쪽 단계 줄에서 아무 데나 바로 가도 된다. 지금 단계는 주소(?step=)에 남는다.
// 오른쪽은 지금 구성 미리보기와 자연어로 고치기. 저장은 초안(PUT), 배포는 버전(POST versions).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Bot, Check } from 'lucide-react'
import { useState } from 'react'
import { useParams, useSearchParams } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCan, useCatalog, useStartChat } from '@/api/hooks'
import type { AgentDetail, AgentSpec, Catalog } from '@/api/types'
import { LoadError, Panel, QueryStatus } from '@/components/layout'
import { useCrumb } from '@/components/shell'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import { NlEdit } from '@/features/agents/nl-edit'
import { KnowledgeStep, ModelStep, RoleStep, SafetyStep, SpecSummary, STEPS, TeamStep, ToolsStep, type StepKey } from '@/features/agents/spec-steps'
import { ChatPanel } from '@/features/chat/chat-panel'
import { cn, errorMessage, formatTime, SCOPE } from '@/lib/utils'
import { config } from '@/config'

interface Draft {
  name: string
  description: string | null
  draft_spec: AgentSpec
}

const toDraft = (a: AgentDetail): Draft => ({ name: a.name, description: a.description, draft_spec: a.draft_spec })

export default function AgentBuilderPage() {
  const agentId = Number(useParams().agentId)
  const catalogQuery = useCatalog()
  const catalog = catalogQuery.data
  const q = useQuery({ queryKey: ['agent', agentId], queryFn: () => api.agents.get(agentId), retry: false })
  const agent = q.data
  useCrumb(agent?.name)
  if (q.error) return <LoadError message={errorMessage(q.error)} back="/agents" onRetry={q.refetch} />
  if (agent && !config.useMock && !agent.can_edit) return <ReadOnlyAgent agent={agent} />
  if (catalogQuery.error) return <LoadError message={errorMessage(catalogQuery.error)} back="/agents" onRetry={catalogQuery.refetch} />
  if (!agent || !catalog) return <QueryStatus query={{ ...q, isPending: true }} kind="page" />
  return <Builder key={agent.id} agent={agent} catalog={catalog} />
}

function ReadOnlyAgent({ agent }: { agent: AgentDetail }) {
  const qc = useQueryClient()
  const promotion = useMutation({
    mutationFn: () => api.agents.requestShare(agent.id, { requested_scope: 'company' }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['agent', agent.id] })
      qc.invalidateQueries({ queryKey: ['share-requests'] })
      toast.success('소속 팀장에게 전사 공유 승인을 요청했습니다.')
    },
    onError: (e) => toast.error(errorMessage(e)),
  })
  return <Panel className="mx-auto mt-8 max-w-2xl space-y-4">
    <h1 className="text-xl font-bold">{agent.name} <Badge variant="outline">{SCOPE[agent.scope]}</Badge></h1>
    <p className="text-sm text-muted-foreground">제작자 {agent.owner.name}</p>
    {agent.description && <p>{agent.description}</p>}
    <div className="flex gap-2">
      {agent.latest_version_no && <ChatButton agentId={agent.id}>대화하기</ChatButton>}
      {agent.scope === 'dept' && agent.can_request_share &&
        <Button variant="outline" disabled={promotion.isPending} onClick={() => promotion.mutate()}>전사 공유 요청</Button>}
    </div>
  </Panel>
}

function Builder({ agent, catalog }: { agent: AgentDetail; catalog: Catalog }) {
  const agentId = agent.id
  const qc = useQueryClient()
  const { can } = useCan()
  const [params, setParams] = useSearchParams()
  const step = (STEPS.find((s) => s.key === params.get('step')) ?? STEPS[0]).key
  const stepIndex = STEPS.findIndex((s) => s.key === step)
  const goStep = (k: StepKey) => setParams({ step: k }, { replace: true })
  const [draft, setDraft] = useState<Draft>(() => toDraft(agent)) // 화면에서 고치는 초안 (저장 전까지 서버 값과 따로)
  const [dirty, setDirty] = useState(false)
  const [dialog, setDialog] = useState<'publish' | 'share' | 'versions' | null>(null)
  const [note, setNote] = useState('')
  const [shareScope, setShareScope] = useState<'dept' | 'company'>('dept')

  const edit = (d: Partial<Draft>) => {
    setDraft((cur) => ({ ...cur, ...d }))
    setDirty(true)
  }
  const setSpec = (s: AgentSpec) => edit({ draft_spec: s })

  const onSaved = (a: AgentDetail) => {
    qc.setQueryData(['agent', agentId], a)
    qc.invalidateQueries({ queryKey: ['agents'] })
    setDirty(false)
  }
  const saveDraft = () => api.agents.saveDraft(agentId, { ...draft, draft_spec: { ...draft.draft_spec, name: draft.name } })
  const save = useMutation({
    mutationFn: saveDraft,
    onSuccess: (a) => { onSaved(a); toast.success('초안을 저장했어요.') },
    onError: (e) => toast.error(errorMessage(e)),
  })
  // 저장 안 한 변경이 있으면 먼저 저장 (배포·테스트는 저장된 초안으로 돈다)
  const saveIfDirty = async () => {
    if (dirty) onSaved(await saveDraft())
  }
  const publish = useMutation({
    mutationFn: async () => { await saveIfDirty(); return api.agents.publish(agentId, { note: note || undefined }) },
    onSuccess: (v) => {
      qc.invalidateQueries({ queryKey: ['agent', agentId] })
      qc.invalidateQueries({ queryKey: ['agents'] })
      setDialog(null)
      setNote('')
      toast.success(`v${v.version_no} 로 배포했어요.`)
    },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const share = useMutation({
    mutationFn: () => api.agents.requestShare(agentId, { requested_scope: shareScope, comment: note || undefined }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['agent', agentId] })
      qc.invalidateQueries({ queryKey: ['share-requests'] })
      setDialog(null); setNote(''); toast.success('공유 승인을 요청했어요.')
    },
    onError: (e) => toast.error(errorMessage(e)),
  })

  const current = STEPS[stepIndex]
  const stepProps = { spec: draft.draft_spec, catalog, onChange: setSpec }

  return (
    <div className="mx-auto max-w-7xl px-8 py-6">
      <div className="mb-4 flex flex-wrap items-center gap-x-3 gap-y-2">
        <Input className="h-10 w-auto min-w-48 max-w-sm flex-1 border-transparent bg-transparent px-2 text-xl font-bold shadow-none hover:border-input focus-visible:bg-card"
          value={draft.name} onChange={(e) => edit({ name: e.target.value })} />
        <Badge variant="outline">{SCOPE[agent.scope]}</Badge>
        <span className="text-sm whitespace-nowrap text-muted-foreground">{agent.latest_version_no ? `배포 v${agent.latest_version_no}` : '배포 전'}</span>
        {(dirty || agent.has_unpublished_changes) && <Badge variant="secondary">{dirty ? '저장 안 한 변경' : '배포 안 한 변경'}</Badge>}
        <div className="ml-auto flex shrink-0 gap-2">
          <Button variant="ghost" onClick={() => setDialog('versions')}>버전 {agent.versions.length}</Button>
          {can('agents.share') && (config.useMock || agent.can_request_share) &&
            <Button variant="outline" disabled={!agent.latest_version_no} onClick={() => setDialog('share')}>공유 요청</Button>}
          {can('agents.edit') && <Button variant="outline" disabled={!dirty || save.isPending} onClick={() => save.mutate()}>저장</Button>}
          {can('agents.publish') && <Button onClick={() => setDialog('publish')}>배포</Button>}
        </div>
      </div>

      <div className="flex flex-col gap-6 xl:flex-row xl:items-start">
        <div className="min-w-0 flex-1 space-y-4">
          <nav className="flex gap-1 rounded-xl border bg-card p-1.5">
            {STEPS.map((s, i) => {
              const filled = s.filled?.(draft.draft_spec)
              return (
                <button key={s.key} type="button" onClick={() => goStep(s.key)}
                  className={cn('flex min-w-0 flex-1 flex-col items-center rounded-lg px-1.5 py-2 text-sm whitespace-nowrap text-muted-foreground hover:bg-muted',
                    filled && 'text-success', s.key === step && 'bg-accent font-bold text-accent-foreground hover:bg-accent')}>
                  <span className="flex items-center gap-1">{filled ? <Check className="size-3.5" strokeWidth={3} /> : i + 1} {s.title}</span>
                  {s.sub && <small className="max-w-full truncate text-[11px] font-normal">{s.sub}</small>}
                </button>
              )
            })}
          </nav>

          <Panel>
            <h2 className="text-xl font-bold">{current.question}</h2>
            <p className="mt-1 mb-5 text-sm text-muted-foreground">{current.hint}</p>
            {step === 'role' && <RoleStep spec={draft.draft_spec} onChange={setSpec} description={draft.description} onDescription={(d) => edit({ description: d })} />}
            {step === 'model' && <ModelStep {...stepProps} />}
            {step === 'tools' && <ToolsStep {...stepProps} />}
            {step === 'knowledge' && <KnowledgeStep {...stepProps} />}
            {step === 'team' && <TeamStep {...stepProps} />}
            {step === 'safety' && <SafetyStep {...stepProps} />}
            {step === 'test' && config.useMock && (
              <div className="h-[460px] overflow-hidden rounded-xl border">
                <ChatPanel
                  placeholder="저장한 초안으로 테스트해요 (변경은 먼저 저장돼요)"
                  send={async (text, threadId) => {
                    await saveIfDirty()
                    return api.agents.testRun(agentId, { message: text, thread_id: threadId ?? undefined })
                  }}
                />
              </div>
            )}
            {step === 'test' && !config.useMock && (agent.latest_version_no
              ? <ChatButton agentId={agent.id}>배포 버전으로 대화</ChatButton>
              : <p className="text-sm text-muted-foreground">먼저 에이전트를 배포해 주세요.</p>)}
            <div className="mt-6 flex justify-between">
              <Button variant="secondary" size="lg" disabled={stepIndex === 0} onClick={() => goStep(STEPS[stepIndex - 1].key)}>이전</Button>
              {stepIndex < STEPS.length - 1
                ? <Button size="lg" onClick={() => goStep(STEPS[stepIndex + 1].key)}>다음: {STEPS[stepIndex + 1].title}</Button>
                : can('agents.publish') && <Button size="lg" onClick={() => setDialog('publish')}>배포하기</Button>}
            </div>
          </Panel>
        </div>

        <aside className="grid shrink-0 gap-4 sm:grid-cols-2 xl:sticky xl:top-0 xl:w-80 xl:grid-cols-1">
          <Panel className="p-5">
            <div className="flex items-center gap-3">
              <div className="grid size-11 shrink-0 place-items-center rounded-[10px] bg-accent text-primary"><Bot className="size-[22px]" /></div>
              <div className="min-w-0">
                <div className="truncate font-bold">{draft.name}</div>
                <div className="truncate text-xs text-muted-foreground">{draft.description ?? '설명 없음'}</div>
              </div>
            </div>
            <div className="mt-3"><SpecSummary spec={draft.draft_spec} catalog={catalog} onStep={goStep} /></div>
            <Button className="mt-3 w-full" onClick={() => goStep('test')}>바로 테스트해 보기</Button>
          </Panel>
          {config.useMock && <Panel className="p-5">
            <div className="mb-2 font-bold">AI로 수정</div>
            <NlEdit spec={draft.draft_spec} onApply={setSpec} />
          </Panel>}
        </aside>
      </div>

      <Dialog open={dialog === 'publish'} onOpenChange={(o) => setDialog(o ? 'publish' : null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>v{(agent.latest_version_no ?? 0) + 1} 로 배포할까요?</DialogTitle>
            <DialogDescription>지금 초안을 새 버전으로 굳혀요. 채팅과 워크플로는 배포된 버전만 써요.</DialogDescription>
          </DialogHeader>
          <Input placeholder="버전 메모 (선택)" value={note} onChange={(e) => setNote(e.target.value)} />
          <DialogFooter><Button onClick={() => publish.mutate()} disabled={publish.isPending}>배포</Button></DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={dialog === 'share'} onOpenChange={(o) => setDialog(o ? 'share' : null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>공유 요청</DialogTitle>
            <DialogDescription>관리자가 승인하면 다른 사람도 이 에이전트를 쓸 수 있어요.</DialogDescription>
          </DialogHeader>
          <Select value={shareScope} onValueChange={(v) => setShareScope(v as 'dept' | 'company')}>
            <SelectTrigger className="w-40"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="dept">부서에 공유</SelectItem>
              <SelectItem value="company">전사에 공유</SelectItem>
            </SelectContent>
          </Select>
          <Textarea placeholder="요청 사유 (선택)" value={note} onChange={(e) => setNote(e.target.value)} />
          <DialogFooter><Button onClick={() => share.mutate()} disabled={share.isPending}>요청</Button></DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={dialog === 'versions'} onOpenChange={(o) => setDialog(o ? 'versions' : null)}>
        <DialogContent>
          <DialogHeader><DialogTitle>배포한 버전</DialogTitle></DialogHeader>
          <ul className="space-y-2 text-sm">
            {agent.versions.map((v) => (
              <li key={v.version_no} className="flex justify-between rounded-xl bg-muted p-2.5">
                <span><b>v{v.version_no}</b> {v.note}</span>
                <span className="text-muted-foreground">{v.published_by?.name} · {formatTime(v.published_at)}</span>
              </li>
            ))}
            {!agent.versions.length && <li className="text-muted-foreground">아직 배포하지 않았어요.</li>}
          </ul>
        </DialogContent>
      </Dialog>
    </div>
  )
}

function ChatButton({ agentId, children }: { agentId: number; children: string }) {
  const startChat = useStartChat()
  return <Button disabled={startChat.isPending} onClick={() => startChat.mutate(agentId)}>{children}</Button>
}
