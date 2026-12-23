// 캔버스 아래 실행 패널. '이번 실행'은 단계마다 상태와 결과 값을 이름: 값 으로 풀어 보이고, '실행 기록'은 지난 실행 목록이다.
// 접어 두면 아래에 한 줄만 남는다. 결과 값은 실행 이벤트(node)의 output 그대로다 (에이전트 출력 변수, 도구 result 등).
// 단계가 시작·끝날 때마다 이벤트가 오니, 도는 동안 머리줄에 '지금: 단계 이름'을 보인다.
import { useQuery } from '@tanstack/react-query'
import { ChevronDown, ChevronUp, Square } from 'lucide-react'
import { useState } from 'react'
import { api } from '@/api/client'
import { useElapsed, useMe } from '@/api/hooks'
import type { Approval, WorkflowNodeType } from '@/api/types'
import { formatSeconds } from '@/api/workflows'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { ApprovalCard } from '@/features/approvals/approval-card'
import { useT } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { kindOf, STATUS_LABEL, TILE, type RunStatus } from './nodes'
import { RunHistory } from './run-history'

export type RunStep = { id: string; status: RunStatus; output?: Record<string, unknown>; activity?: string; startedAt?: number } // activity: 에이전트가 지금 쓰는 도구
export type LiveRun = { threadId: string; test: boolean; status: string; error?: string; steps: RunStep[]; approvals: Approval[] }
export type PanelTab = 'run' | 'history'

const RUN_LABEL: Record<string, string> = { running: '실행 중', waiting: '승인 대기', completed: '완료', failed: '실패', cancelled: '중단' }
const RUN_DOT: Record<string, string> = { running: 'bg-primary', waiting: 'bg-warning', completed: 'bg-success', failed: 'bg-destructive', cancelled: 'bg-muted-foreground' }
const STEP_TONE: Record<RunStatus, string> = {
  running: 'text-primary', done: 'text-success', waiting: 'text-warning', failed: 'text-destructive', skipped: 'text-muted-foreground',
}
const LONG_TEXT = 280 // 이보다 긴 글은 접어 두고 '더 보기'로 편다
const MAX_DEPTH = 2 // 이보다 깊은 값은 JSON 으로 보인다

export function RunPanel({ run, tab, open, onTab, onOpen, nodes, workflowId, canStop, stopping, onStop }: {
  run: LiveRun | null
  tab: PanelTab
  open: boolean
  onTab: (t: PanelTab) => void
  onOpen: (o: boolean) => void
  nodes: { id: string; type: WorkflowNodeType; data: { label: string } }[]
  workflowId: string
  canStop: boolean
  stopping: boolean
  onStop: (runId: string) => void
}) {
  const t = useT()
  const active = run?.status === 'running' || run?.status === 'waiting'
  const now = active ? (run?.steps ?? []).filter((s) => s.status === 'running' || s.status === 'waiting') : []
  const labelOf = (id: string) => nodes.find((n) => n.id === id)?.data.label ?? id
  const tabs: [PanelTab, string][] = [['run', '이번 실행'], ['history', '실행 기록']]
  return (
    <section className={cn('flex min-h-0 flex-col border-t bg-card', open ? 'h-[300px]' : 'h-10')}>
      <div className="flex h-10 shrink-0 items-center gap-1 px-3">
        {tabs.map(([key, label]) => (
          <button key={key} type="button" onClick={() => { onTab(key); onOpen(true) }}
            className={cn('rounded-md px-2.5 py-1 text-[13px] text-muted-foreground', open && tab === key && 'bg-muted font-medium text-foreground')}>
            {t(label)}
            {key === 'run' && run && (
              <span className="ml-1.5 inline-flex items-center gap-1 text-xs">
                <i aria-hidden className={cn('size-1.5 rounded-full', RUN_DOT[run.status] ?? 'bg-muted-foreground')} />
                {RUN_LABEL[run.status] ? t(RUN_LABEL[run.status]) : run.status}
              </span>
            )}
          </button>
        ))}
        {now.length > 0 && (
          <span className="ml-2 inline-flex min-w-0 items-center gap-1.5 truncate rounded-full bg-primary/10 px-2.5 py-0.5 text-xs font-medium text-primary">
            <i aria-hidden className="size-1.5 shrink-0 animate-pulse rounded-full bg-primary" />
            <span className="truncate">{t('지금: {list}', { list: now.map((s) => labelOf(s.id)).join(', ') })}</span>
          </span>
        )}
        <div className="ml-auto flex items-center gap-1">
          {canStop && active && run && (
            <Button size="sm" variant="outline" disabled={stopping} onClick={() => onStop(run.threadId)}><Square /> {t('멈추기')}</Button>
          )}
          <Button size="icon-sm" variant="ghost" aria-label={open ? t('실행 패널 접기') : t('실행 패널 펴기')} onClick={() => onOpen(!open)}>
            {open ? <ChevronDown /> : <ChevronUp />}
          </Button>
        </div>
      </div>
      {open && (
        <div className="min-h-0 flex-1 overflow-auto px-4 pb-4">
          {tab === 'history'
            ? <RunHistory workflowId={workflowId} activeId={run?.threadId} onStop={canStop ? onStop : undefined} stopping={stopping} />
            : <RunDetail run={run} nodes={nodes} />}
        </div>
      )}
    </section>
  )
}

function RunDetail({ run, nodes }: { run: LiveRun | null; nodes: { id: string; type: WorkflowNodeType; data: { label: string } }[] }) {
  const t = useT()
  if (!run) return <p className="py-6 text-center text-sm text-muted-foreground">{t("'시험 실행'이나 '실행'을 누르면 단계별 결과가 여기 나와요.")}</p>
  return (
    <div className="space-y-3">
      <p className="text-xs text-muted-foreground">
        {run.test ? t('저장한 초안으로 돌린 시험 실행이에요. 실행 통계에는 들어가지 않아요.') : t('게시한 버전으로 돌린 실행이에요.')}
        {run.status === 'running' && ` ${t('단계가 끝날 때마다 결과가 여기 쌓여요.')}`}
      </p>
      {run.error && <p className="rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{run.error}</p>}
      {run.approvals.map((a) => <ApprovalCard key={a.id} approval={a} compact />)}
      {run.steps.length > 0 && (
        <ol className="grid gap-2 lg:grid-cols-2">
          {run.steps.map((s) => {
            const node = nodes.find((n) => n.id === s.id)
            return <StepCard key={s.id} step={s} active={run.status === 'running' || run.status === 'waiting'} type={node?.type} label={node?.data.label ?? s.id} />
          })}
        </ol>
      )}
    </div>
  )
}

function StepCard({ step, active, type, label }: { step: RunStep; active: boolean; type?: WorkflowNodeType; label: string }) {
  const t = useT()
  const k = type && kindOf(type)
  const entries = Object.entries(step.output ?? {})
  const running = step.status === 'running'
  const stopped = running && !active // 실행을 멈추면 돌던 칸은 끝났다는 소식이 오지 않는다
  return (
    <li className="overflow-hidden rounded-xl border bg-background">
      <div className="flex items-center gap-2.5 border-b px-3 py-2">
        {k && type && <span className={cn('grid size-6 shrink-0 place-items-center rounded-md text-white [&_svg]:size-3.5', TILE[type])}><k.icon /></span>}
        <span className="min-w-0 flex-1 truncate text-sm font-medium">{label}</span>
        <span className={cn('shrink-0 text-xs font-medium', STEP_TONE[stopped ? 'skipped' : step.status])}>
          {stopped ? t('중단') : t(STATUS_LABEL[step.status])}{running && active && step.startedAt && <Elapsed since={step.startedAt} />}
        </span>
      </div>
      <dl className="space-y-2 px-3 py-2.5 text-[13px]">
        {entries.length ? entries.map(([key, value]) => (
          <div key={key} className="grid gap-0.5">
            <dt className="text-xs text-muted-foreground">{key === 'error' ? t('오류') : key}</dt>
            <dd className={cn(key === 'error' && 'text-destructive')}><OutputValue value={value} depth={0} /></dd>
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
