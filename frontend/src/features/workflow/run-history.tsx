// 실행 기록 (GET /api/workflows/:id/runs, 최근 순). 시험 실행도 같이 나온다 (trigger = test).
import { useQuery } from '@tanstack/react-query'
import { formatSeconds, RUN_STATUS_DOT, RUN_STATUS_LABEL, runSeconds, TRIGGER_LABEL, workflowApi } from '@/api/workflow-extra'
import { QueryStatus } from '@/components/layout'
import { cn, formatTime } from '@/lib/utils'

const LIMIT = 20

export function RunHistory({ workflowId, activeId }: { workflowId: string; activeId?: string }) {
  const q = useQuery({ queryKey: ['workflow', workflowId, 'runs'], queryFn: () => workflowApi.runs(workflowId, LIMIT) })
  return (
    <div className="space-y-2">
      <QueryStatus query={q} />
      {q.isSuccess && !q.data.length && <p className="text-sm text-muted-foreground">아직 실행 기록이 없어요.</p>}
      {q.isSuccess && q.data.length > 0 && (
        <ol className="divide-y rounded-xl border bg-card">
          {q.data.map((r) => (
            <li key={r.id} className={cn('grid gap-0.5 px-3 py-2.5 text-xs', r.id === activeId && 'bg-accent/60')}>
              <div className="flex items-center gap-1.5">
                <i aria-hidden className={cn('size-1.5 rounded-full', RUN_STATUS_DOT[r.status])} />
                <span className="font-medium text-foreground">{RUN_STATUS_LABEL[r.status] ?? r.status}</span>
                <span className="rounded bg-surface-2 px-1.5 py-0.5 text-muted-foreground">{TRIGGER_LABEL[r.trigger] ?? r.trigger}</span>
                {r.trigger !== 'test' && <span className="text-muted-foreground">v{r.release_no}</span>}
                <span className="ml-auto text-muted-foreground tabular-nums">{formatSeconds(runSeconds(r))}</span>
              </div>
              <div className="text-muted-foreground">{formatTime(r.started_at)}</div>
            </li>
          ))}
        </ol>
      )}
      {q.isSuccess && q.data.length === LIMIT && <p className="text-xs text-muted-foreground">최근 {LIMIT}건만 보여요.</p>}
    </div>
  )
}
