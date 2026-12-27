// 워크플로 목록 위 '자동 실행 결과': 예약·메일·문서로 저절로 돈 실행을 워크플로를 가리지 않고 최신순으로 모아 본다.
// 왼쪽에서 고르면 오른쪽에 결과 글과 만든 문서(실패면 이유)가 나온다. 안 본 점은 그 결과의 알림을 아직 안 읽었다는 뜻이고, 누르면 읽은 것이 된다.
// 고른 결과는 주소(?workflow=&run=)에 남아 알림에서 바로 열린다. 자동 실행을 쓴 적이 없으면 그리지 않는다.
import { useInfiniteQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { CalendarClock } from 'lucide-react'
import { useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { api } from '@/api/client'
import { TRIGGER_LABEL, workflowApi, type AutoRun } from '@/api/workflows'
import { Panel, QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { DocumentCard } from '@/features/documents/document-card'
import { useT } from '@/lib/i18n'
import { cn, formatDay } from '@/lib/utils'
import { useRunRecord } from './run-model'
import { RunState } from './run-panel'
import { RunResult } from './step-result'

const FOLDED = 3 // 접어 두었을 때 보일 결과 수

export function AutoResults() {
  const t = useT()
  const qc = useQueryClient()
  const [params, setParams] = useSearchParams()
  const [all, setAll] = useState(false)
  const [first, setFirst] = useState<string>() // 고르기 전에 보일 결과. 읽는 동안 새 결과가 와도 바뀌지 않게 처음 것을 잡아 둔다
  const q = useInfiniteQuery({
    queryKey: ['workflows', 'auto-runs'],
    queryFn: ({ pageParam }) => workflowApi.autoRuns(pageParam),
    initialPageParam: 0,
    getNextPageParam: (last) => last.next_offset ?? undefined,
    // 화면을 켜 둔 채 예약 시각이 지나도 결과가 나타나게. 도는 중이면 더 자주 본다
    refetchInterval: (query) => query.state.data?.pages.some((p) => p.items.some((r) => r.status === 'running' || r.status === 'queued')) ? 4000 : 30000,
  })
  const seen = useMutation({
    mutationFn: api.inbox.open,
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: ['inbox'] })
      void qc.invalidateQueries({ queryKey: ['workflows', 'auto-runs'] })
    },
  })
  if (q.isError && !q.data) return <div className="px-8 pb-5"><QueryStatus query={q} /></div>
  if (!q.data) return null
  const { unread, enabled, next } = q.data.pages[0]
  const items = q.data.pages.flatMap((p) => p.items)
  if (!enabled && !items.length) return null
  if (!first && items[0]) setFirst(items[0].id)
  const [workflowId, runId] = [params.get('workflow'), params.get('run')]
  const picked = workflowId && runId ? { workflow_id: workflowId, id: runId } : items.find((r) => r.id === first) ?? items[0]
  const pick = (r: AutoRun) => {
    setParams((p) => { p.set('workflow', r.workflow_id); p.set('run', r.id); return p }, { replace: true })
    if (r.alert_id) seen.mutate(r.alert_id)
  }
  return (
    <div className="px-8 pb-5">
      <Panel className="overflow-hidden p-0">
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 border-b px-[18px] py-3">
          <h2 className="text-sm font-semibold">{t('자동 실행 결과')}</h2>
          {unread > 0 && <span className="rounded-full bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary">{t('안 본 결과 {n}', { n: unread })}</span>}
          {next && (
            <span className="ml-auto flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
              <CalendarClock aria-hidden className="size-3.5 shrink-0" />
              <span className="truncate">{t('다음 실행 {when} · {name}', { when: formatDay(next.at, t), name: next.workflow_name })}</span>
            </span>
          )}
        </div>
        {!picked ? <p className="px-[18px] py-6 text-sm text-muted-foreground">{t('아직 자동으로 돈 결과가 없어요. 실행이 끝나면 여기에 모여요.')}</p> : (
          <div className="grid lg:grid-cols-[minmax(260px,340px)_minmax(0,1fr)]">
            <div className="border-b lg:border-r lg:border-b-0">
              <ul className="max-h-90 overflow-auto">
                {(all ? items : items.slice(0, FOLDED)).map((r) => (
                  <li key={r.id}>
                    <button type="button" aria-current={r.id === picked.id} onClick={() => pick(r)}
                      className={cn('flex w-full items-center gap-2.5 px-[18px] py-2.5 text-left hover:bg-surface-2/60', r.id === picked.id && 'bg-surface-2')}>
                      <span className={cn('size-2 shrink-0 rounded-full', r.alert_id && 'bg-primary')}>{r.alert_id && <span className="sr-only">{t('안 본 결과')}</span>}</span>
                      <span className="grid min-w-0 flex-1 leading-tight">
                        <span className={cn('truncate text-sm', r.alert_id && 'font-semibold')}>{r.workflow_name}</span>
                        <span className="text-xs text-muted-foreground">{formatDay(r.started_at, t)} · {t(TRIGGER_LABEL[r.trigger])}</span>
                      </span>
                      <RunState status={r.status} className="shrink-0 text-strong" />
                    </button>
                  </li>
                ))}
              </ul>
              {(items.length > FOLDED || q.hasNextPage) && (
                <div className="flex gap-1 border-t px-3 py-1.5">
                  <Button size="sm" variant="ghost" className="text-muted-foreground" onClick={() => setAll(!all)}>{all ? t('접기') : t('지난 결과 모두 보기')}</Button>
                  {all && q.hasNextPage && <Button size="sm" variant="ghost" className="text-muted-foreground" disabled={q.isFetchingNextPage} onClick={() => void q.fetchNextPage()}>{t('더 보기')}</Button>}
                </div>
              )}
            </div>
            <Result key={picked.id} workflowId={picked.workflow_id} runId={picked.id} />
          </div>
        )}
      </Panel>
    </div>
  )
}

function Result({ workflowId, runId }: { workflowId: string; runId: string }) {
  const t = useT()
  const { query, detail, run } = useRunRecord(workflowId, runId)
  if (!detail || !run) return <div className="p-[18px]"><QueryStatus query={query} /></div>
  const failed = run.status === 'failed'
  const made = !!detail.reply || Object.keys(detail.result).length > 0 // 내놓은 결과 글이 있는지
  const note = run.status === 'running' || run.status === 'queued' ? t('지금 도는 중이에요. 끝나면 결과가 여기 나와요.')
    : run.status === 'waiting' ? t('승인을 기다리고 있어요. 승인되면 이어서 돌아요.')
    : failed ? null : run.error ?? (made || detail.documents?.length ? null : t('내보낸 결과 글이 없어요. 단계마다 나온 값은 실행 과정에서 볼 수 있어요.'))
  return (
    <div className="flex min-w-0 flex-col">
      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 px-[18px] pt-3 pb-2">
        <strong className="text-sm">{t('{when} 결과', { when: formatDay(detail.started_at, t) })}</strong>
        <span className="min-w-0 truncate text-xs text-muted-foreground">{detail.workflow_name}</span>
        <Button size="sm" variant="outline" className="ml-auto" asChild><Link to={`/workflows/${workflowId}?run=${runId}`}>{t('실행 과정 보기')}</Link></Button>
      </div>
      {(failed || note || made) && <div className="max-h-80 space-y-3 overflow-auto px-[18px] pb-4 text-[13px]">
        {failed && (
          <div className="rounded-lg bg-destructive/10 px-3 py-2 text-destructive">
            {detail.stopped_at && <p className="font-medium">{t("'{step}' 단계에서 멈췄어요.", { step: detail.stopped_at })}</p>}
            <p className="break-words whitespace-pre-wrap">{run.error}</p>
          </div>
        )}
        {note && <p className="text-muted-foreground">{note}</p>}
        {made && <RunResult detail={detail} />}
      </div>}
      {!!detail.documents?.length && ( // 글이 길어 스크롤되어도 파일은 늘 보인다
        <div className={cn('flex flex-wrap gap-2 px-[18px] py-3', made && 'mt-auto border-t')}>
          {detail.documents.map((doc) => <DocumentCard key={doc.document_id} doc={doc} />)}
        </div>
      )}
    </div>
  )
}
