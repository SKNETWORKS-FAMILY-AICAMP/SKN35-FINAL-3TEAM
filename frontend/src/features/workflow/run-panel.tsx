// 캔버스 아래 실행 패널. '이번 실행'은 방금 시작한 실행, '실행 기록'은 왼쪽에서 고른 지난 실행을 단계마다 상태와 결과 값으로 보인다.
// 접어 두면 아래에 한 줄만 남는다. 단계가 시작·끝날 때마다 이벤트가 오니, 도는 동안 머리줄에 '지금: 단계 이름'을 보인다.
import { useQuery } from '@tanstack/react-query'
import { ChevronDown, ChevronUp, Play, Square } from 'lucide-react'
import { useState } from 'react'
import { api } from '@/api/client'
import { useElapsed, useMe } from '@/api/hooks'
import { meApi } from '@/api/me'
import type { Approval, FieldDef, WorkflowGraph, WorkflowNode } from '@/api/types'
import { formatSeconds, isActive, RUN_STATUS_DOT, RUN_STATUS_LABEL, type WorkflowRunDetail, type WorkflowRunStatus } from '@/api/workflows'
import { QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { ApprovalCard } from '@/features/approvals/approval-card'
import { useT, type T } from '@/lib/i18n'
import { cn, formatTime } from '@/lib/utils'
import { kindOf, STATUS_LABEL, TILE, type RunStatus } from './nodes'
import { RunHistory } from './run-history'
import type { RunStep, RunView, useRunRecord } from './run-model'

export type PanelTab = 'run' | 'history'

const STEP_TONE: Record<RunStatus, string> = {
  running: 'text-primary', done: 'text-success', waiting: 'text-warning', failed: 'text-destructive', skipped: 'text-muted-foreground',
}
// 서버가 정한 결과 이름 → 화면 말. 직접 정한 이름은 설명(없으면 이름 그대로)을 보인다
const OUTPUT_LABEL: Record<string, string> = { reply: '답', result: '결과', results: '항목별 결과', count: '개수', error: '오류', waited_until: '기다린 시각' }
const LONG_TEXT = 280 // 이보다 긴 글은 접어 두고 '더 보기'로 편다
const MAX_DEPTH = 2 // 이보다 깊은 값은 JSON 으로 보인다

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
            className={cn('rounded-md px-2.5 py-1 text-[13px] text-muted-foreground', open && tab === key && 'bg-muted font-medium text-foreground')}>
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
                {run.test ? t('저장한 초안으로 돌린 시험 실행이에요. 실행 통계에는 들어가지 않아요.') : t('게시한 버전으로 돌린 실행이에요.')}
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
            {record.detail && record.run && <RunRecord detail={record.detail} run={record.run} onRerun={onRerun} />}
          </div>
        </div>
      )}
    </section>
  )
}

function RunState({ status, className }: { status: string; className?: string }) {
  const t = useT()
  const label = RUN_STATUS_LABEL[status as WorkflowRunStatus]
  return (
    <span className={cn('inline-flex items-center gap-1 text-xs', className)}>
      <i aria-hidden className={cn('size-1.5 rounded-full', RUN_STATUS_DOT[status as WorkflowRunStatus] ?? 'bg-muted-foreground')} />{label ? t(label) : status}
    </span>
  )
}

function RunRecord({ detail, run, onRerun }: { detail: WorkflowRunDetail; run: RunView; onRerun?: (detail: WorkflowRunDetail) => void }) {
  const t = useT()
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
      <RunSteps run={run} graph={detail.graph} />
    </div>
  )
}

function InputValue({ field, value }: { field: FieldDef; value: unknown }) {
  const t = useT()
  const file = useQuery({ queryKey: ['attachment', String(value)], queryFn: () => meApi.attachments.get(Number(value)), enabled: field.type === 'file', retry: false }).data
  const text = field.type === 'file' ? file?.filename ?? t('지금은 볼 수 없는 파일') : field.type === 'boolean' ? t(value ? '예' : '아니요') : String(value)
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
            <StepCard key={s.id} step={s} active={active} node={graph.nodes.find((n) => n.id === s.id)}
              rejectedPath={graph.edges.some((e) => e.source === s.id && e.branch === 'rejected')} />
          ))}
        </ol>
      )}
    </>
  )
}

// 단계 결과를 '이름: 값'으로. 승인·알림처럼 서버 값이 화면 말이 아닌 것은 문장으로 바꾼다
function outputRows(node: WorkflowNode | undefined, output: Record<string, unknown>, rejectedPath: boolean, t: T): [string, unknown][] {
  if (node?.type === 'approval' && 'outcome' in output) {
    const next = output.branch === 'approved' ? '승인 갈래로 진행' : rejectedPath ? '반려 갈래로 진행' : '여기서 실행을 멈췄어요'
    return [[t('결과'), t(next)]]
  }
  if (node?.type === 'notify' && 'notified' in output) return [[t('결과'), t('알림을 {n}명에게 보냈어요', { n: Number(output.notified) })]]
  if (node?.type === 'notify' && 'sent' in output) return [[t('결과'), t('메일을 보냈어요')]]
  const fields = node && 'outputs' in node.data ? (node.data.outputs as { key: string; description?: string }[]) : []
  return Object.entries(output).map(([key, value]) => [
    fields.find((f) => f.key === key)?.description || (OUTPUT_LABEL[key] ? t(OUTPUT_LABEL[key]) : key),
    key === 'waited_until' ? formatTime(String(value)) : value,
  ])
}

function StepCard({ step, active, node, rejectedPath }: { step: RunStep; active: boolean; node?: WorkflowNode; rejectedPath: boolean }) {
  const t = useT()
  const k = node && kindOf(node.type)
  const failed = !!step.output && 'error' in step.output
  const rows = step.output ? outputRows(node, step.output, rejectedPath, t) : []
  const running = step.status === 'running'
  const stopped = running && !active // 실행을 멈추면 돌던 칸은 끝났다는 소식이 오지 않는다
  const outcome = node?.type === 'approval' ? step.output?.outcome : undefined
  const state = outcome ? t(outcome === 'approved' ? '승인' : outcome === 'timeout' ? '기한 지남' : '반려', undefined, '상태') : t(stopped ? '중단' : STATUS_LABEL[step.status])
  return (
    <li className="overflow-hidden rounded-xl border bg-background">
      <div className="flex items-center gap-2.5 border-b px-3 py-2">
        {k && node && <span className={cn('grid size-6 shrink-0 place-items-center rounded-md text-white [&_svg]:size-3.5', TILE[node.type])}><k.icon /></span>}
        <span className="min-w-0 flex-1 truncate text-sm font-medium">{node?.data.label ?? step.id}</span>
        <span className={cn('shrink-0 text-xs font-medium', outcome && outcome !== 'approved' ? 'text-warning' : STEP_TONE[stopped ? 'skipped' : step.status])}>
          {state}
          {outcome ? step.decidedBy && ` · ${step.decidedBy}` : step.seconds !== undefined && <span className="tabular-nums"> · {formatSeconds(step.seconds, t)}</span>}
          {running && active && step.startedAt && <Elapsed since={step.startedAt} />}
        </span>
      </div>
      <dl className="space-y-2 px-3 py-2.5 text-[13px]">
        {rows.length ? rows.map(([name, value]) => (
          <div key={name} className="grid gap-0.5">
            <dt className="text-xs text-muted-foreground">{name}</dt>
            <dd className={cn(failed && 'text-destructive')}><OutputValue value={value} depth={0} /></dd>
          </div>
        )) : <p className="text-xs text-muted-foreground">{stopped ? t('끝나기 전에 멈췄어요.') : running ? step.activity ?? t('도는 중…') : step.status === 'waiting' ? t('승인을 기다려요.') : t('넘긴 값이 없어요.')}</p>}
      </dl>
    </li>
  )
}

// 돌기 시작한 뒤 흐른 시간. 오래 걸려도 멈춘 것이 아님을 보인다
function Elapsed({ since }: { since: number }) {
  const t = useT()
  return <span className="tabular-nums"> · {formatSeconds(useElapsed(since), t)}</span>
}

// 값 모양대로 보인다: 글은 줄바꿈 그대로(길면 접기), 목록은 줄마다, 묶음은 이름: 값, 너무 깊으면 JSON
export function OutputValue({ value, depth }: { value: unknown; depth: number }) {
  const t = useT()
  const [more, setMore] = useState(false)
  if (value === null || value === undefined || value === '') return <span className="text-muted-foreground">{t('(비어 있음)')}</span>
  if (typeof value === 'string') {
    const long = value.length > LONG_TEXT
    return (
      <span className="whitespace-pre-wrap break-words">
        {long && !more ? `${value.slice(0, LONG_TEXT)}…` : value}
        {long && <button type="button" className="ml-1 text-xs text-primary hover:underline" onClick={() => setMore(!more)}>{more ? t('접기') : t('더 보기')}</button>}
      </span>
    )
  }
  if (typeof value !== 'object') return <span className="tabular-nums">{String(value)}</span>
  if (depth >= MAX_DEPTH) return <pre className="overflow-x-auto rounded-md bg-muted px-2 py-1.5 text-xs">{JSON.stringify(value, null, 2)}</pre>
  if (Array.isArray(value)) {
    if (!value.length) return <span className="text-muted-foreground">{t('(빈 목록)')}</span>
    return (
      <ol className="list-decimal space-y-1 pl-5">
        {value.map((v, i) => <li key={i}><OutputValue value={v} depth={depth + 1} /></li>)}
      </ol>
    )
  }
  return (
    <dl className="space-y-1 border-l-2 pl-2.5">
      {Object.entries(value).map(([k, v]) => (
        <div key={k}><dt className="inline text-xs text-muted-foreground">{k}: </dt><dd className="inline"><OutputValue value={v} depth={depth + 1} /></dd></div>
      ))}
    </dl>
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
