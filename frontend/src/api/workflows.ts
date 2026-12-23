// 워크플로 화면이 더 쓰는 서버 API (backend/src/app/routers/workflows.py 기준). 요청 방식은 client.ts 의 http 를 같이 쓴다.
//   GET  /api/workflows                       → 목록 (상태·단계 수·켠 트리거·마지막 실행·소유자 포함)
//   GET  /api/workflows/stats                 → 내 실행 통계 (설정 stats_days 기간, 시험 실행 제외)
//   GET  /api/workflows/:id/runs?limit=       → 실행 기록 (최근 순)
//   POST /api/workflows/:id/test-runs         → 저장한 초안으로 시험 실행 (node_id 를 주면 시작 칸 → 그 칸 하나만). 202 { thread_id }
//   GET  /api/workflows/:id/triggers          → 트리거 (kind 순)
//   PUT  /api/workflows/:id/triggers/:kind    → 트리거 켜기·끄기·설정 (kind: schedule | mail | document)
import { http } from '@/api/client'
import type { ISODate, RunStarted, WorkflowSummary } from '@/api/types'
import { translate, type T } from '@/lib/i18n'

export type TriggerKind = 'schedule' | 'mail' | 'document'
export type RunTrigger = 'manual' | 'chat' | 'schedule' | 'mail' | 'document' | 'test'
export type WorkflowRunStatus = 'queued' | 'running' | 'waiting' | 'completed' | 'failed' | 'cancelled'
type Scalar = string | number | boolean

// run_out()
export interface WorkflowRunRow {
  id: string // = thread_id
  release_no: number
  trigger: RunTrigger
  status: WorkflowRunStatus
  started_at: ISODate
  finished_at: ISODate | null
  error?: string | null // 실패·중단한 이유
}

// list_workflows() 한 줄
export interface WorkflowListItem extends WorkflowSummary {
  owner_name: string
  status: 'draft' | 'published'
  node_count: number
  triggers: TriggerKind[] // 켠 트리거만. 비면 수동 실행
  last_run: WorkflowRunRow | null
}

// workflow_stats()
export interface WorkflowStats {
  since: ISODate
  total: number
  by_status: Partial<Record<WorkflowRunStatus, number>>
  previous_total: number
  pending_approvals: number
  oldest_approval_at: ISODate | null
  success_rate: number | null
  average_seconds: number | null
  maximum_seconds: number | null
}

// TriggerIn (enabled 빼고 configuration 에 그대로 저장된다)
export interface TriggerConfig {
  inputs: Record<string, Scalar>
  time: string | null // 'HH:MM' (예약일 때 필수)
  weekdays: number[] // 0=월 … 6=일. 비면 매일
  last_day_of_month: boolean // 요일과 같이 못 고른다
  source: string | null // 메일·문서 이벤트 출처 (메일·문서일 때 필수)
}

// WorkflowTrigger 표 한 줄
export interface WorkflowTriggerRow {
  workflow_id: string
  kind: TriggerKind
  enabled: boolean
  configuration: Partial<TriggerConfig>
  next_run_at: ISODate | null
}

export type TriggerSave = Partial<TriggerConfig> & { enabled: boolean }

const base = (id: string) => `/workflows/${id}`

export const workflowApi = {
  list: () => http.get<WorkflowListItem[]>('/workflows'),
  stats: () => http.get<WorkflowStats>('/workflows/stats'),
  runs: (id: string, limit = 20) => http.get<WorkflowRunRow[]>(`${base(id)}/runs${http.qs({ limit })}`),
  testRun: (id: string, b: { inputs: Record<string, Scalar>; node_id?: string }) => http.post<RunStarted>(`${base(id)}/test-runs`, b),
  triggers: (id: string) => http.get<WorkflowTriggerRow[]>(`${base(id)}/triggers`),
  saveTrigger: (id: string, kind: TriggerKind, b: TriggerSave) => http.put<WorkflowTriggerRow>(`${base(id)}/triggers/${kind}`, b),
}

export const TRIGGER_LABEL: Record<RunTrigger, string> = { manual: '수동', chat: '채팅', schedule: '예약', mail: '메일', document: '문서', test: '시험' }
export const RUN_STATUS_LABEL: Record<WorkflowRunStatus, string> = {
  queued: '대기열', running: '실행 중', waiting: '승인 대기', completed: '완료', failed: '실패', cancelled: '중단',
}
export const RUN_STATUS_DOT: Record<WorkflowRunStatus, string> = {
  queued: 'bg-muted-foreground', running: 'bg-primary', waiting: 'bg-warning', completed: 'bg-success', failed: 'bg-destructive', cancelled: 'bg-muted-foreground',
}

export function formatSeconds(s: number | null | undefined, t: T = (ko, vars) => translate('ko', ko, vars)) {
  if (s === null || s === undefined) return '-'
  if (s < 60) return t('{n}초', { n: Math.round(s) })
  const m = Math.floor(s / 60)
  return m < 60 ? t('{m}분 {s}초', { m, s: Math.round(s % 60) }) : t('{h}시간 {m}분', { h: Math.floor(m / 60), m: m % 60 })
}

export function runSeconds(r: Pick<WorkflowRunRow, 'started_at' | 'finished_at'>) {
  return r.finished_at ? (new Date(r.finished_at).getTime() - new Date(r.started_at).getTime()) / 1000 : null
}
