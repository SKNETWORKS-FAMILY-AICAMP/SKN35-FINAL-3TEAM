// 실행 기록 (GET /api/workflows/:id/runs, 최근 순). 시험 실행도 같이 나온다 (trigger = test).
import { useQuery } from '@tanstack/react-query'
import { formatSeconds, RUN_STATUS_DOT, RUN_STATUS_LABEL, runSeconds, TRIGGER_LABEL, workflowApi } from '@/api/workflows'
import { QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { useT } from '@/lib/i18n'
import { cn, formatTime } from '@/lib/utils'

const LIMIT = 20

const canStop = (status: string) => ['queued', 'running', 'waiting'].includes(status)

export function RunHistory({ workflowId, activeId, onStop, stopping }: {
  workflowId: string; activeId?: string; onStop?: (id: string) => void; stopping?: boolean
}) {
  const t = useT()
  const q = useQuery({ queryKey: ['workflow', workflowId, 'runs'], queryFn: () => workflowApi.runs(workflowId, LIMIT),
    refetchInterval: (query) => query.state.data?.some((run) => canStop(run.status)) ? 4000 : false })
  return (
    <div className="space-y-2">
      <QueryStatus query={q} />
      {q.isSuccess && !q.data.length && <p className="text-sm text-muted-foreground">{t('아직 실행 기록이 없어요.')}</p>}
      {q.isSuccess && q.data.length > 0 && (
        <ol className="divide-y rounded-xl border bg-card">
          {q.data.map((r) => (
            <li key={r.id} className={cn('grid gap-0.5 px-3 py-2.5 text-xs', r.id === activeId && 'bg-accent/60')}>
              <div className="flex items-center gap-1.5">
                <i aria-hidden className={cn('size-1.5 rounded-full', RUN_STATUS_DOT[r.status])} />
                <span className="font-medium text-foreground">{RUN_STATUS_LABEL[r.status] ? t(RUN_STATUS_LABEL[r.status]) : r.status}</span>
                <span className="rounded bg-surface-2 px-1.5 py-0.5 text-muted-foreground">{TRIGGER_LABEL[r.trigger] ? t(TRIGGER_LABEL[r.trigger]) : r.trigger}</span>
                {r.trigger !== 'test' && <span className="text-muted-foreground">v{r.release_no}</span>}
                <span className="ml-auto text-muted-foreground tabular-nums">{formatSeconds(runSeconds(r), t)}</span>
              </div>
              <div className="flex items-center justify-between gap-2 text-muted-foreground">
                {formatTime(r.started_at)}
                {onStop && canStop(r.status) && <Button size="sm" variant="ghost" disabled={stopping}
                  onClick={() => onStop(r.id)}>멈추기</Button>}
              </div>
              {r.error && <p className={cn(r.status === 'failed' ? 'text-destructive' : 'text-muted-foreground')}>{r.error}</p>}
            </li>
          ))}
        </ol>
      )}
      {q.isSuccess && q.data.length === LIMIT && <p className="text-xs text-muted-foreground">{t('최근 {n}건만 보여요.', { n: LIMIT })}</p>}
    </div>
  )
}
