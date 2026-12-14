// API 계약: 화면이 기대하는 요청·응답 모양.
// 백엔드 표(backend/src/db/models.py)와 설정(backend/config/*.yaml)에 맞췄다. 필드 이름은 백엔드와 같은 snake_case.
// 엔드포인트 목록은 api/client.ts 의 함수마다 주석으로 적었다.

export type ISODate = string

export interface UserRef {
  id: number
  name: string
  dept_name: string | null
}

// GET /api/me
export interface Me extends UserRef {
  login_id?: string
  job: string | null
  security_grade: number
  roles: string[]
  is_admin: boolean // 관리자 메뉴를 보일지
}

// ── 카탈로그: 빌더에서 고를 수 있는 것 (config/*.yaml 을 서버가 내려준다) ──

export type ToolEffect = 'read' | 'write' | 'send'

export interface ModelOption {
  id: string // models.yaml 의 키
  label: string
  external: boolean // 회사 밖으로 나가는 모델
  max_doc_grade: number | null
  small: boolean
}

export interface ToolOption {
  id: string // tools.yaml 의 키 (AgentSpec.tools 에 저장)
  display_name: string
  effect: ToolEffect
  needs_approval: boolean // effect 가 approval_required_effects 에 들면 true
  category?: string | null // 업무 분류 (예: 사내 문서·메일·여신). 빌더에서 묶어 보이고 검색한다
  description?: string | null // 한 줄 설명. 빌더에서 도구 이름 아래 보인다
}

export interface SubagentOption {
  id: string // subagents.yaml 의 키
  label: string
  description: string
  tools: string[]
}

export interface MiddlewareOption {
  key: string // middleware.yaml selectable 의 키
  label: string
  params: string[] // 사용자가 채울 값 이름
}

// GET /api/catalog
export interface Catalog {
  default_model: string
  models: ModelOption[]
  tools: ToolOption[]
  subagents: SubagentOption[]
  middleware: MiddlewareOption[]
}

// ── 딥에이전트 (agent, agent_version) ──

export interface MiddlewareChoice {
  key: string
  params: Record<string, string | number>
}

// agents/deep/builder.py 의 AgentSpec. agent.draft_spec 과 agent_version.spec 에 이 모양으로 저장한다.
export interface AgentSpec {
  name: string
  system_prompt: string
  model_id: string | null // null 이면 카탈로그 default_model
  tools: string[]
  subagents: string[] // 기본 서브에이전트 id
  middleware: MiddlewareChoice[]
}

export type AgentScope = 'personal' | 'dept' | 'company'

export interface AgentVersionSummary {
  version_no: number
  note: string | null
  published_by: UserRef | null
  published_at: ISODate
}

// GET /api/agents?view=mine|usable
export interface AgentSummary {
  id: number
  name: string
  description: string | null
  owner: UserRef
  scope: AgentScope
  status: 'active' | 'disabled'
  latest_version_no: number | null // 게시한 적 없으면 null
  updated_at: ISODate
}

// GET /api/agents/:id
export interface AgentDetail extends AgentSummary {
  draft_spec: AgentSpec
  versions: AgentVersionSummary[] // 최신이 앞
  has_unpublished_changes: boolean // 초안이 최신 버전과 다른지
  can_edit?: boolean
  can_request_share?: boolean
}

export interface HomeAgent {
  id: number
  name: string
  description: string | null
  scope: AgentScope
  creator_id: number
  creator_name: string
  latest_version_no: number | null
  updated_at: ISODate
}

export type HomeAgents = Record<AgentScope, HomeAgent[]>

// POST /api/agents
// 시작 방법: 빈 에이전트(아무것도 없음) · 말로 설명(draft_spec) · 추천 템플릿(from_template_id) · 다른 에이전트 복사(from_agent_id)
export interface CreateAgentRequest {
  name: string
  description?: string
  draft_spec?: AgentSpec // 말로 설명하기: draft-edit 로 받은 초안을 그대로 저장
  from_template_id?: number // 템플릿 고르기: 관리자 추천 템플릿의 spec 을 복사해 내 개인 초안으로
  from_agent_id?: number // 에이전트 목록의 '내 것으로 복사': 쓸 수 있는 에이전트의 최신 게시 버전 spec 을 복사
}

// ── 추천 템플릿 (관리자가 만든다) ──
// GET /api/templates: 켠 것만 (사용자) / GET /api/admin/templates: 전부 (관리자)
export interface AgentTemplate {
  id: number
  name: string
  description: string | null
  example: string | null // '이렇게 써 보세요' 예시 요청
  spec: AgentSpec
  enabled: boolean // 끄면 사용자 목록에서 빠진다
  ready: boolean // 서버가 계산: spec 의 모델·도구·서브에이전트가 모두 등록돼 있으면 true, 아니면 '준비 중'
  updated_at: ISODate
  updated_by: UserRef | null
}

// POST /api/admin/templates, PUT /api/admin/templates/:id
export interface TemplateSaveRequest {
  name: string
  description: string | null
  example: string | null
  spec: AgentSpec
  enabled: boolean
}

// ── 화면 권한 (보안 등급별 화면·기능) ──
// 키는 '화면' 또는 '화면.기능' (예: chat, chat.send). 서버가 API 마다 다시 확인하고, 화면은 메뉴·버튼을 숨기거나 막기만 한다.
// GET /api/page-permissions: 지금 사용자가 쓸 수 있는지 (키 → true/false)
export type MyPermissions = Record<string, boolean>

// GET /api/admin/page-permissions: 관리 표 (행 = 화면·기능, 열 = 보안 등급)
export interface PagePermissionTable {
  grades: number[] // 열 (users.security_grade 값들)
  items: PagePermissionItem[] // 행 (화면 보기가 먼저, 그 화면의 기능이 뒤에)
}
export interface PagePermissionItem {
  key: string // 'chat' | 'chat.send' ...
  page: string // 묶을 화면 키 ('chat')
  label: string // '작업 채팅 보기', '메시지 보내기'
  grades: number[] // 허용한 등급. 비우면 아무도 못 쓴다
}

// PUT /api/admin/page-permissions/:key
export interface PagePermissionUpdate {
  grades: number[]
}

// PUT /api/agents/:id (초안 저장)
export interface SaveAgentDraftRequest {
  name: string
  description: string | null
  draft_spec: AgentSpec
}

// POST /api/agents/:id/versions (게시: 지금 초안을 새 버전으로 굳힌다)
export interface PublishRequest {
  note?: string
}

// POST /api/agents/draft-edit (자연어로 고치기. 저장은 하지 않고 고친 초안만 돌려준다)
// 말로 설명해 새로 만들 때도 쓴다: 빈 spec + 설명을 보내면 지시문·모델·툴·서브에이전트를 채운 초안이 온다
export interface DraftEditRequest {
  spec: AgentSpec
  instruction: string
}
export interface DraftEditResponse {
  spec: AgentSpec
  summary: string // 무엇을 바꿨는지 한두 문장
}

// POST /api/agents/:id/share-requests
export interface ShareRequestCreate {
  requested_scope: 'dept' | 'company'
  comment?: string
}

// POST /api/agents/:id/test-runs (저장한 초안으로 시험 실행. thread_id 를 넘기면 이어서 대화)
export interface TestRunRequest {
  message: string
  thread_id?: string
}

// 실행을 시작하는 요청의 공통 응답. 진행은 GET /api/threads/:thread_id/events (SSE) 로 받는다.
export interface RunStarted {
  thread_id: string
}

// ── 채팅 (chat_session) ──

export interface ChatSession {
  id: string
  agent_id: number | null
  agent_name: string | null
  agent_version_no: number | null
  title: string | null
  updated_at: ISODate
  agent_removed: boolean
}

// POST /api/chat/sessions
export interface CreateChatSessionRequest {
  agent_id: number // 최신 게시 버전으로 시작한다
}

// 대화 중 진행 상황 한 줄 (툴 호출·서브에이전트·할 일)
export interface RunStep {
  id: string
  kind: 'tool' | 'subagent' | 'todo'
  label: string
  status: 'running' | 'done' | 'failed' | 'waiting'
  detail?: string
}

// GET /api/chat/sessions/:id/messages
export interface ChatMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  steps?: RunStep[]
  approval_ids?: number[] // 이 답 중에 생긴 승인 요청
  created_at: ISODate
}

// POST /api/chat/sessions/:id/messages → RunStarted
export interface SendMessageRequest {
  text: string
}

// ── 승인 대기함 (approval_request) ──

export type ApprovalStatus = 'pending' | 'approved' | 'rejected' | 'timeout'
export type ApprovalOutcome = 'approved' | 'rejected'

export interface Approval {
  id: number
  kind: 'tool' | 'workflow_step'
  thread_id: string
  source: { type: 'chat' | 'test' | 'workflow'; name: string } // 어디서 멈췄는지 (대화 제목·워크플로 이름)
  requester: UserRef
  approver: UserRef | null // null 이면 요청자 본인이 결정
  tool_name: string | null
  title: string
  payload: Record<string, unknown> // interrupt 값 (툴 인자 등)
  reason: string | null // 왜 승인이 필요한지 (정책 규칙의 reason)
  status: ApprovalStatus
  created_at: ISODate
  decided_at: ISODate | null
  decided_by: UserRef | null
}

// GET /api/approvals?box=to_decide|requested&status=pending|done
export type ApprovalBox = 'to_decide' | 'requested'

// POST /api/approvals/:id/decision
export interface ApprovalDecisionRequest {
  outcome: ApprovalOutcome
  comment?: string
}
export interface ApprovalDecisionResponse {
  approval: Approval
  resumed: boolean // 이 결정으로 대기 건이 다 모여 실행을 이어 갔는지
}

// ── 워크플로 (workflow, workflow_release, workflow_run) ──

export type ConditionOp = 'eq' | 'ne' | 'gt' | 'gte' | 'lt' | 'lte' | 'in' | 'not_in' | 'contains' // 정책 규칙과 같은 연산자

// 칸 data 는 React Flow 가 Record<string, unknown> 을 요구해서 interface 대신 type 으로 둔다.
// 칸 사이로 넘기는 값. 짧은 값은 구조화 출력, 긴 산출물은 공유 파일(type: file → 파일 경로)
export interface FieldDef {
  key: string
  type: 'string' | 'number' | 'boolean' | 'file'
  description: string
}

export interface XY {
  x: number
  y: number
}

export type AgentNodeData = {
  label: string
  agent_id: number
  version_no: number // 버전 고정 참조
  task: string // 이 칸에서 할 일. {{input.key}}, {{node_id.key}} 로 앞 값을 넣는다
  outputs: FieldDef[] // 이 칸이 돌려줄 구조화 출력
}

export type ApprovalNodeData = {
  label: string
  approver_user_id: number | null // null 이면 실행한 사람
  message: string // 승인자에게 보일 설명. {{…}} 참조 가능
}

export interface ConditionRule {
  attr: string // "input.key" 또는 "node_id.key"
  op: ConditionOp
  value: string | number | boolean
}

export type ConditionNodeData = {
  label: string
  match: 'all' | 'any'
  rules: ConditionRule[]
}

export type WorkflowNode =
  | { id: string; type: 'agent'; position: XY; data: AgentNodeData }
  | { id: string; type: 'approval'; position: XY; data: ApprovalNodeData }
  | { id: string; type: 'condition'; position: XY; data: ConditionNodeData }

export interface WorkflowEdge {
  id: string
  source: string
  target: string
  branch?: 'true' | 'false' // 조건 칸에서 나가는 선만
}

// workflow.draft_graph, workflow_release.graph 에 이 모양으로 저장한다
export interface WorkflowGraph {
  inputs: FieldDef[] // 실행할 때 받는 값
  nodes: WorkflowNode[]
  edges: WorkflowEdge[]
}

export interface WorkflowReleaseSummary {
  release_no: number
  note: string | null
  published_by: UserRef | null
  published_at: ISODate
}

// GET /api/workflows
export interface WorkflowSummary {
  id: string
  name: string
  latest_release_no: number | null
  updated_at: ISODate
}

// GET /api/workflows/:id
export interface WorkflowDetail extends WorkflowSummary {
  draft_graph: WorkflowGraph
  releases: WorkflowReleaseSummary[]
}

// PUT /api/workflows/:id
export interface SaveWorkflowDraftRequest {
  name: string
  draft_graph: WorkflowGraph
}

// POST /api/workflows/draft-from-text
export interface WorkflowDraftRequest {
  prompt: string
  model_id?: string // 초안을 짜는 모델 (카탈로그 models 중). 없으면 default_model
}
export interface WorkflowDraftResponse {
  graph: WorkflowGraph
  summary: string
}

// POST /api/workflows/:id/runs → RunStarted (thread_id = workflow_run.id, 최신 게시본으로 돈다)
export interface StartWorkflowRunRequest {
  inputs: Record<string, string | number | boolean>
}

// ── 스트림 이벤트: GET /api/threads/:thread_id/events (SSE, data 에 JSON 한 줄) ──
// 채팅·시험 채팅·워크플로 실행이 같은 이벤트를 쓴다.

export type StreamEvent =
  | { type: 'run_started'; thread_id: string }
  | { type: 'message_delta'; message_id: string; text: string } // AI 답 조각
  | { type: 'step'; message_id: string; step: RunStep } // 진행 상황 (같은 step.id 면 갱신)
  | { type: 'approval_required'; message_id: string | null; approval: Approval }
  | { type: 'node'; node_id: string; status: 'running' | 'done' | 'waiting' | 'failed' | 'skipped'; output?: Record<string, unknown> } // 워크플로 칸
  | { type: 'run_finished'; status: 'completed' | 'waiting' | 'failed' | 'cancelled'; error?: string }

// ── 관리자 ──

// GET/POST /api/admin/policy-rules, PUT/DELETE /api/admin/policy-rules/:policy_rule_id
export interface PolicyCondition {
  attr: string // "principal.…", "args.…", "tool.effect" 같은 경로
  op: ConditionOp
  value?: unknown
  value_from?: string | null
}

export interface PolicyRule {
  policy_rule_id: string
  priority: number // 작은 것부터 보고 처음 맞는 규칙이 이긴다
  tool: string // 툴 id 또는 "*"
  decision: 'allow' | 'deny' | 'ask'
  roles: string[] // 비면 모든 사용자
  conditions: PolicyCondition[] | null
  reason: string | null // allow 가 아니면 필수
  enabled: boolean
}

// GET /api/admin/audit-logs?user_id=&tool_name=&decision=&from=&to=&cursor=&limit=
export interface AuditLog {
  id: number
  event_type: string
  ts: ISODate
  user: UserRef
  agent_id: number | null
  agent_name: string | null
  session_id: string | null
  run_id: string | null
  tool_name: string | null
  arguments: Record<string, unknown> | null
  context: Record<string, unknown> | null
  decision: 'allow' | 'deny' | 'ask' | null
  reason: string | null
  rule_id: string | null
  approval: string | null
  executed: boolean
  tool_ok: boolean | null
}

export interface AuditLogQuery {
  user_id?: number
  tool_name?: string
  decision?: string
  from?: string
  to?: string
  cursor?: string
  limit?: number
}

export interface Page<T> {
  items: T[]
  next_cursor: string | null
}

// GET /api/admin/share-requests?status=pending|done
export interface ShareRequest {
  id: number
  agent: { id: number; name: string; latest_version_no: number | null }
  requester: UserRef
  requested_scope: 'dept' | 'company'
  status: 'pending' | 'approved' | 'rejected'
  comment: string | null
  requested_at: ISODate
  decided_at: ISODate | null
  decided_by: UserRef | null
  decision_comment: string | null
  can_decide?: boolean
  stage?: 'dept_head' | 'admin' | null
}

// POST /api/admin/share-requests/:id/decision
export interface ShareDecisionRequest {
  outcome: 'approved' | 'rejected'
  comment?: string
}

// GET /api/users?q= (승인자 고르기)
export type UserSearchResponse = UserRef[]

export interface ApiError {
  detail: string
}
