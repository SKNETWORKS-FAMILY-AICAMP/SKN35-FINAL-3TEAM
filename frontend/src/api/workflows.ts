// 워크플로 화면이 더 쓰는 서버 API (backend/src/app/routers/workflows.py 기준). 요청 방식은 client.ts 의 http 를 같이 쓴다.
//   GET  /api/workflows                       → 목록 (상태·단계 수·켠 트리거·마지막 실행·소유자 포함)
//   GET  /api/workflows/auto-runs?offset=     → 예약·메일·문서로 저절로 돈 내 실행 (워크플로를 가리지 않고 최신순)
//   GET  /api/workflows/:id/runs?limit=       → 실행 기록 (최근 순)
//   GET  /api/workflows/:id/runs/:runId       → 지난 실행 한 건 (그때 그래프·칸별 상태와 값·승인 결정·만든 문서)
//   GET  /api/workflows/shared                → 다른 직원이 나에게 공유한 워크플로 (승인된 버전을 내 권한으로 실행)
//   POST /api/workflows/:id/copy              → 내 새 초안으로 복제
//   GET  /api/workflows/:id/releases/:no      → 지난 버전의 그래프
//   GET  /api/workflows/:id/share             → 공유 상태와 쓰는 에이전트. POST …/share-requests 요청, DELETE …/share 그만하기
//   POST /api/workflows/:id/test-runs         → 저장한 초안으로 시험 실행 (node_id 를 주면 그 칸 하나만, 앞 칸의 값은 from_run_id 실행에서). 202 { thread_id }
//   GET  /api/workflows/:id/triggers          → 트리거 (kind 순)
//   PUT  /api/workflows/:id/triggers/:kind    → 트리거 켜기·끄기·설정 (kind: schedule | mail | document)
import { http } from '@/api/client'
import type {
  ApprovalStatus, FieldDef, ISODate, MadeDocument, RunStarted, UserRef, WorkflowDetail, WorkflowGraph, WorkflowShareState, WorkflowSummary, WorkflowUsedAgent,
} from '@/api/types'
import { translate, type T } from '@/lib/i18n'

export type TriggerKind = 'schedule' | 'mail' | 'document'
export type RunTrigger = 'manual' | 'chat' | 'schedule' | 'mail' | 'document' | 'test'
export type WorkflowRunStatus = 'queued' | 'running' | 'waiting' | 'completed' | 'failed' | 'cancelled' | 'rejected' // rejected: 승인 단계에서 반려된 실행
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
  stopped_at?: string | null // 실패·중단한 단계 이름
}

// workflow_run(): 지난 실행 한 건. steps 가 없는 예전 실행은 outputs 만 있다
export interface WorkflowRunDetail extends WorkflowRunRow {
  workflow_name: string
  inputs: Record<string, Scalar>
  graph: WorkflowGraph
  steps: Record<string, { status: 'running' | 'done' | 'waiting' | 'failed' | 'skipped'; started_at: ISODate; finished_at?: ISODate }>
  outputs: Record<string, Record<string, unknown>>
  result: Record<string, unknown>
  reply: string // 에이전트 단계의 마지막 답
  documents?: MadeDocument[] // 도는 동안 도구가 문서함에 저장한 문서 (지운 문서는 빠진다)
  approvals: Record<string, { id: number; status: ApprovalStatus; decided_by: string | null; decided_at: ISODate | null }>
}

// list_workflows() 한 줄
export interface WorkflowListItem extends WorkflowSummary {
  owner_name: string
  status: 'draft' | 'published'
  node_count: number
  triggers: TriggerKind[] // 켠 트리거만. 비면 수동 실행
  inputs: FieldDef[] // 최신 게시 버전이 실행할 때 물을 값
  share: WorkflowShareState
  last_run: WorkflowRunRow | null // 내가 돌린 마지막 실행
}

// list_shared_workflows() 한 줄. latest_release_no 는 승인된 버전
export interface SharedWorkflow extends WorkflowSummary {
  latest_release_no: number
  inputs: FieldDef[]
  node_count: number
  scope: 'dept' | 'company'
  owner: UserRef
  last_run: WorkflowRunRow | null
}

// share_check()
export interface WorkflowShareCheck extends WorkflowShareState {
  release_no: number | null
  agents: WorkflowUsedAgent[]
}

// auto_runs()
export interface AutoRun extends WorkflowRunRow {
  workflow_id: string
  workflow_name: string
  alert_id: string | null // 아직 안 본 결과의 알림. 열면(api.inbox.open) 본 것이 된다
}
export interface AutoRuns {
  items: AutoRun[]
  total: number
  unread: number
  next_offset: number | null
  enabled: boolean // 켜 둔 자동 실행이 있는지
  next: { workflow_id: string; workflow_name: string; at: ISODate } | null // 가장 가까운 예약
}

// TriggerIn (enabled 빼고 configuration 에 그대로 저장된다)
export interface TriggerConfig {
  inputs: Record<string, Scalar>
  time: string | null // 'HH:MM' (예약일 때 필수)
  weekdays: number[] // 0=월 … 6=일. 비면 매일
  last_day_of_month: boolean // 요일과 같이 못 고른다
  sender: string // 메일: 보낸 사람 주소에 들어갈 말 (제목과 둘 중 하나는 필수)
  subject: string // 메일: 제목에 들어갈 말
  file_name: string // 문서: 파일 이름에 들어갈 말. 비면 모두
  event_inputs: Record<string, EventValue> // 실행 입력 key → 받은 메일·문서에서 넣을 값
}
// 메일: 보낸 사람·제목·본문, 문서: 파일·파일 이름 (서버 EVENT_VALUES)
export type EventValue = 'sender' | 'subject' | 'body' | 'file' | 'title'

// WorkflowTrigger 표 한 줄
export interface WorkflowTriggerRow {
  workflow_id: string
  kind: TriggerKind
  enabled: boolean
  // since·checked_at·notice 는 서버가 적는다: 이때부터 들어온 것만 본다 · 메일함을 마지막으로 확인한 때 · 확인하지 못한 이유
  configuration: Partial<TriggerConfig> & { since?: ISODate; checked_at?: ISODate; notice?: string | null }
  next_run_at: ISODate | null
}

export type TriggerSave = Partial<TriggerConfig> & { enabled: boolean }

const base = (id: string) => `/workflows/${id}`

export const workflowApi = {
  list: () => http.get<WorkflowListItem[]>('/workflows'),
  autoRuns: (offset: number) => http.get<AutoRuns>(`/workflows/auto-runs${http.qs({ offset })}`),
  runs: (id: string, limit = 20) => http.get<WorkflowRunRow[]>(`${base(id)}/runs${http.qs({ limit })}`),
  run: (id: string, runId: string) => http.get<WorkflowRunDetail>(`${base(id)}/runs/${runId}`),
  shared: () => http.get<SharedWorkflow[]>('/workflows/shared'),
  copy: (id: string) => http.post<WorkflowDetail>(`${base(id)}/copy`),
  release: (id: string, no: number) => http.get<{ release_no: number; graph: WorkflowGraph }>(`${base(id)}/releases/${no}`),
  share: (id: string) => http.get<WorkflowShareCheck>(`${base(id)}/share`),
  requestShare: (id: string, b: { scope: 'dept' | 'company'; comment?: string }) => http.post<{ id: string }>(`${base(id)}/share-requests`, b),
  stopShare: (id: string) => http.del(`${base(id)}/share`),
  testRun: (id: string, b: { inputs: Record<string, Scalar>; node_id?: string; from_run_id?: string }) => http.post<RunStarted>(`${base(id)}/test-runs`, b),
  triggers: (id: string) => http.get<WorkflowTriggerRow[]>(`${base(id)}/triggers`),
  saveTrigger: (id: string, kind: TriggerKind, b: TriggerSave) => http.put<WorkflowTriggerRow>(`${base(id)}/triggers/${kind}`, b),
}

export const TRIGGER_LABEL: Record<RunTrigger, string> = { manual: '수동', chat: '채팅', schedule: '예약', mail: '메일', document: '문서', test: '시험' }
export const RUN_STATUS_LABEL: Record<WorkflowRunStatus, string> = {
  queued: '대기열', running: '실행 중', waiting: '승인 대기', completed: '완료', failed: '실패', cancelled: '중단', rejected: '반려됨',
}
export const isActive = (status: string) => ['queued', 'running', 'waiting'].includes(status)
export const RUN_STATUS_DOT: Record<WorkflowRunStatus, string> = {
  queued: 'bg-muted-foreground', running: 'bg-primary', waiting: 'bg-warning', completed: 'bg-success', failed: 'bg-destructive', cancelled: 'bg-muted-foreground', rejected: 'bg-warning',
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
