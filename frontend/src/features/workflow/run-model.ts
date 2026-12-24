// 실행 한 건을 화면에 보일 모양(RunView)으로 모은다. 지금 도는 실행은 이벤트(SSE)로, 지난 실행은 저장된 기록(GET …/runs/:id)으로 만든다.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api } from '@/api/client'
import type { Approval, StreamEvent } from '@/api/types'
import { isActive, workflowApi, type WorkflowRunDetail } from '@/api/workflows'
import { useThreadEvents } from '@/providers/stream'
import type { RunStatus } from './nodes'
import { orderSteps } from './step-list'

export type RunStep = {
  id: string; status: RunStatus; output?: Record<string, unknown>
  activity?: string // 에이전트가 지금 쓰는 도구
  startedAt?: number; seconds?: number // 끝난 단계는 걸린 시간
  decidedBy?: string | null // 승인 단계를 결정한 사람
}
export type RunView = { threadId: string; test: boolean; status: string; error?: string; steps: RunStep[]; approvals: Approval[] }

export const newRun = (threadId: string, test: boolean): RunView => ({ threadId, test, status: 'running', steps: [], approvals: [] })

const rejectedIn = (steps: RunStep[]) => steps.some((s) => s.output && 'outcome' in s.output && s.output.branch === 'rejected')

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
        startedAt: running && old?.status === 'running' ? old.startedAt : Date.now() } // 다시 도는 칸은 시간을 새로 잰다
      return { ...r, steps: old ? r.steps.map((x) => (x === old ? step : x)) : [...r.steps, step] }
    }
    case 'approval_required': return { ...r, approvals: [e.approval, ...r.approvals.filter((a) => a.id !== e.approval.id)] }
    default: return r
  }
}

function fromDetail(d: WorkflowRunDetail): RunView {
  const steps = orderSteps(d.graph).filter((n) => d.steps[n.id] || d.outputs[n.id]).map((n): RunStep => {
    const s = d.steps[n.id]
    return {
      id: n.id, status: s?.status ?? 'done', output: d.outputs[n.id], decidedBy: d.approvals[n.id]?.decided_by,
      startedAt: s && Date.parse(s.started_at),
      seconds: s?.finished_at && s.status !== 'waiting' ? (Date.parse(s.finished_at) - Date.parse(s.started_at)) / 1000 : undefined,
    }
  })
  return { threadId: d.id, test: d.trigger === 'test', status: d.status, error: d.error ?? undefined, steps, approvals: [] }
}

// 화면을 새로 열었을 때 아직 돌고 있던 실행: 지금까지의 단계와 기다리는 승인을 기록에서 채운다 (승인을 기다리는 실행은 지난 이벤트를 다시 받지 않는다)
export async function resumeRun(workflowId: string, runId: string): Promise<RunView> {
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
