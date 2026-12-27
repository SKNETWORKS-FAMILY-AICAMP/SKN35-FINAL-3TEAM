// 에이전트·워크플로 공유 요청 (agent_share_request, workflow_share_request). 승인하면 요청한 범위의 사람들이 그 버전을 쓸 수 있다.
// 부서 공유는 그 부서장이 업무 화면 '에이전트·워크플로 공유'(/shares)에서, 전사 공유는 관리자가 관리자 콘솔에서 결정한다 (서버 can_decide).
// 화면 모양은 피그마 시안 A02 기준: 왼쪽 요청 카드, 오른쪽 검토 안내·최근 처리.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, ChevronRight, Workflow } from 'lucide-react'
import { createElement, useEffect, useState, type ReactNode } from 'react'
import { useSearchParams } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useMe } from '@/api/hooks'
import type { ShareRequest } from '@/api/types'
import { PageHeader, QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Textarea } from '@/components/ui/textarea'
import { ShareDetailDialog } from '@/features/admin/share-detail-dialog'
import { agentGlyph } from '@/features/agents/agent-glyph'
import { useT } from '@/lib/i18n'
import { cn, errorMessage, formatTime, SCOPE } from '@/lib/utils'

type Tab = 'pending' | 'approved' | 'rejected'
const TILES = ['bg-tile-violet', 'bg-tile-green', 'bg-tile-orange', 'bg-tile-pink', 'bg-tile-blue', 'bg-tile-cyan']
const tile = (r: ShareRequest) => TILES[(typeof r.id === 'number' ? r.id : Number(r.id.slice(1))) % TILES.length]
// 끝난 요청의 상태. 'revoked' = 승인됐다가 새 버전 승인이나 '공유 그만하기'로 끝난 공유
const RESULT: Record<ShareRequest['status'], string> = { pending: '대기', approved: '승인', rejected: '거절', revoked: '공유 종료' }

// 검토할 때 보는 것: 공유 전에 관리자가 직접 확인할 항목 (안내 글)
const CHECKS = ['쓰는 도구에 승인 필요 규칙이 걸려 있는지', '읽는 문서 등급이 공유 범위에 맞는지', '시스템 프롬프트에 개인정보·비밀값이 없는지', '테스트 실행 기록이 있는지']

function Pill({ tone = 'muted', dot, children }: { tone?: 'muted' | 'brand' | 'success' | 'danger' | 'warning'; dot?: boolean; children: ReactNode }) {
  const tones = {
    muted: 'border bg-surface-2 text-strong',
    brand: 'bg-accent text-accent-foreground',
    success: 'bg-success/10 text-success',
    danger: 'bg-destructive/10 text-destructive',
    warning: 'bg-warning/10 text-warning',
  }
  return (
    <span className={cn('inline-flex h-6 shrink-0 items-center gap-1.5 rounded-full px-2.5 text-xs font-medium whitespace-nowrap', tones[tone])}>
      {dot && <i aria-hidden className="size-1.5 rounded-full bg-current" />}{children}
    </span>
  )
}

export default function SharesPage() {
  const t = useT()
  const qc = useQueryClient()
  const me = useMe().data
  const reviewer = !!me && (me.is_admin || me.roles.includes('dept_head')) // 그 밖의 직원은 내가 보낸 요청의 결과만 본다
  const [tab, setTab] = useState<Tab>('pending')
  const [deciding, setDeciding] = useState<{ req: ShareRequest; outcome: 'approved' | 'rejected' } | null>(null)
  const [comment, setComment] = useState('')
  const [viewing, setViewing] = useState<ShareRequest | null>(null)
  const [searchParams] = useSearchParams()
  const requestedId = searchParams.get('request_id')
  const pending = useQuery({ queryKey: ['share-requests', 'pending'], queryFn: () => api.admin.shareRequests('pending') })
  const done = useQuery({ queryKey: ['share-requests', 'done'], queryFn: () => api.admin.shareRequests('done') })
  const linkedRequest = requestedId ? [...(pending.data ?? []), ...(done.data ?? [])].find((item) => String(item.id) === requestedId) : undefined
  const activeTab = linkedRequest ? (linkedRequest.status === 'revoked' ? 'approved' : linkedRequest.status) : tab
  const q = activeTab === 'pending' ? pending : done
  const rows = activeTab === 'pending' ? pending.data ?? [] : (done.data ?? []).filter((r) => r.status === activeTab || (activeTab === 'approved' && r.status === 'revoked'))

  useEffect(() => {
    if (!requestedId || !pending.isSuccess || !done.isSuccess) return
    if (!linkedRequest) return
    window.setTimeout(() => document.getElementById(`share-request-${requestedId}`)?.scrollIntoView({ block: 'center', behavior: 'smooth' }), 0)
  }, [requestedId, pending.isSuccess, done.isSuccess, linkedRequest])

  const decide = useMutation({
    mutationFn: () => api.admin.decideShare(deciding!.req.id, { outcome: deciding!.outcome, comment: comment || undefined }),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ['share-requests'] })
      qc.invalidateQueries({ queryKey: ['agents'] })
      qc.invalidateQueries({ queryKey: ['workflows'] })
      setDeciding(null)
      setComment('')
      toast.success(r.status === 'approved' ? t('{name} 을(를) {scope}에 공유했어요.', { name: r.name, scope: t(SCOPE[r.requested_scope]) }) : t('거절했어요.'))
    },
    onError: (e) => toast.error(errorMessage(e)),
  })

  const count = (n: number | undefined) => (n ? <span className="ml-1.5 rounded-full bg-accent px-1.5 text-[11px] text-accent-foreground tabular-nums">{n}</span> : null)

  return (
    <div className="pb-10">
      <PageHeader title={reviewer ? t('공유 요청 승인') : t('에이전트·워크플로 공유')}
        description={reviewer ? t('직원이 만든 에이전트와 워크플로를 부서·전사에 공유하기 전에 검토해요.') : t('내가 보낸 공유 요청이 어디까지 왔는지 봐요.')} />
      <nav role="tablist" aria-label={t('요청 상태')} className="mx-8 flex gap-6 border-b">
        {([['pending', '대기', pending.data?.length], ['approved', '승인함'], ['rejected', '거절함']] as [Tab, string, number?][]).map(([key, label, n]) => (
          <button key={key} type="button" role="tab" aria-selected={activeTab === key} onClick={() => setTab(key)}
            className={cn('-mb-px flex h-10 items-center border-b-2 text-sm', activeTab === key ? 'border-primary font-semibold text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground')}>
            {t(label, undefined, '탭')}{count(n)}
          </button>
        ))}
      </nav>

      <div className="grid gap-4 px-8 pt-5 xl:grid-cols-[minmax(0,1fr)_320px]">
        <div className="grid content-start gap-3">
          <QueryStatus query={q} kind="cards" />
          {rows.map((r) => (
            <article id={`share-request-${r.id}`} key={r.id} className="rounded-xl border bg-card p-5">
              <div className="flex flex-wrap items-start gap-3">
                <span aria-hidden className={cn('grid size-10 shrink-0 place-items-center rounded-[10px] text-white', tile(r))}>{createElement(r.kind === 'workflow' ? Workflow : agentGlyph(r.name), { className: 'size-5' })}</span>
                <div className="min-w-0 flex-1">
                  <h2 className="truncate text-base font-bold">
                    {r.name}
                    <span className="ml-1.5 text-xs font-normal text-muted-foreground">{t(r.kind === 'workflow' ? '워크플로' : '에이전트')}{r.version_no != null && ` · v${r.version_no}`}</span>
                  </h2>
                  <p className="mt-0.5 truncate text-xs text-muted-foreground">
                    {[r.requester.name, r.requester.dept_name].filter(Boolean).join(' · ')} · {formatTime(r.requested_at)}
                  </p>
                </div>
                <span className="flex items-center gap-1.5">
                  {r.stage && r.status === 'pending' && <Pill>{r.stage === 'admin' ? t('관리자 승인 단계') : t('팀장 승인 단계')}</Pill>}
                  {r.stage && <ChevronRight aria-hidden className="size-4 text-muted-foreground" />}
                  <Pill tone="brand" dot>{t('{scope} 공유', { scope: t(SCOPE[r.requested_scope]) })}</Pill>
                </span>
              </div>

              <div className="mt-4 rounded-[10px] bg-surface-2 px-4 py-3 text-sm">
                <p className="mb-1 text-xs text-muted-foreground">{t('요청 사유')}</p>
                <p className="whitespace-pre-wrap">{r.comment ?? t('적은 사유가 없어요.')}</p>
              </div>
              <Button size="sm" variant="outline" className="mt-3" onClick={() => setViewing(r)}>{t('제출한 내용 보기')}</Button>

              {r.status === 'pending' ? (
                <div className="mt-4 flex flex-wrap items-center gap-2">
                  <p className="min-w-0 flex-1 text-xs text-muted-foreground">
                    {r.can_decide === false ? (r.stage === 'admin' ? t('관리자 승인을 기다리고 있어요.') : t('팀장 승인을 기다리고 있어요.'))
                      : t(r.kind === 'workflow' ? '승인하면 {scope} 사용자가 이 워크플로의 이 버전을 실행할 수 있어요.' : '승인하면 {scope} 사용자가 이 에이전트의 저장된 버전을 쓸 수 있어요.', { scope: t(SCOPE[r.requested_scope]) })}
                  </p>
                  {r.can_decide !== false && (
                    <>
                      <Button variant="ghost" onClick={() => setDeciding({ req: r, outcome: 'rejected' })}>{t('거절')}</Button>
                      <Button onClick={() => setDeciding({ req: r, outcome: 'approved' })}>{t('승인')}</Button>
                    </>
                  )}
                </div>
              ) : (
                <div className="mt-4 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                  <Pill tone={r.status === 'approved' ? 'success' : 'muted'} dot>{t(RESULT[r.status], undefined, '상태')}</Pill>
                  <span>{r.decided_by?.name ?? '-'} · {formatTime(r.decided_at)}</span>
                  {r.decision_comment && <span className="w-full text-sm text-foreground">{r.decision_comment}</span>}
                </div>
              )}
            </article>
          ))}
          {q.isSuccess && !rows.length && (
            <p className="rounded-xl border bg-card py-12 text-center text-sm text-muted-foreground">
            {activeTab === 'pending' ? (reviewer ? t('검토할 공유 요청이 없어요.') : t('기다리는 요청이 없어요. 에이전트나 워크플로 편집 화면에서 공유를 요청할 수 있어요.')) : activeTab === 'approved' ? t('승인한 요청이 없어요.') : t('거절한 요청이 없어요.')}
            </p>
          )}
        </div>

        <aside className="grid content-start gap-3">
          <section className="rounded-xl border bg-card p-5">
            <h2 className="text-base font-bold">{reviewer ? t('검토할 때 보는 것') : t('승인하는 사람이 보는 것')}</h2>
            <ul className="mt-3 grid gap-2.5 text-[13px]">
              {CHECKS.map((c) => <li key={c} className="flex gap-2"><Check aria-hidden className="mt-0.5 size-4 shrink-0 text-muted-foreground" />{t(c)}</li>)}
            </ul>
            <div className="mt-4 border-t pt-3">
              <p className="mb-2 text-xs text-muted-foreground">{t('최근 처리')}</p>
              {done.isPending && <p className="text-xs text-muted-foreground">{t('불러오는 중…')}</p>}
              {done.isSuccess && !done.data.length && <p className="text-xs text-muted-foreground">{t('아직 처리한 요청이 없어요.')}</p>}
              <ul className="grid gap-2">
                {done.data?.slice(0, 5).map((r) => (
                  <li key={r.id} className="flex items-center gap-2 text-[13px]">
                    <span className="min-w-0 flex-1 truncate">{r.name} → {t(SCOPE[r.requested_scope])}</span>
                    <Pill tone={r.status === 'approved' ? 'success' : 'muted'} dot>{t(RESULT[r.status], undefined, '상태')}</Pill>
                  </li>
                ))}
              </ul>
            </div>
          </section>
        </aside>
      </div>

      {viewing && <ShareDetailDialog request={viewing} onClose={() => setViewing(null)} />}
      <Dialog open={!!deciding} onOpenChange={(o) => !o && setDeciding(null)}>
        <DialogContent>
          {deciding && (
            <>
              <DialogHeader>
                <DialogTitle>{deciding.outcome === 'approved' ? t('{name} 공유를 승인할까요?', { name: deciding.req.name }) : t('{name} 공유를 거절할까요?', { name: deciding.req.name })}</DialogTitle>
                <DialogDescription>
                  {deciding.outcome === 'approved' ? t(deciding.req.kind === 'workflow' ? '{scope} 사용자가 이 워크플로의 이 버전을 실행할 수 있게 돼요.' : '{scope} 사용자가 이 에이전트의 저장된 버전을 쓸 수 있게 돼요.', { scope: t(SCOPE[deciding.req.requested_scope]) }) : t('요청자에게 사유가 전달돼요.')}
                </DialogDescription>
              </DialogHeader>
              <Textarea placeholder={t('메모 (선택)')} value={comment} onChange={(e) => setComment(e.target.value)} />
              <DialogFooter>
                <Button variant={deciding.outcome === 'approved' ? 'default' : 'destructive'} disabled={decide.isPending} onClick={() => decide.mutate()}>
                  {deciding.outcome === 'approved' ? t('승인') : t('거절')}
                </Button>
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>
    </div>
  )
}
