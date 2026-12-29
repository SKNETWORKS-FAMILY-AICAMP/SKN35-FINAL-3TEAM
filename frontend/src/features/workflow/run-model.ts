// 실행 한 건을 화면에 보일 모양(RunView)으로 모은다. 지금 도는 실행은 이벤트(SSE)로, 지난 실행은 저장된 기록(GET …/runs/:id)으로 만든다.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api } from '@/api/client'
import type { Approval, FieldDef, StreamEvent } from '@/api/types'
import { isActive, workflowApi, type WorkflowRunDetail } from '@/api/workflows'
import { useThreadEvents } from '@/providers/stream'
import { references } from './checks'
import type { FlowNode, RunStatus } from './nodes'
import type { Scalar } from './run-input-values'
import { orderSteps } from './step-list'

export type RunStep = {
  id: string; status: RunStatus; output?: Record<string, unknown>
  activity?: string // 에이전트가 지금 쓰는 도구
  startedAt?: number; seconds?: number // 끝난 단계는 걸린 시간
  decidedBy?: string | null // 승인 단계를 결정한 사람
}
export type RunView = {
  threadId: string; test: boolean; status: string; inputs: Record<string, Scalar>; error?: string; steps: RunStep[]; approvals: Approval[]
  carried: RunStep[] // 한 단계만 돌린 시험 실행이 지난 실행에서 이어받은 단계 (서버 carry_over)
}

export const newRun = (threadId: string, test: boolean, inputs: RunView['inputs'], carried: RunStep[] = []): RunView =>
  ({ threadId, test, status: 'running', inputs, steps: [], approvals: [], carried })

export type StepResults = Map<string, RunStep>
// 단계마다 가장 최근 결과 (이번에 돈 것이 이어받은 것보다 먼저)
export const resultsOf = (run: RunView | null): StepResults => new Map([...(run?.carried ?? []), ...(run?.steps ?? [])].map((s) => [s.id, s]))

const valueAt = (path: string, results: StepResults) => {
  const [id, ...keys] = path.split('.')
  return keys.reduce<unknown>((v, k) => (v && typeof v === 'object' ? (v as Record<string, unknown>)[k] : undefined), results.get(id)?.output)
}

// '실패해도 계속'으로 넘어간 단계의 없는 값이면 그 단계가 실패한 이유 (서버 failure_behind)
const failureBehind = (path: string, results: StepResults) => {
  const [id, key] = path.split('.')
  const output = results.get(id)?.output
  return output && 'error' in output && !(key in output) ? String(output.error) : undefined
}

// 한 단계만 돌릴 때 받아 쓰는 것: 실행 입력(fields)과 앞 단계 값(values). 반복 항목(item)은 돌면서 생긴다.
// missing: 앞 단계 값이 없어 돌릴 수 없다. 분기는 값이 없으면 '아니면'으로 가므로 괜찮다 (서버 holds)
export function stepNeeds(n: FlowNode, inputs: FieldDef[], results: StepResults) {
  const paths = [...new Set(references(n))].map((path) => ({ path, head: path.split('.')[0], key: path.split('.')[1] }))
  const values = paths.filter((p) => !['input', 'item'].includes(p.head)).map((p) => ({ ...p, from: results.get(p.head), value: valueAt(p.path, results), failed: failureBehind(p.path, results) }))
  return {
    fields: inputs.filter((f) => paths.some((p) => p.head === 'input' && p.key === f.key)),
    values,
    missing: !['condition', 'switch'].includes(n.type) && values.some((v) => v.value === undefined && v.failed === undefined),
  }
}

const rejectedIn = (steps: RunStep[]) => steps.some((s) => s.output && 'outcome' in s.output && s.output.branch === 'rejected')

// 단계의 시작 시각과 걸린 시간. 다시 도는 칸은 새로 재고, 끝난 칸에 또 온 소식(실행이 끝날 때 값을 한 번 더 보낸다)은 그대로 둔다
function stepTime(old: RunStep | undefined, status: RunStatus): Pick<RunStep, 'startedAt' | 'seconds'> {
  if (old?.status === 'running') return { startedAt: old.startedAt, seconds: ['running', 'waiting'].includes(status) || !old.startedAt ? undefined : (Date.now() - old.startedAt) / 1000 }
  return old && status !== 'running' ? { startedAt: old.startedAt, seconds: old.seconds } : { startedAt: Date.now(), seconds: undefined }
}

// 이벤트 하나를 얹는다. 반려로 끝난 실행은 '완료·중단' 대신 '반려됨' (서버 rejected 와 같은 규칙)
export function applyEvent(r: RunView, e: StreamEvent): RunView {
  switch (e.type) {
    case 'run_started': return { ...r, status: 'running' }
    case 'run_finished': return {
      ...r, error: e.error, approvals: e.status === 'cancelled' ? [] : r.approvals,
      status: ['completed', 'cancelled'].includes(e.status) && rejectedIn(r.steps) ? 'rejected' : e.status,
    }
    case 'node': {
      const old = r.steps.find((x) => x.id === e.node_id)
      const running = e.status === 'running'
      const step: RunStep = { ...old, id: e.node_id, status: e.status, output: e.output ?? old?.output, activity: running ? e.activity ?? old?.activity : undefined,
        ...stepTime(old, e.status) }
      return { ...r, steps: old ? r.steps.map((x) => (x === old ? step : x)) : [...r.steps, step] }
    }
    case 'approval_required': return { ...r, approvals: [e.approval, ...r.approvals.filter((a) => a.id !== e.approval.id)] }
    default: return r
  }
}

function fromDetail(d: WorkflowRunDetail): RunView {
  const step = (id: string): RunStep => {
    const s = d.steps[id]
    return {
      id, status: s?.status ?? 'done', output: d.outputs[id], decidedBy: d.approvals[id]?.decided_by,
      startedAt: s && Date.parse(s.started_at),
      seconds: s?.finished_at && s.status !== 'waiting' ? (Date.parse(s.finished_at) - Date.parse(s.started_at)) / 1000 : undefined,
    }
  }
  const ran = orderSteps(d.graph).map((n) => n.id)
  return {
    threadId: d.id, test: d.trigger === 'test', status: d.status, inputs: d.inputs, error: d.error ?? undefined, approvals: [],
    steps: ran.filter((id) => d.steps[id] || d.outputs[id]).map(step),
    carried: Object.keys(d.outputs).filter((id) => !ran.includes(id)).map(step),
  }
}

// 화면을 새로 열었을 때 마지막 실행: 지금까지의 단계와 기다리는 승인을 기록에서 채운다 (승인을 기다리는 실행은 지난 이벤트를 다시 받지 않는다)
export async function loadRun(workflowId: string, runId: string): Promise<RunView> {
  const d = await workflowApi.run(workflowId, runId)
  const waiting = Object.values(d.approvals).filter((a) => a.status === 'pending')
  return { ...fromDetail(d), approvals: await Promise.all(waiting.map((a) => api.approvals.get(a.id))) }
}

// 캔버스에 표시할 단계별 상태. 끝난 실행에는 '실행 중'인 칸을 남기지 않는다
export const stepStatuses = (run: RunView | null | undefined): Record<string, RunStatus> =>
  Object.fromEntries((run?.steps ?? []).filter((x) => x.status !== 'running' || isActive(run!.status)).map((x) => [x.id, x.status]))

// 실행 기록에서 고른 실행. 아직 도는 중이면 이벤트를 이어 받아 같이 보인다
export function useRunRecord(workflowId: string, runId: string | null) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['workflow', workflowId, 'runs', runId], queryFn: () => workflowApi.run(workflowId, runId!), enabled: !!runId })
  const detail = runId ? q.data : undefined
  const [live, setLive] = useState<RunView | null>(null)
  useThreadEvents(detail && isActive(detail.status) ? detail.id : undefined, (e) => {
    setLive((r) => applyEvent(r?.threadId === runId ? r : fromDetail(detail!), e))
    if (e.type === 'run_finished') void qc.invalidateQueries({ queryKey: ['workflow', workflowId, 'runs'] })
  })
  const run = detail && (live?.threadId === detail.id && isActive(detail.status) ? live : fromDetail(detail))
  return { query: q, detail, run }
}
