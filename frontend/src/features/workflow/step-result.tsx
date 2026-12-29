// 단계 하나의 결과: 아래 실행 패널의 카드(StepCard)와, 오른쪽 설정 칸 옆 탭(StartTest·StepTest)이 같이 쓴다. RunResult 는 실행 전체가 내놓은 결과.
import { useQuery } from '@tanstack/react-query'
import { Play } from 'lucide-react'
import { useState, type Dispatch, type ReactNode, type SetStateAction } from 'react'
import { useElapsed } from '@/api/hooks'
import { meApi } from '@/api/me'
import type { FieldDef, WorkflowGraph, WorkflowNode } from '@/api/types'
import { formatSeconds, isActive, type WorkflowRunDetail } from '@/api/workflows'
import { Button } from '@/components/ui/button'
import { Markdown } from '@/features/chat/markdown'
import { useT, type T } from '@/lib/i18n'
import { cn, formatTime } from '@/lib/utils'
import { branchesOf, inputNames, kindOf, OUTPUT_LABEL, STATUS_LABEL, TILE, type FlowNode, type RunStatus } from './nodes'
import { inputsReady } from './run-input-values'
import { InputsHint, RunInputFields } from './run-inputs'
import { resultsOf, stepNeeds, type RunStep, type RunView } from './run-model'

const STEP_TONE: Record<RunStatus, string> = {
  running: 'text-primary', done: 'text-success', waiting: 'text-warning', failed: 'text-destructive', skipped: 'text-muted-foreground',
}
const LONG_TEXT = 280 // 이보다 긴 글은 접어 두고 '더 보기'로 편다
const MAX_DEPTH = 2 // 이보다 깊은 값은 JSON 으로 보인다

export function useInputText(field: FieldDef, value: unknown) {
  const t = useT()
  const file = useQuery({ queryKey: ['attachment', String(value)], queryFn: () => meApi.attachments.get(Number(value)), enabled: field.type === 'file', retry: false }).data
  return field.type === 'file' ? file?.filename ?? t('지금은 볼 수 없는 파일') : field.type === 'boolean' ? t(value ? '예' : '아니요') : String(value)
}

// 단계 결과를 '이름: 값'으로. 승인·분기·알림처럼 서버 값이 화면 말이 아닌 것은 문장으로 바꾼다
function outputRows(node: WorkflowNode | undefined, output: Record<string, unknown>, graph: WorkflowGraph, t: T): [key: string, name: string, value: unknown][] {
  if (node?.type === 'approval' && 'outcome' in output) {
    const rejectedPath = graph.edges.some((e) => e.source === node.id && e.branch === 'rejected')
    const next = output.branch === 'approved' ? '승인 갈래로 진행' : rejectedPath ? '반려 갈래로 진행' : '여기서 실행을 멈췄어요'
    return [['outcome', t('결과'), t(next)]]
  }
  if ((node?.type === 'switch' || node?.type === 'condition') && 'branch' in output) {
    const taken = branchesOf({ type: node.type, data: { ...node.data, names: inputNames(graph.inputs) } }, t).find((b) => b.id === output.branch)
    return [['branch', t('결과'), t("'{name}' 갈래로 진행", { name: taken?.label ?? String(output.branch) })]]
  }
  if (node?.type === 'notify' && 'notified' in output) return [['notified', t('결과'), t('알림을 {n}명에게 보냈어요', { n: Number(output.notified) })]]
  if (node?.type === 'notify' && 'sent' in output) return [['sent', t('결과'), t('메일을 보냈어요')]]
  const fields = node && 'outputs' in node.data ? (node.data.outputs as { key: string; description?: string }[]) : []
  return Object.entries(output).map(([key, value]) => [
    key,
    fields.find((f) => f.key === key)?.description || (OUTPUT_LABEL[key] ? t(OUTPUT_LABEL[key]) : key),
    key === 'waited_until' ? formatTime(String(value)) : value,
  ])
}

// 에이전트가 쓴 글인지 (에이전트 단계의 값이거나, 그 값만 넣은 종료·변수 값. 변수를 여러 번 거쳐도 따라간다). 이런 글만 굵게·목록 모양을 살린다.
// 도구 결과나 적은 값은 별표가 곱하기일 수 있어(100*1.1) 글 그대로 보인다
function byAgent(graph: WorkflowGraph, node: WorkflowNode | undefined, key: string, passed: string[] = []): boolean {
  if (!node || passed.includes(node.id)) return false
  if (node.type === 'agent' || node.type === 'loop') return key !== 'error'
  const made = node.type === 'end' ? node.data.outputs : node.type === 'transform' ? node.data.assignments : []
  const sources = [...(made.find((o) => o.key === key)?.value ?? '').matchAll(/\{\{\s*([^.{}\s]+)(?:\.([^.{}\s]+))?/g)]
  return sources.length > 0 && sources.every(([, id, from = '']) => byAgent(graph, graph.nodes.find((n) => n.id === id), from, [...passed, node.id]))
}

// 시작 칸: 넣은 입력값
function InputRow({ field, value }: { field: FieldDef; value: unknown }) {
  return <Row name={field.description || field.key}><OutputValue value={useInputText(field, value)} depth={0} /></Row>
}

const Row = ({ name, side, children }: { name: string; side?: ReactNode; children: ReactNode }) => (
  <div className="grid gap-0.5">
    <dt className="flex justify-between gap-2 text-xs text-muted-foreground"><span className="min-w-0 truncate">{name}</span>{side && <span className="shrink-0">{side}</span>}</dt>
    <dd className="min-w-0">{children}</dd>
  </div>
)

// 단계 상태 한 줄: 완료 · 15초, 승인 · 결정한 사람, 도는 중이면 흐른 시간
function StepState({ step, active, node }: { step: RunStep; active: boolean; node?: WorkflowNode }) {
  const t = useT()
  const running = step.status === 'running'
  const stopped = running && !active // 실행을 멈추면 돌던 칸은 끝났다는 소식이 오지 않는다
  const outcome = node?.type === 'approval' ? step.output?.outcome : undefined
  const state = outcome ? t(outcome === 'approved' ? '승인' : outcome === 'timeout' ? '기한 지남' : '반려', undefined, '상태') : t(stopped ? '중단' : STATUS_LABEL[step.status])
  return (
    <span className={cn('shrink-0 text-xs font-medium', outcome && outcome !== 'approved' ? 'text-warning' : STEP_TONE[stopped ? 'skipped' : step.status])}>
      {state}
      {outcome ? step.decidedBy && ` · ${step.decidedBy}` : (step.seconds ?? 0) >= 1 && <span className="tabular-nums"> · {formatSeconds(step.seconds, t)}</span>}
      {running && active && step.startedAt && <Elapsed since={step.startedAt} />}
    </span>
  )
}

// 단계가 넘긴 값. 시작 단계는 넣은 입력값
function StepBody({ step, active, node, graph, inputs }: { step: RunStep; active: boolean; node?: WorkflowNode; graph: WorkflowGraph; inputs: RunView['inputs'] }) {
  const t = useT()
  const failed = !!step.output && 'error' in step.output
  const rows = step.output ? outputRows(node, step.output, graph, t) : []
  const given = node?.type === 'start' ? graph.inputs.filter((f) => f.key in inputs) : []
  const running = step.status === 'running'
  return (
    <dl className="space-y-2 text-[13px]">
      {given.length ? given.map((f) => <InputRow key={f.key} field={f} value={inputs[f.key]} />) : rows.length ? rows.map(([key, name, value]) => (
        <Row key={key} name={name}><div className={cn(failed && 'text-destructive')}><OutputValue value={value} depth={0} rich={byAgent(graph, node, key)} /></div></Row>
      )) : <p className="text-xs text-muted-foreground">{running && !active ? t('끝나기 전에 멈췄어요.') : running ? step.activity ?? t('도는 중…') : step.status === 'waiting' ? t('승인을 기다려요.') : t('넘긴 값이 없어요.')}</p>}
    </dl>
  )
}

export function StepCard({ step, active, graph, inputs }: { step: RunStep; active: boolean; graph: WorkflowGraph; inputs: RunView['inputs'] }) {
  const node = graph.nodes.find((n) => n.id === step.id)
  const k = node && kindOf(node.type)
  return (
    <li className="overflow-hidden rounded-xl border bg-background">
      <div className="flex items-center gap-2.5 border-b px-3 py-2">
        {k && node && <span className={cn('grid size-6 shrink-0 place-items-center rounded-md text-white [&_svg]:size-3.5', TILE[node.type])}><k.icon /></span>}
        <span className="min-w-0 flex-1 truncate text-sm font-medium">{node?.data.label ?? step.id}</span>
        <StepState step={step} active={active} node={node} />
      </div>
      <div className="px-3 py-2.5"><StepBody step={step} active={active} node={node} graph={graph} inputs={inputs} /></div>
    </li>
  )
}

// 실행이 내놓은 결과: 종료 단계가 내보낸 값, 없으면 에이전트의 마지막 답. 접지 않고 다 보인다. 둘 다 없으면 null
export function RunResult({ detail: { graph, outputs, reply } }: { detail: WorkflowRunDetail }) {
  const t = useT()
  const rows = graph.nodes.filter((n) => n.type === 'end').flatMap((n) => outputRows(n, outputs[n.id] ?? {}, graph, t)
    .map(([key, name, value]) => ({ id: `${n.id}.${key}`, name, value: <OutputValue value={value} depth={0} rich={byAgent(graph, n, key)} full /> })))
  if (rows.length === 1) return rows[0].value // 하나뿐이면 이름 없이 바로 보인다
  if (rows.length) return <dl className="space-y-3">{rows.map((r) => <Row key={r.id} name={r.name}>{r.value}</Row>)}</dl>
  return reply ? <Markdown text={reply} /> : null
}

const ranAt = (step: RunStep | undefined) => step?.startedAt && formatTime(new Date(step.startedAt).toISOString())

function Block({ title, side, children }: { title: string; side?: ReactNode; children: ReactNode }) {
  return (
    <section className="space-y-2.5 border-t px-4 py-4">
      <div className="flex items-baseline justify-between gap-2"><h3 className="text-xs font-semibold text-strong">{title}</h3>{side}</div>
      {children}
    </section>
  )
}

// 시작 단계의 '시험 값' 탭: 시험 실행에 넣을 값을 적고 처음부터 돌린다
export function StartTest({ fields, values, onValues, busy, onRun }: {
  fields: FieldDef[]; values: Record<string, string>; onValues: Dispatch<SetStateAction<Record<string, string>>>; busy: boolean; onRun: () => void
}) {
  const t = useT()
  const ready = inputsReady(fields, values)
  return (
    <div className="space-y-4 px-4 py-4">
      {fields.length ? <RunInputFields fields={fields} values={values} onChange={onValues} />
        : <p className="text-sm text-muted-foreground">{t('받을 값이 없는 워크플로예요. 바로 실행할 수 있어요.')}</p>}
      <Button className="w-full" disabled={busy || !ready} onClick={onRun}><Play /> {t('처음부터 실행')}</Button>
      <InputsHint ready={ready} />
      <p className="text-xs text-muted-foreground">{t('게시하지 않고 지금 초안으로 돌려 봐요. 저장 안 한 변경은 먼저 저장해요.')}</p>
    </div>
  )
}

// 나머지 단계의 '결과' 탭: 이 단계만 돌려 보고, 받은 값과 낸 값을 그 자리에서 본다
export function StepTest({ node, graph, fields, labels, view, values, onValues, busy, onRun, onRunAll }: {
  node: FlowNode; graph: WorkflowGraph; fields: FieldDef[]
  labels: { path: string; label: string }[] // 앞 단계 값의 화면 이름
  view: RunView | null // 결과를 보일 실행
  values: Record<string, string>; onValues: Dispatch<SetStateAction<Record<string, string>>>
  busy: boolean; onRun?: () => void; onRunAll: () => void // onRun 이 없으면 결과만 본다
}) {
  const t = useT()
  const results = resultsOf(view)
  const needs = stepNeeds(node, fields, results)
  const step = results.get(node.id)
  const active = !!view && isActive(view.status)
  return (
    <>
      {onRun && (
        <div className="space-y-2 px-4 py-4">
          <Button className="w-full" disabled={busy || needs.missing || !inputsReady(needs.fields, values)} onClick={onRun}><Play /> {t('이 단계만 실행')}</Button>
          {needs.missing ? (
            <p className="text-xs text-muted-foreground">
              {t('앞 단계의 결과가 아직 없어요. 처음부터 한 번 실행하면 채워져요.')}{' '}
              <button type="button" className="text-primary hover:underline disabled:opacity-50" disabled={busy} onClick={onRunAll}>{t('처음부터 실행')}</button>
            </p>
          ) : <InputsHint ready={inputsReady(needs.fields, values)} />}
        </div>
      )}
      {(needs.fields.length > 0 || needs.values.length > 0) && (
        <Block title={t('받은 값')}>
          {onRun && <RunInputFields fields={needs.fields} values={values} onChange={onValues} />}
          <dl className="space-y-2.5 text-[13px]">
            {needs.values.map((v) => (
              <Row key={v.path} name={labels.find((l) => l.path === v.path)?.label ?? v.path} side={v.value !== undefined && ranAt(v.from)}>
                {v.failed !== undefined ? <span className="text-destructive">{t('앞 단계 실패: {reason}', { reason: v.failed })}</span>
                  : v.value === undefined ? <span className="text-muted-foreground">{t('(아직 없음)')}</span>
                  : <OutputValue value={v.value} depth={0} rich={byAgent(graph, graph.nodes.find((n) => n.id === v.head), v.key)} />}
              </Row>
            ))}
          </dl>
        </Block>
      )}
      <Block title={t('넘긴 값')} side={step && (
        <span className="flex items-baseline gap-2 text-xs text-muted-foreground">{step.status !== 'running' && ranAt(step)}<StepState step={step} active={active} node={graph.nodes.find((n) => n.id === node.id)} /></span>
      )}>
        {step ? <StepBody step={step} active={active} node={graph.nodes.find((n) => n.id === node.id)} graph={graph} inputs={view!.inputs} />
          : <p className="text-xs text-muted-foreground">{active ? t('앞 단계가 도는 중이에요.') : t('아직 돌려 보지 않았어요.')}</p>}
      </Block>
    </>
  )
}

// 돌기 시작한 뒤 흐른 시간. 오래 걸려도 멈춘 것이 아님을 보인다
function Elapsed({ since }: { since: number }) {
  const t = useT()
  return <span className="tabular-nums"> · {formatSeconds(useElapsed(since), t)}</span>
}

// 값 모양대로 보인다: 글은 줄바꿈 그대로(길면 접기), 목록은 줄마다, 묶음은 이름: 값, 너무 깊으면 JSON. rich: 굵게·목록·표 모양을 살릴 글, full: 길어도 접지 않는다
function OutputValue({ value, depth, rich, full }: { value: unknown; depth: number; rich?: boolean; full?: boolean }) {
  const t = useT()
  const [more, setMore] = useState(false)
  if (value === null || value === undefined || value === '') return <span className="text-muted-foreground">{t('(비어 있음)')}</span>
  if (typeof value === 'string') {
    const long = !full && value.length > LONG_TEXT
    const toggle = long && <button type="button" className="text-xs text-primary hover:underline" onClick={() => setMore(!more)}>{more ? t('접기') : t('더 보기')}</button>
    if (rich) return (
      <div className="[&_p]:whitespace-pre-line">
        <div className={cn(long && !more && 'max-h-40 overflow-hidden mask-b-from-70%')}><Markdown text={value} /></div>
        {toggle}
      </div>
    )
    return (
      <span className="whitespace-pre-wrap break-words">
        {long && !more ? `${value.slice(0, LONG_TEXT)}…` : value}
        {toggle && <> {toggle}</>}
      </span>
    )
  }
  if (typeof value !== 'object') return <span className="tabular-nums">{String(value)}</span>
  if (depth >= MAX_DEPTH) return <pre className="overflow-x-auto rounded-md bg-muted px-2 py-1.5 text-xs">{JSON.stringify(value, null, 2)}</pre>
  if (Array.isArray(value)) {
    if (!value.length) return <span className="text-muted-foreground">{t('(빈 목록)')}</span>
    return (
      <ol className="list-decimal space-y-1 pl-5">
        {value.map((v, i) => <li key={i}><OutputValue value={v} depth={depth + 1} rich={rich} full={full} /></li>)}
      </ol>
    )
  }
  return (
    <dl className="space-y-1 border-l-2 pl-2.5">
      {Object.entries(value).map(([k, v]) => (
        <div key={k} className="flex gap-1"><dt className="shrink-0 text-xs leading-5 text-muted-foreground">{k}:</dt><dd className="min-w-0 flex-1"><OutputValue value={v} depth={depth + 1} rich={rich} full={full} /></dd></div>
      ))}
    </dl>
  )
}
