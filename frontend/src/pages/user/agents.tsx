// 에이전트 목록 (피그마 U05): 탭(내·부서·전사) + 검색·상태·정렬 + 카드.
// 새로 만들기는 만들기 시작 화면(/new)으로.
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Clock, Plus, Search, Trash2, UserRound } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCan, useStartChat } from '@/api/hooks'
import { PageHeader, QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { AGENT_TABS as TABS, useAgentLists, type AgentItem as Item, type AgentView as View } from '@/features/agents/agent-lists'
import { agentGlyph } from '@/features/agents/agent-glyph'
import { CountTabs, SavedStatusPill, Tile } from '@/features/agents/agent-tile'
import { useT } from '@/lib/i18n'
import { errorMessage, formatTime, SCOPE } from '@/lib/utils'

type Status = 'all' | 'published' | 'draft'
type Sort = 'recent' | 'name'

export default function AgentsPage() {
  const t = useT()
  const { can } = useCan()
  const { query, lists } = useAgentLists()
  const [view, setView] = useState<View>(TABS[0].key)
  const [text, setText] = useState('')
  const [status, setStatus] = useState<Status>('all')
  const [sort, setSort] = useState<Sort>('recent')

  const q = text.trim().toLowerCase()
  const items = (lists[view] ?? [])
    .filter((a) => !q || [a.name, a.description, a.owner].some((v) => v?.toLowerCase().includes(q)))
    .filter((a) => status === 'all' || (status === 'published' ? !!a.version : !a.version))
    .sort((a, b) => (sort === 'name' ? a.name.localeCompare(b.name, 'ko') : b.updated_at.localeCompare(a.updated_at)))

  return (
    <div className="mx-auto max-w-[1200px] pb-10">
      <PageHeader title={t('에이전트')} description={t('시스템 프롬프트·모델·도구·서브에이전트를 골라 나만의 에이전트를 만들어요')}>
        {can('new') && <>
          <Button variant="secondary" className="h-9 border-input bg-surface-3 hover:bg-surface-3/70" asChild><Link to="/new?pick=template">{t('템플릿에서 시작')}</Link></Button>
          <Button className="h-9" asChild><Link to="/new"><Plus /> {t('새로 만들기')}</Link></Button>
        </>}
      </PageHeader>

      <div className="px-8">
        <CountTabs tabs={TABS.map((tab) => ({ ...tab, label: t(tab.label), count: query.isSuccess ? lists[tab.key]?.length : undefined }))} value={view} onChange={setView} />

        <div className="mt-5 flex flex-wrap items-center gap-2">
          <div className="relative w-full max-w-[300px]">
            <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
            <Input className="h-9 bg-surface-2 pl-9" placeholder={t('이름·설명·만든 사람으로 검색')} value={text} onChange={(e) => setText(e.target.value)} aria-label={t('에이전트 검색')} />
          </div>
          <Select value={status} onValueChange={(v) => setStatus(v as Status)}>
            <SelectTrigger className="h-9 w-auto bg-card" aria-label={t('상태')}><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">{t('상태: 전체')}</SelectItem>
              <SelectItem value="published">{t('상태: 저장됨')}</SelectItem>
              <SelectItem value="draft">{t('상태: 초안')}</SelectItem>
            </SelectContent>
          </Select>
          <Select value={sort} onValueChange={(v) => setSort(v as Sort)}>
            <SelectTrigger className="ml-auto h-9 w-auto bg-card" aria-label={t('정렬')}><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="recent">{t('최근 수정 순')}</SelectItem>
              <SelectItem value="name">{t('이름 순')}</SelectItem>
            </SelectContent>
          </Select>
        </div>

        <div className="mt-5">
          {query.isPending || query.isError ? <QueryStatus query={query} kind="cards" /> : (
            items.length ? (
              <div className="grid grid-cols-[repeat(auto-fill,minmax(300px,1fr))] gap-4">
                {items.map((a) => <AgentCard key={a.id} agent={a} view={view} />)}
              </div>
            ) : (
              <p className="rounded-[14px] border bg-card py-14 text-center text-sm text-muted-foreground">
                {q || status !== 'all' ? t('조건에 맞는 에이전트가 없어요.') : t('아직 에이전트가 없어요.')}
              </p>
            )
          )}
        </div>
      </div>
    </div>
  )
}

function AgentCard({ agent: a, view }: { agent: Item; view: View }) {
  const t = useT()
  const { can } = useCan()
  const startChat = useStartChat()
  const qc = useQueryClient()
  const [confirmDelete, setConfirmDelete] = useState(false)
  const remove = useMutation({
    mutationFn: () => api.agents.remove(a.id),
    onSuccess: () => {
      setConfirmDelete(false)
      qc.removeQueries({ queryKey: ['agent', a.id] })
      qc.invalidateQueries({ queryKey: ['agents'] })
      toast.success(t('에이전트를 삭제했어요.'))
    },
    onError: (error) => toast.error(errorMessage(error)),
  })
  const editLabel = view === 'personal' ? t('편집') : t('상세') // 상세에서 권한(can_edit)에 따라 편집 또는 보기
  return (
    <article className="flex flex-col rounded-[14px] border bg-card p-[18px] transition hover:border-input hover:shadow-sm">
      <div className="flex items-start justify-between gap-2">
        <Tile id={a.id} icon={agentGlyph(a.name, a.description)} />
        <SavedStatusPill saved={!!a.version} disabled={a.disabled} />
      </div>
      <h2 className="mt-4 truncate text-[17px] font-bold tracking-tight">{a.name}</h2>
      <p className="mt-1 line-clamp-1 min-h-5 text-[13px] text-muted-foreground">{a.description}</p>
      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-strong">
        <span>{t(SCOPE[a.scope])}</span>
        <span className="inline-flex items-center gap-1"><UserRound className="size-3.5 text-muted-foreground" aria-hidden />{a.owner}</span>
        <span className="inline-flex items-center gap-1"><Clock className="size-3.5 text-muted-foreground" aria-hidden />{formatTime(a.updated_at)}</span>
      </div>
      <div className="mt-4 flex gap-2">
        {editLabel && (
          <Button variant="secondary" className="h-9 flex-1 border-input bg-surface-3 hover:bg-surface-3/70" asChild>
            <Link to={`/agents/${a.id}`}>{editLabel}</Link>
          </Button>
        )}
        {can('agents.run') && (
          <Button className="h-9 flex-1" disabled={!a.version || startChat.isPending} title={a.version ? undefined : t("'저장하기'를 누른 뒤에 대화할 수 있어요")}
            onClick={() => startChat.mutate(a.id)}>{t('대화하기')}</Button>
        )}
        {view === 'personal' && can('agents.edit') && (
          <Button variant="outline" size="icon" className="h-9 w-9 shrink-0" aria-label={t('에이전트 삭제')} title={t('에이전트 삭제')} onClick={() => setConfirmDelete(true)}>
            <Trash2 />
          </Button>
        )}
      </div>
      <Dialog open={confirmDelete} onOpenChange={(open) => !remove.isPending && setConfirmDelete(open)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('‘{name}’ 에이전트를 삭제할까요?', { name: a.name })}</DialogTitle>
            <DialogDescription>{t('에이전트와 공유 설정이 삭제되고 되돌릴 수 없어요. 대화 기록은 남지만 이어서 사용할 수 없어요. 워크플로나 다른 에이전트에서 사용 중이면 삭제할 수 없어요.')}</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmDelete(false)} disabled={remove.isPending}>{t('취소')}</Button>
            <Button variant="destructive" onClick={() => remove.mutate()} disabled={remove.isPending}>
              {remove.isPending ? t('삭제하는 중…') : t('삭제')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </article>
  )
}
