// 답이 나오기까지 한 일: 기다리는 동안은 한 줄씩 쌓이고(RunProgress), 답이 나오면 한 줄로 접힌다(StepsSummary).
// 서버가 보내는 진행 단계(step 이벤트, 서버 services/run_steps.py)의 도구 이름과 찾는 말을 그대로 보인다.
import { CheckCircle2, ChevronDown, CircleStop, Hourglass, Loader2, XCircle } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { useElapsed } from '@/api/hooks'
import type { RunStep } from '@/api/types'
import { cn } from '@/lib/utils'

// 걸린 시간은 이 화면에서 질문을 보냈을 때만 잰다 (지난 대화·도중에 연 대화에는 없다)
export type TimedStep = RunStep & { startedAt?: number; seconds?: number }
type Status = RunStep['status'] | 'stopped' // stopped: 하던 중에 실행이 멈춤 (서버는 도는 중으로 남긴다)
type ShownStep = Omit<TimedStep, 'status'> & { status: Status }

const ICON: Record<Status, ReactNode> = {
  running: <Loader2 className="size-3.5 animate-spin text-primary" />,
  done: <CheckCircle2 className="size-3.5 text-success" />,
  failed: <XCircle className="size-3.5 text-destructive" />,
  waiting: <Hourglass className="size-3.5 text-warning" />,
  stopped: <CircleStop className="size-3.5 text-muted-foreground" />,
}
const MODEL_TEXT: Record<'plan' | 'answer', Record<Status, string>> = {
  plan: { running: '무엇을 할지 정하는 중', done: '할 일 정함', failed: '할 일을 정하지 못함', waiting: '할 일 정함', stopped: '할 일을 정하다 멈춤' },
  answer: { running: '답 쓰는 중', done: '답 작성', failed: '답을 쓰지 못함', waiting: '답 작성', stopped: '답을 쓰다 멈춤' },
}

export function formatSeconds(seconds: number) {
  const s = Math.round(seconds)
  return s < 60 ? `${s}초` : `${Math.floor(s / 60)}분 ${s % 60}초`
}

// 받은 단계를 목록에 넣는다. askedAt: 이 화면에서 질문을 보낸 시각. 첫 단계는 보낸 때부터 센다
export function addStep(steps: TimedStep[], step: RunStep, askedAt: number | null, now: number): TimedStep[] {
  const i = steps.findIndex((s) => s.id === step.id)
  const before = steps[i]
  const startedAt = before ? before.startedAt : askedAt === null ? undefined : steps.length ? now : askedAt
  const seconds = before?.status === 'running' && step.status !== 'running' && startedAt !== undefined ? (now - startedAt) / 1000 : before?.seconds
  const next = { ...step, startedAt, seconds }
  return before ? steps.map((s, j) => (j === i ? next : s)) : [...steps, next]
}

const isModel = (s: ShownStep, stage: 'plan' | 'answer') => s.kind === 'model' && s.stage === stage
const isWork = (s: ShownStep) => !s.nested && (s.kind === 'tool' || s.kind === 'subagent')

// 도구를 부를 때마다 다시 세우는 계획은 처음 한 번만 보인다
function visibleSteps(steps: ShownStep[]) {
  const firstPlan = steps.find((s) => isModel(s, 'plan'))
  return steps.filter((s) => s.stage !== 'done' && (s === firstPlan || s.status !== 'done' || !isModel(s, 'plan')))
}

function stepText(s: ShownStep) {
  if (s.kind === 'model') return MODEL_TEXT[s.stage === 'plan' ? 'plan' : 'answer'][s.status]
  if (s.status === 'waiting') return `${s.label} 승인을 요청했어요`
  if (s.kind === 'subagent') return `‘${s.label}’에게 ${{ running: '맡겨서 하는 중', done: '맡김', failed: '맡긴 일 실패', stopped: '맡긴 일 멈춤' }[s.status]}`
  return `${s.label}${{ running: ' 중', done: '', failed: ' 실패', stopped: ' 멈춤' }[s.status]}`
}

function Elapsed({ since }: { since: number }) {
  return formatSeconds(useElapsed(since))
}

function StepList({ steps }: { steps: ShownStep[] }) {
  return (
    <ul className="grid grid-cols-[minmax(0,1fr)] gap-2 text-[13px] leading-5">
      {steps.map((s) => (
        <li key={s.id} className={cn('flex min-w-0 items-start gap-2 text-strong', s.nested && 'pl-5')}>
          <span className="grid h-5 shrink-0 place-items-center">{ICON[s.status]}</span>
          <span className="grid min-w-0 flex-1">
            <span className={cn(s.status === 'running' && 'font-medium text-foreground')}>{stepText(s)}</span>
            {s.detail && <span className="text-xs break-words text-muted-foreground">{s.detail}</span>}
          </span>
          {/* 1초마다 바뀌는 숫자라 화면 읽기 프로그램에는 알리지 않는다 */}
          <span aria-hidden className="shrink-0 text-xs text-muted-foreground tabular-nums">
            {s.status === 'running' ? s.startedAt !== undefined && <Elapsed since={s.startedAt} />
              : s.seconds !== undefined && s.seconds >= 1 && formatSeconds(s.seconds)}
          </span>
        </li>
      ))}
    </ul>
  )
}

// 답을 기다리는 동안. 첫 단계가 오기 전에도 같은 모양으로 시작한다
export function RunProgress({ steps, askedAt }: { steps: TimedStep[]; askedAt: number | null }) {
  const shown = visibleSteps(steps)
  if (!shown.length) shown.push({ id: 'start', kind: 'model', stage: 'plan', label: '', status: 'running', startedAt: askedAt ?? undefined })
  // 마지막 단계가 끝나고 다음 소식(다음 단계나 답)이 올 때까지는 그 단계가 이어지는 것으로 보인다
  const last = shown.length - 1
  if (shown[last].status === 'done' && !shown.some((s) => s.status === 'running')) shown[last] = { ...shown[last], status: 'running' }
  return (
    <div role="status" className="w-full max-w-md rounded-2xl rounded-tl-md border bg-card px-4 py-3 shadow-xs">
      <StepList steps={shown} />
    </div>
  )
}

// 끝낸 일을 처음 한 순서대로 센다 (예: 내규·지침 검색 2번, 계산 1번). 끝내지 못한 일은 까닭을 적는다 (예: 메일 발송 승인 요청)
function summarize(steps: ShownStep[]) {
  const counts = new Map<string, number>()
  for (const s of steps.filter(isWork)) {
    const text = s.status === 'waiting' ? `${s.label} 승인 요청` : s.status === 'done' ? s.label : stepText(s)
    counts.set(text, (counts.get(text) ?? 0) + 1)
  }
  const done = new Set(steps.filter((s) => s.status === 'done').map((s) => s.label))
  return [...counts].map(([text, n]) => (n > 1 || done.has(text) ? `${text} ${n}번` : text)).join(', ') || '답하기 전에 멈췄어요'
}

// 접힌 줄로 보일 것이 있는지. 도구를 쓰지 않은 답에는 붙이지 않는다
export const hasWork = (steps?: TimedStep[]) => !!steps?.some(isWork)

// 답이 나온 뒤: 한 줄 요약을 누르면 한 일을 편다. 승인을 기다리며 멈췄으면 펴 둔다
export function StepsSummary({ steps: received, seconds }: { steps: TimedStep[]; seconds?: number }) {
  const steps = received.map((s): ShownStep => (s.status === 'running' ? { ...s, status: 'stopped' } : s))
  const status = (['stopped', 'failed', 'waiting'] as const).find((x) => steps.some((s) => s.status === x)) ?? 'done'
  const [open, setOpen] = useState(status === 'waiting')
  return (
    <div className="grid w-full max-w-md min-w-0 grid-cols-[minmax(0,1fr)] justify-items-start gap-2">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} aria-label={`한 일 ${open ? '접기' : '펴기'}: ${summarize(steps)}`}
        className="flex max-w-full items-center gap-1.5 rounded-md py-0.5 text-left text-xs text-muted-foreground hover:text-foreground">
        {ICON[status]}
        <span className="min-w-0 truncate">{summarize(steps)}</span>
        {seconds !== undefined && <span className="shrink-0">· {formatSeconds(seconds)}</span>}
        <ChevronDown className={cn('size-3.5 shrink-0 transition-transform', open && 'rotate-180')} />
      </button>
      {open && <div className="w-full rounded-xl border bg-card px-4 py-3"><StepList steps={visibleSteps(steps)} /></div>}
    </div>
  )
}
