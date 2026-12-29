// 승인함 (피그마 시안 U04): 위쪽 탭(결정할 것·처리함·내가 요청한 것), 왼쪽 목록, 오른쪽 자세히 보기
import { useQuery } from '@tanstack/react-query'
import { useSearchParams } from 'react-router'
import { api } from '@/api/client'
import type { Approval } from '@/api/types'
import { PageHeader, QueryStatus } from '@/components/layout'
import { ApprovalDetail, ApprovalListItem } from '@/features/approvals/approval-card'
import { useT } from '@/lib/i18n'
import { cn } from '@/lib/utils'

type Tab = 'decide' | 'done' | 'requested'

const byNewest = (a: Approval, b: Approval) => b.created_at.localeCompare(a.created_at)

export default function ApprovalsPage() {
  const t = useT()
  // 탭과 고른 건은 주소에 둔다. 알림은 ?id= 만 주고, 이미 처리한 건이면 처리함에서 연다
  const [params, setParams] = useSearchParams()
  const picked = Number(params.get('id')) || null
  const open = (next: Tab, id?: number) => setParams({ tab: next, ...(id && { id: String(id) }) }, { replace: true })
  // 결정할 것은 탭 숫자에도 쓰니 늘 받는다
  const decide = useQuery({ queryKey: ['approvals', 'to_decide', 'pending'], queryFn: () => api.approvals.list('to_decide', 'pending') })
  const tab = (params.get('tab') as Tab | null) ?? (picked && decide.data && !decide.data.some((a) => a.id === picked) ? 'done' : 'decide')
  const done = useQuery({ queryKey: ['approvals', 'to_decide', 'done'], queryFn: () => api.approvals.list('to_decide', 'done'), enabled: tab === 'done' })
  const mineWaiting = useQuery({ queryKey: ['approvals', 'requested', 'pending'], queryFn: () => api.approvals.list('requested', 'pending'), enabled: tab === 'requested' })
  const mineDone = useQuery({ queryKey: ['approvals', 'requested', 'done'], queryFn: () => api.approvals.list('requested', 'done'), enabled: tab === 'requested' })

  const query = tab === 'decide' ? decide : tab === 'done' ? done : mineWaiting.isError ? mineWaiting : mineDone
  const list = (tab === 'decide' ? decide.data ?? []
    : tab === 'done' ? done.data ?? []
    : [...(mineWaiting.data ?? []), ...(mineDone.data ?? [])]).slice().sort(byNewest)
  const loaded = tab === 'requested' ? mineWaiting.isSuccess && mineDone.isSuccess : query.isSuccess
  const linked = !!picked && !params.has('tab') // 알림으로 열었는데 그 건이 없으면 다른 건을 대신 보이지 않는다
  const selected = list.find((a) => a.id === picked) ?? (linked ? undefined : list[0])

  const tabs: { key: Tab; label: string; count?: number }[] = [
    { key: 'decide', label: '결정할 것', count: decide.data?.length },
    { key: 'done', label: '처리함' },
    { key: 'requested', label: '내가 요청한 것' },
  ]

  return (
    <div className="flex h-full min-h-0 flex-col">
      <PageHeader title={t('승인함')} description={t('에이전트가 실행하기 전에 확인을 요청한 일들이에요. 승인자가 정해지지 않은 건은 요청한 본인이 결정해요.')} />
      <div role="tablist" className="mx-8 flex gap-6 border-b">
        {tabs.map((item) => (
          <button key={item.key} role="tab" type="button" aria-selected={tab === item.key} onClick={() => open(item.key)}
            className={cn('-mb-px flex items-center gap-2 border-b-2 border-transparent pb-3 text-sm text-muted-foreground hover:text-foreground',
              tab === item.key && 'border-primary font-semibold text-foreground')}>
            {t(item.label)}
            {!!item.count && <span className={cn('grid h-5 min-w-5 place-items-center rounded-full px-1.5 text-[11px] tabular-nums',
              tab === item.key ? 'bg-accent text-accent-foreground' : 'bg-surface-2')}>{item.count}</span>}
          </button>
        ))}
      </div>

      <div className="grid min-h-0 flex-1 grid-cols-[minmax(300px,380px)_minmax(0,1fr)] gap-4 px-8 pt-5 pb-6 max-lg:grid-cols-[minmax(0,1fr)] max-lg:grid-rows-[minmax(0,1fr)_minmax(0,2fr)] max-lg:px-4">
        <div className="grid min-h-0 content-start gap-2.5 overflow-auto pr-1">
          <QueryStatus query={query} />
          {loaded && !list.length && (
            <p className="rounded-2xl border bg-card py-12 text-center text-sm text-muted-foreground">
              {tab === 'decide' ? t('결정할 요청이 없어요.') : tab === 'done' ? t('처리한 요청이 없어요.') : t('요청한 것이 없어요.')}
            </p>
          )}
          {list.map((a) => <ApprovalListItem key={a.id} approval={a} selected={a.id === selected?.id} onSelect={() => open(tab, a.id)} />)}
        </div>
        {selected
          ? <ApprovalDetail key={`${selected.id}-${selected.status}`} approval={selected} />
          : <div className="grid place-items-center rounded-2xl border border-dashed text-sm text-muted-foreground">{linked && loaded ? t('알림이 가리킨 요청을 찾지 못했어요.') : t('고른 요청이 여기 보여요.')}</div>}
      </div>
    </div>
  )
}
