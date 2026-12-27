// 캔버스 아래 실행 패널. '이번 실행'은 방금 시작한 실행, '실행 기록'은 왼쪽에서 고른 지난 실행을 단계마다 상태와 결과 값으로 보인다.
// 접어 두면 아래에 한 줄만 남는다. 단계가 시작·끝날 때마다 이벤트가 오니, 도는 동안 머리줄에 '지금: 단계 이름'을 보인다.
import { useQuery } from '@tanstack/react-query'
import { ChevronDown, ChevronUp, Play, Square } from 'lucide-react'
import { useState } from 'react'
import { api } from '@/api/client'
import { useMe } from '@/api/hooks'
import type { Approval, FieldDef, WorkflowGraph } from '@/api/types'
import { isActive, RUN_STATUS_DOT, RUN_STATUS_LABEL, type WorkflowRunDetail, type WorkflowRunStatus } from '@/api/workflows'
import { QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { ApprovalCard } from '@/features/approvals/approval-card'
import { useT } from '@/lib/i18n'
import { cn, formatTime } from '@/lib/utils'
import { RunHistory } from './run-history'
import type { RunView, useRunRecord } from './run-model'
import { StepCard, useInputText } from './step-result'

export type PanelTab = 'run' | 'history'

export function RunPanel({ run, record, graph, tab, open, onTab, onOpen, workflowId, canStop, stopping, onStop, pickedId, onPick, onRerun }: {
  run?: RunView | null // 이번 실행. undefined 면 '이번 실행' 탭이 없다 (공유받은 사람 화면)
  record: ReturnType<typeof useRunRecord> // 실행 기록에서 고른 실행
  graph: WorkflowGraph // 이번 실행의 단계 이름을 찾을 그래프
  tab: PanelTab
  open: boolean
  onTab: (t: PanelTab) => void
  onOpen: (o: boolean) => void
  workflowId: string
  canStop: boolean
  stopping: boolean
  onStop: (runId: string) => void
  pickedId: string | null
  onPick: (runId: string) => void
  onRerun?: (detail: WorkflowRunDetail) => void
}) {
  const t = useT()
  const shown = tab === 'history' ? record.run : run
  const active = !!shown && isActive(shown.status)
  const now = active ? shown.steps.filter((s) => s.status === 'running' || s.status === 'waiting') : []
  const nodes = (tab === 'history' ? record.detail?.graph : graph)?.nodes ?? []
  const labelOf = (id: string) => nodes.find((n) => n.id === id)?.data.label ?? id
  const tabs: [PanelTab, string][] = [...(run === undefined ? [] : [['run', '이번 실행'] as [PanelTab, string]]), ['history', '실행 기록']]
  return (
    <section className={cn('flex min-h-0 shrink-0 flex-col border-t bg-card', open ? 'h-[45%] min-h-[300px]' : 'h-10')}>
      <div className="flex h-10 shrink-0 items-center gap-1 border-b px-3">
        {tabs.map(([key, label]) => (
          <button key={key} type="button" onClick={() => { onTab(key); onOpen(true) }}
            className={cn('shrink-0 rounded-md px-2.5 py-1 text-[13px] whitespace-nowrap text-muted-foreground', open && tab === key && 'bg-muted font-medium text-foreground')}>
            {t(label)}
            {key === 'run' && run && <RunState status={run.status} className="ml-1.5" />}
          </button>
        ))}
        {now.length > 0 && (
          <span className="ml-2 inline-flex min-w-0 items-center gap-1.5 truncate rounded-full bg-primary/10 px-2.5 py-0.5 text-xs font-medium text-primary">
            <i aria-hidden className="size-1.5 shrink-0 animate-pulse rounded-full bg-primary" />
            <span className="truncate">{t('지금: {list}', { list: now.map((s) => labelOf(s.id)).join(', ') })}</span>
          </span>
        )}
        <div className="ml-auto flex items-center gap-1">
          {canStop && active && (
            <Button size="sm" variant="outline" disabled={stopping} onClick={() => onStop(shown.threadId)}><Square /> {t('멈추기')}</Button>
          )}
          <Button size="icon-sm" variant="ghost" aria-label={open ? t('실행 패널 접기') : t('실행 패널 펴기')} onClick={() => onOpen(!open)}>
            {open ? <ChevronDown /> : <ChevronUp />}
          </Button>
        </div>
      </div>
      {open && tab === 'run' && (
        <div className="min-h-0 flex-1 overflow-auto px-4 py-3">
          {run ? (
            <div className="space-y-3">
              <p className="text-xs text-muted-foreground">
                {run.test ? t('저장한 초안으로 돌린 시험 실행이에요.') : t('게시한 버전으로 돌린 실행이에요.')}
                {run.status === 'running' && ` ${t('단계가 끝날 때마다 결과가 여기 쌓여요.')}`}
              </p>
              <RunSteps run={run} graph={graph} />
            </div>
          ) : <p className="py-6 text-center text-sm text-muted-foreground">{t("'시험 실행'이나 '실행'을 누르면 단계별 결과가 여기 나와요.")}</p>}
        </div>
      )}
      {open && tab === 'history' && (
        <div className="grid min-h-0 flex-1 grid-cols-[minmax(220px,290px)_minmax(0,1fr)]">
          <div className="overflow-auto border-r p-2">
            <RunHistory workflowId={workflowId} pickedId={pickedId} onPick={onPick} onStop={canStop ? onStop : undefined} stopping={stopping} />
          </div>
          <div className="overflow-auto px-4 py-3">
            {pickedId ? <QueryStatus query={record.query} /> : <p className="py-6 text-center text-sm text-muted-foreground">{t('왼쪽에서 실행을 고르면 그때 단계별 결과를 볼 수 있어요.')}</p>}
            {record.detail && record.run && <RunRecord detail={record.detail} run={record.run} graph={graph} onRerun={onRerun} />}
          </div>
        </div>
      )}
    </section>
  )
}

export function RunState({ status, className }: { status: string; className?: string }) {
  const t = useT()
  const label = RUN_STATUS_LABEL[status as WorkflowRunStatus]
  return (
    <span className={cn('inline-flex items-center gap-1 text-xs', className)}>
      <i aria-hidden className={cn('size-1.5 rounded-full', RUN_STATUS_DOT[status as WorkflowRunStatus] ?? 'bg-muted-foreground')} />{label ? t(label) : status}
    </span>
  )
}

function RunRecord({ detail, run, graph, onRerun }: { detail: WorkflowRunDetail; run: RunView; graph: WorkflowGraph; onRerun?: (detail: WorkflowRunDetail) => void }) {
  const t = useT()
  // 한 단계만 돌린 기록에는 값을 준 앞 단계가 없어, 그 단계는 지금 그래프에서 찾는다
  const known: WorkflowGraph = { ...detail.graph, nodes: [...detail.graph.nodes, ...graph.nodes.filter((n) => !detail.graph.nodes.some((x) => x.id === n.id))] }
  const pending = Object.values(detail.approvals).filter((a) => a.status === 'pending' && !run.approvals.some((x) => x.id === a.id))
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1.5">
        <strong className="text-sm">{t('{time} 실행', { time: formatTime(detail.started_at) })}</strong>
        <RunState status={run.status} className="rounded-full border bg-surface-2 px-2.5 py-0.5" />
        <span className="flex min-w-0 flex-wrap gap-x-2 text-xs text-muted-foreground">
          {detail.graph.inputs.filter((f) => f.key in detail.inputs).map((f) => <InputValue key={f.key} field={f} value={detail.inputs[f.key]} />)}
        </span>
        {onRerun && !isActive(run.status) && (
          <Button size="sm" variant="outline" className="ml-auto" onClick={() => onRerun(detail)}><Play /> {t('같은 값으로 다시 실행')}</Button>
        )}
      </div>
      {isActive(run.status) && pending.map((a) => <PendingApproval key={a.id} id={a.id} />)}
      <RunSteps run={run} graph={known} />
    </div>
  )
}

function InputValue({ field, value }: { field: FieldDef; value: unknown }) {
  const text = useInputText(field, value)
  return <span className="max-w-60 truncate" title={text}>{field.description || field.key} <span className="text-foreground/80">{text}</span></span>
}

// 새로 고친 뒤에도 기다리는 승인을 여기서 결정할 수 있게 한다
function PendingApproval({ id }: { id: number }) {
  const approval = useQuery({ queryKey: ['approval', id], queryFn: () => api.approvals.get(id), retry: false }).data
  return approval?.status === 'pending' ? <ApprovalCard approval={approval} compact /> : null
}

function RunSteps({ run, graph }: { run: RunView; graph: WorkflowGraph }) {
  const active = isActive(run.status)
  return (
    <>
      {run.error && <p className="rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{run.error}</p>}
      {run.approvals.map((a) => <ApprovalCard key={a.id} approval={a} compact />)}
      {run.steps.length > 0 && (
        <ol className="grid gap-2 lg:grid-cols-2">
          {run.steps.map((s) => (
            <StepCard key={s.id} step={s} active={active} graph={graph} inputs={run.inputs} />
          ))}
        </ol>
      )}
    </>
  )
}

// 실행 중 내가 결정할 승인이 오면 바로 팝업으로 묻는다. 결정하면 닫히고, 그냥 닫으면 아래 패널 카드나 알림함에서 결정한다.
export function ApprovalPrompt({ approvals }: { approvals: Approval[] }) {
  const t = useT()
  const me = useMe().data
  const [closed, setClosed] = useState<number[]>([])
  const mine = approvals.find((a) => a.status === 'pending' && (a.approver ?? a.requester).id === me?.id && !closed.includes(a.id))
  const { data: latest } = useQuery({ queryKey: ['approval', mine?.id], queryFn: () => api.approvals.get(mine!.id), enabled: !!mine, initialData: mine })
  const open = !!mine && latest?.status === 'pending'
  return (
    <Dialog open={open} onOpenChange={(shown) => { if (!shown && mine) setClosed((ids) => [...ids, mine.id]) }}>
      {mine && <DialogContent className="max-h-[85vh] overflow-auto">
        <DialogHeader>
          <DialogTitle>{t('승인이 필요해요')}</DialogTitle>
          <DialogDescription>{t('결정하면 실행을 이어 가요. 닫으면 아래 실행 패널이나 알림함에서 결정할 수 있어요.')}</DialogDescription>
        </DialogHeader>
        <ApprovalCard key={mine.id} approval={mine} compact />
      </DialogContent>}
    </Dialog>
  )
}
