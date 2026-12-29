// 실행 기록 목록 (GET /api/workflows/:id/runs, 최근 순). 내가 돌린 것만 나오고, 시험 실행도 같이 나온다 (trigger = test). 누르면 그때 결과를 본다.
import { useQuery } from '@tanstack/react-query'
import { formatSeconds, isActive, RUN_STATUS_DOT, RUN_STATUS_LABEL, runSeconds, TRIGGER_LABEL, workflowApi } from '@/api/workflows'
import { QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { useT } from '@/lib/i18n'
import { cn, formatTime } from '@/lib/utils'

const LIMIT = 20

export function RunHistory({ workflowId, pickedId, onPick, onStop, stopping }: {
  workflowId: string; pickedId: string | null; onPick: (id: string) => void; onStop?: (id: string) => void; stopping?: boolean
}) {
  const t = useT()
  const q = useQuery({ queryKey: ['workflow', workflowId, 'runs'], queryFn: () => workflowApi.runs(workflowId, LIMIT),
    refetchInterval: (query) => query.state.data?.some((run) => isActive(run.status)) ? 4000 : false })
  return (
    <div className="space-y-2">
      <QueryStatus query={q} />
      {q.isSuccess && !q.data.length && <p className="p-3 text-sm text-muted-foreground">{t('아직 실행 기록이 없어요.')}</p>}
      {q.isSuccess && q.data.length > 0 && (
        <ol className="space-y-0.5">
          {q.data.map((r) => (
            <li key={r.id} className={cn('flex items-center rounded-[10px] border border-transparent text-xs hover:bg-surface-2', r.id === pickedId && 'border-primary bg-accent hover:bg-accent')}>
              <button type="button" aria-current={r.id === pickedId} onClick={() => onPick(r.id)} className="grid min-w-0 flex-1 gap-0.5 px-2.5 py-2 text-left">
                <span className="flex items-center gap-1.5">
                  <i aria-hidden className={cn('size-1.5 shrink-0 rounded-full', RUN_STATUS_DOT[r.status])} />
                  <span className="text-[13px] font-medium text-foreground">{RUN_STATUS_LABEL[r.status] ? t(RUN_STATUS_LABEL[r.status]) : r.status}</span>
                  <span className="truncate text-muted-foreground">{r.trigger === 'test' ? t('시험 실행') : `${TRIGGER_LABEL[r.trigger] ? t(TRIGGER_LABEL[r.trigger]) : r.trigger} · v${r.release_no}`}</span>
                  <span className="ml-auto shrink-0 text-muted-foreground tabular-nums">{formatSeconds(runSeconds(r), t)}</span>
                </span>
                <span className="truncate text-muted-foreground">
                  {formatTime(r.started_at)}{r.stopped_at && r.status !== 'rejected' && ` · ${t(r.status === 'failed' ? '{step}에서 실패' : '{step}에서 멈춤', { step: r.stopped_at })}`}
                </span>
              </button>
              {onStop && isActive(r.status) && <Button size="sm" variant="ghost" className="mr-1" disabled={stopping} onClick={() => onStop(r.id)}>{t('멈추기')}</Button>}
            </li>
          ))}
        </ol>
      )}
      {q.isSuccess && q.data.length === LIMIT && <p className="px-2.5 text-xs text-muted-foreground">{t('최근 {n}건만 보여요.', { n: LIMIT })}</p>}
    </div>
  )
}
