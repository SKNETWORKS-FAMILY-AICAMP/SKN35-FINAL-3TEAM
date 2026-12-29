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
  security_grade: number
  roles: string[]
  is_admin: boolean // 관리자 메뉴를 보일지
  screen_permissions?: ScreenPermissions // 역할별 화면 권한을 합친 것 (가장 좁은 것). 없는 화면은 제한 없음
}

// ── 카탈로그: 빌더에서 고를 수 있는 것 (config/*.yaml 을 서버가 내려준다) ──

export type ToolEffect = 'read' | 'write' | 'send'

export interface ModelOption {
  id: string // models.yaml 의 키
  label: string
  external: boolean // 회사 밖으로 나가는 모델
  max_doc_grade: number | null
  small: boolean
  available?: boolean // false 면 서버에 이 모델 설정(이름·키)이 없어 지금 쓸 수 없다
  params?: ModelParamOptions // 빌더에서 조정할 수 있는 파라미터와 범위. 없으면 조정 칸을 숨긴다
}

// 모델마다 조정할 수 있는 파라미터 (models.yaml 에서 내려 준다). 범위·기본값은 서버가 정한다
export interface ModelParamOptions {
  temperature?: NumberRange
  max_tokens?: NumberRange
  reasoning_effort?: { choices: string[]; default: string } // 추론 모델만
}
export interface NumberRange {
  min: number
  max: number
  step: number
  default: number
}

// AgentSpec.model_params: 사용자가 바꾼 값만 담는다 (없으면 모델 기본값)
export interface ModelParams {
  temperature?: number
  max_tokens?: number
  reasoning_effort?: string
}

// 도구가 받는 인자 한 칸 (도구의 입력 스키마 그대로). 워크플로 도구 노드가 이름이 채워진 인자 칸을 만든다
export interface ToolParam {
  name: string
  type: string // string | number | integer | boolean | array | object
  description: string | null
  required: boolean
  enum: (string | number)[] | null
}

export interface ToolOption {
  id: string // tools.yaml 의 키 (AgentSpec.tools 에 저장)
  display_name: string
  effect: ToolEffect
  needs_approval: boolean // 발송 도구와, 스스로 승인을 요구하는 도구면 true. 실제 승인 여부는 정책 규칙이 정한다
  category?: string | null // 업무 분류 (예: 사내 문서·메일·여신). 빌더에서 묶어 보이고 검색한다
  description?: string | null // 한 줄 설명. 빌더에서 도구 이름 아래 보인다
  mcp_server?: string | null // 이 도구를 주는 MCP 서버 id. 사내 내장 도구면 null
  mcp_extra?: boolean // 관리자가 등록한 외부 MCP 도구. 워크플로 도구 칸에서는 고를 수 없고 에이전트에 넣어 쓴다
  uses_knowledge?: boolean // 지식(고정 문서) 안에서 찾는 문서 검색 도구
  params?: ToolParam[]
}

// 빌더에서 보는 MCP 서버 (관리자가 등록·켠 것). 주소·토큰은 내려 주지 않는다
export interface McpServerOption {
  id: string
  label: string
  status: McpStatus
  tool_count: number
}
export type McpStatus = 'connected' | 'unreachable' | 'unconfigured' | 'disabled' | 'error'

export interface SubagentOption {
  id: string // subagents.yaml 의 키
  label: string
  icon?: string | null // 카드 아이콘 키 (template_icons.yaml 의 icons). 없으면 도구 분류로 고른다
  description: string
  tools: string[]
}

export interface MiddlewareOption {
  key: string // middleware.yaml selectable 의 키
  label: string
  description?: string | null // 무엇을 하는지 한 줄
  params: string[] // 사용자가 채울 값 이름
}

// 서브에이전트로 쓸 수 있는 게시 에이전트 (내가 볼 수 있는 것)
export interface PublishedAgentOption {
  id: number
  name: string
  description: string | null
  scope: AgentScope
  creator_name: string
  mine: boolean
  latest_version_no: number
  subagent_ok: boolean // 다른 게시 에이전트를 쓰고 있으면 false (한 단계만 쓸 수 있다)
  tools: string[]
}

// GET /api/catalog
export interface Catalog {
  default_model: string
  models: ModelOption[]
  tools: ToolOption[]
  subagents: SubagentOption[]
  middleware: MiddlewareOption[]
  mcp_servers: McpServerOption[]
  published_agents: PublishedAgentOption[]
}

// ── 딥에이전트 (agent, agent_version) ──

export interface MiddlewareChoice {
  key: string
  params: Record<string, string | number>
}

// 서브에이전트로 쓰는 게시 에이전트. 고른 버전으로 고정한다
export interface AgentRef {
  agent_id: number
  version_no: number
  name?: string // 메인이 부를 이름 (진행 표시에도 보인다)
  description?: string // 메인이 언제 맡길지 정하는 설명. 비우면 그 에이전트의 설명
}

// agents/deep/builder.py 의 AgentSpec. agent.draft_spec 과 agent_version.spec 에 이 모양으로 저장한다.
export interface AgentSpec {
  name: string
  system_prompt: string
  model_id: string | null // null 이면 카탈로그 default_model
  tools: string[]
  subagents: (string | AgentRef)[] // 기본 서브에이전트 id 또는 게시 에이전트
  middleware: MiddlewareChoice[]
  model_params?: ModelParams // temperature·최대 출력 토큰·추론 강도
  knowledge?: number[] // 지식(RAG): 고정한 doc.id. 문서 검색 도구가 이 안에서만 찾는다 (agent_knowledge). 비면 권한 안의 전체 문서
  icon?: string // 템플릿 spec 에만: 저장할 때 모델이 고른 카드 아이콘 키 (config/template_icons.yaml)
}

export type AgentScope = 'personal' | 'dept' | 'company'

export interface AgentVersionSummary {
  version_no: number
  note: string | null
  published_by: UserRef | null
  published_at: ISODate
}

// GET /api/agents/:id/versions/:no → 그 버전이 무슨 일을 하는지 (워크플로 칸 설정의 미리보기)
export interface AgentVersionPreview {
  agent_id: number
  version_no: number
  description: string | null
  can_edit: boolean
  system_prompt: string
  tools: string[]
  subagents: number
  knowledge: number
}

// GET /api/agents/default → 홈 입력칸·새 대화 맨 위의 기본 에이전트 (없으면 null)
export interface DefaultAgent {
  id: number
  name: string
  description: string | null
  version_no: number
}

// GET /api/agents?view=mine|usable
export interface AgentSummary {
  id: number
  name: string
  description: string | null
  owner: UserRef
  scope: AgentScope
  status: 'active' | 'disabled'
  latest_version_no: number | null // 배포한 적 없으면 null
  updated_at: ISODate
}

// GET /api/agents/:id
export interface AgentDetail extends AgentSummary {
  draft_spec: AgentSpec
  versions: AgentVersionSummary[] // 최신이 앞
  has_unpublished_changes: boolean // 초안이 최신 버전과 다른지
  can_edit?: boolean
  can_manage?: boolean
  edit_block_reason?: string | null
  share_pending?: boolean // 공유 승인을 기다리는 중 (can_request_share 가 거짓인 것과 다르다. 전사 에이전트는 더 요청할 것이 없다)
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
  draft_spec?: AgentSpec // AI로 생성: draft-edit 로 받은 초안을 그대로 저장
  from_template_id?: number // 템플릿 고르기: 관리자 추천 템플릿의 spec 을 복사해 내 개인 초안으로
  from_agent_id?: number // 에이전트 목록의 '내 것으로 복사': 쓸 수 있는 에이전트의 최신 배포 버전 spec 을 복사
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
  ready_reasons?: string[]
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

// ── 화면 권한 (역할별) ──
// 화면마다 read(보기만)·write(보기·쓰기)·none(못 봄). 사람이 가진 역할의 권한 중 가장 좁은 것이 적용된다.
// 서버가 API 마다 다시 확인하고(쓰기 요청은 write 필요), 화면은 메뉴·버튼을 숨기거나 막기만 한다.
export type Screen = 'chat' | 'agents' | 'workflows' | 'templates' | 'documents' | 'inbox' | 'approvals' | 'sharing' | 'dashboard'
  | 'admin_templates' | 'admin_knowledge' | 'mcp' | 'policy' | 'audit'

export interface InboxItem {
  alert_id: string
  kind: string
  title: string
  created_at: string
  read_at: string | null
  counts?: Record<string, number>
}

export interface InboxDetail extends InboxItem {
  summary: string
  summary_dropped: boolean
  // 알림 종류에 따라 대화·승인·공유 요청으로 이동한다. workflow_* 는 저절로 돈 워크플로가 끝난 알림 (trigger: 어떤 자동 실행인지)
  payload?: { thread_id?: string; approval_id?: number; share_request_id?: ShareRequest['id']; workflow_id?: string; workflow_run_id?: string; workflow_run_status?: string; trigger?: string }
}
export type ScreenAccess = 'read' | 'write' | 'none'
export type ScreenPermissions = Partial<Record<Screen, ScreenAccess>>

// GET /api/admin/screen-roles: 역할마다 화면 권한 (기본 역할 admin·member·dept_head 는 비어 있어도 나온다)
export interface ScreenRole {
  name: string
  permissions: ScreenPermissions
}

// PUT /api/agents/:id (저장)
export interface SaveAgentDraftRequest {
  name: string
  description: string | null
  draft_spec: AgentSpec
}

// POST /api/agents/:id/versions (배포: 지금 초안을 새 버전으로 굳힌다)
export interface PublishRequest {
  note?: string
}

// POST /api/agents/draft-edit (자연어로 고치기. 저장은 하지 않고 고친 초안만 돌려준다)
// 말로 설명해 새로 만들 때도 쓴다: 빈 spec + 설명을 보내면 시스템 프롬프트·모델·도구·서브에이전트를 채운 초안이 온다
export interface DraftEditRequest {
  spec: AgentSpec
  instruction: string
  model_id?: string // 초안을 짜는 모델 (카탈로그 models 중 available). 없으면 서버 설정·기본 모델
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

// POST /api/agents/:id/test-runs (저장한 초안으로 테스트 실행. thread_id 를 넘기면 이어서 대화)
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
  tools: string[] // 고정한 버전의 메인·서브에이전트가 쓰는 도구 id
}

// POST /api/chat/sessions
export interface CreateChatSessionRequest {
  agent_id: number // 최신 배포 버전으로 시작한다
}

export interface DeleteChatSessionsResponse {
  deleted: string[] // 지운 대화 id
  running: string[] // 답을 만드는 중이라 남긴 대화 id
}

// 답이 나오기까지의 흐름 한 칸 (서버 services/run_steps.py). 채팅에 한 줄씩 쌓인다.
export type RunStage = 'plan' | 'search' | 'subagent' | 'tool' | 'approval' | 'answer' | 'done'
export interface RunStep {
  id: string
  kind: 'tool' | 'subagent' | 'todo' | 'model' // model: 모델이 계획을 세우거나 답을 쓰는 단계
  stage?: RunStage
  label: string
  status: 'running' | 'done' | 'failed' | 'waiting'
  detail?: string
  nested?: boolean // 서브에이전트 안에서 부른 도구
}

// GET /api/chat/sessions/:id/messages
export interface ChatMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  steps?: RunStep[]
  approval_ids?: number[] // 이 답 중에 생긴 승인 요청
  memory?: MemoryResult // 이번에 기억해 달라고 한 말을 저장한 결과
  documents?: MadeDocument[] // 이 답 중에 도구가 만들어 내 문서에 저장한 문서 (답 아래 내려받기 카드)
  created_at: ISODate
}

// 도구가 만든 문서: 양식 문서·리포트는 PDF·DOCX 로, 원본 파일(file_name 이 있거나 kind 가 file)은 그대로 받는다 (GET /api/documents/:id/download)
export interface MadeDocument {
  document_id: string
  title: string
  file_name?: string
  kind?: string // 지난 대화·실행을 읽을 때 문서함의 종류를 붙인다 (form · market_report · file)
  fillable_form?: boolean // 대화로 채우는 중인 회사 양식: 질문·확인 단추가 있는 카드로 보인다 (form-fill-card.tsx)
}

// GET·POST /api/documents/:id/form : 대화로 채우는 중인 회사 양식
export interface FormFill {
  document_id: string
  title: string
  file_kind: string // docx · hwpx · xlsx
  filled: number // 값을 적은 칸 수
  checks: { name: string; value: string; note: string }[] // 맞는지 확인받을 값. 확인 전에는 문서에 '확인 필요'로 적힌다
  questions: { cells: string[]; text: string }[]
  more_questions: number // 이번에 보이지 않은 질문 수
  overflow: string[] // 양식에 줄이 모자라 넣지 못한 것
  html: string // 미리보기 (글은 서버가 escape)
}
export interface FormAnswer { cells: string[]; answer: 'right' | 'wrong' | 'blank' | 'unknown' }

// 내 기억: GET /api/me/memories, PUT·DELETE /api/me/memories/common · /api/me/memories/agents/:agent_id
// agent 가 null 이면 모든 에이전트가 읽는 공통 메모. 직원이 대화에서 기억해 달라고 한 말을 서버가 저장한다.
export interface MemoryResult { saved: boolean; reason: string | null } // 저장하지 못했으면 reason 에 이유
export interface UserMemory {
  id: number
  agent: { id: number; name: string } | null
  content: string
  updated_via: 'agent' | 'user'
  updated_at: ISODate
}

// POST /api/chat/sessions/:id/messages → RunStarted
export interface SendMessageRequest {
  text: string
  attachment_ids?: number[] // 다 읽은(ready) 첨부만, 최대 5개 (routers/chat.py MessageIn)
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
  payload: Record<string, unknown> // interrupt 값 (도구 인자 등)
  reason: string | null // 왜 승인이 필요한지 (정책 규칙의 reason)
  status: ApprovalStatus
  created_at: ISODate
  decided_at: ISODate | null
  decided_by: UserRef | null
  decision_comment: string | null // 결정한 사유 (요청한 사람도 본다)
}

// GET /api/approvals?box=to_decide|requested&status=pending|done
export type ApprovalBox = 'to_decide' | 'requested'

// POST /api/approvals/:id/decision
export interface ApprovalDecisionRequest {
  outcome: ApprovalOutcome
  comment?: string
  edits?: Record<string, string> // 승인하면서 고친 글 인자 (payload.editable 에 있는 것만)
}
export interface ApprovalDecisionResponse {
  approval: Approval
  resumed: boolean // 이 결정으로 대기 건이 다 모여 실행을 이어 갔는지
}

// ── 워크플로 (workflow, workflow_release, workflow_run) ──

export type ConditionOp = 'eq' | 'ne' | 'gt' | 'gte' | 'lt' | 'lte' | 'in' | 'not_in' | 'contains' // 정책 규칙과 같은 연산자

// 노드 data 는 React Flow 가 Record<string, unknown> 을 요구해서 interface 대신 type 으로 둔다.
// 노드 사이로 넘기는 값 (에이전트 답에서 뽑은 구조화 출력). file 은 공유 파일 경로, 실행 입력에서는 올린 파일
export interface FieldDef {
  key: string
  type: 'string' | 'number' | 'boolean' | 'date' | 'list' | 'file' // date: YYYY-MM-DD 글자, list: 반복에 넣을 글 목록 (실행 입력에는 없다)
  description: string
}

export interface XY {
  x: number
  y: number
}

// 실패했을 때: 몇 번 다시 하고(retry), 그래도 안 되면 멈출지(stop) 다음으로 갈지(continue). 실행하는 노드(에이전트·반복·도구·하위 워크플로)에 붙는다
export type RunPolicy = {
  retry?: number
  on_error?: 'stop' | 'continue'
}

// 템플릿 값: {{input.key}}, {{노드id.key}} 를 넣을 수 있는 글
export interface KeyValue {
  key: string
  value: string
}

// ── 시작·끝 ──
export type Trigger = { type: 'manual' } | { type: 'chat' } | { type: 'schedule'; cron: string } // workflow_run.trigger 와 같은 세 가지
export type StartNodeData = { label: string; trigger: Trigger } // 워크플로마다 하나. 입력 변수는 graph.inputs
export type EndNodeData = { label: string; outputs: KeyValue[] } // 워크플로 결과로 내보낼 값. 갈래마다 따로 둘 수 있다

// ── 에이전트·사람 ──
export type AgentNodeData = RunPolicy & {
  label: string
  agent_id: number
  version_no: number // 버전 고정 참조
  task: string // 프롬프트. {{input.key}}, {{node_id.key}} 로 앞 값을 넣는다
  outputs: FieldDef[] // 이 노드가 돌려줄 구조화 출력
}

// 나가는 갈래: approved(승인) / rejected(반려). 반려 갈래를 잇지 않으면 반려 때 실행을 멈춘다
export type ApprovalNodeData = {
  label: string
  approver_user_id: number | null // null 이면 실행한 사람
  message: string // 승인자에게 보일 설명. {{…}} 참조 가능
  timeout_hours?: number | null // 이 시간 안에 결정이 없으면 만료 (반려와 같이 처리)
}

// ── 흐름 제어 (모두 규칙으로만 판단한다. 모델 판단 분기는 없다) ──
export interface ConditionRule {
  attr: string // "input.key" 또는 "node_id.key"
  op: ConditionOp
  value: string | number | boolean
}

// 나가는 갈래: true(IF) / false(ELSE)
export type ConditionNodeData = {
  label: string
  match: 'all' | 'any'
  rules: ConditionRule[]
}

// 분기: 위에서부터 처음 맞는 case 로. 아무것도 안 맞으면 default. 나가는 갈래 = case id 또는 'default'
// case 가 하나면 맞으면/아니면. case 마다 비교할 값(attr)을 따로 정할 수 있고, 비면 노드의 attr
export interface SwitchCase {
  id: string
  attr?: string
  op: ConditionOp
  value: string | number | boolean
}
export type SwitchNodeData = { label: string; attr: string; cases: SwitchCase[] }

// 예전 워크플로에만 있는 칸. 이제 여러 단계로 바로 이으면 동시에 돌고, 선이 모이는 단계가 알아서 기다린다 (N 의 wait)
export type ParallelNodeData = { label: string }
export type MergeNodeData = { label: string }

// 반복: 목록의 항목마다 고른 에이전트를 실행한다. 항목은 {{item}}, 결과 목록은 {{노드id.results}}
export type LoopNodeData = RunPolicy & {
  label: string
  items: string // 목록 값 경로 (예: n1.targets)
  agent_id: number
  version_no: number
  task: string
  concurrency: number // 동시에 몇 개씩
  outputs: FieldDef[] // 항목 하나의 구조화 출력
}

export type WaitNodeData = { label: string; mode: 'duration'; minutes: number } | { label: string; mode: 'until'; until: string } // until: 시각 또는 {{…}}

// ── 도구·데이터 ──
// 도구 하나를 모델 없이 바로 부른다. 권한 검사와 정책 규칙의 승인을 그대로 거친다. 결과는 {{노드id.result}}
export type ToolNodeData = RunPolicy & { label: string; tool_id: string; args: KeyValue[] }
// 변수 설정: 값을 새 이름으로 만들거나 바꾼다. {{노드id.key}}
export type TransformNodeData = { label: string; assignments: (KeyValue & { type: FieldDef['type'] })[] }
// 배포된 다른 워크플로를 버전 고정으로 부른다. 결과는 {{노드id.result}}
export type SubworkflowNodeData = RunPolicy & { label: string; workflow_id: string; release_no: number; inputs: KeyValue[] }
// 알림: 알림함 또는 메일 (메일은 발송이라 정책에 따라 승인)
export type NotifyNodeData = { label: string; channel: 'inbox' | 'mail'; to_user_ids: number[]; title: string; message: string } // to_user_ids 가 비면 실행한 사람

// 메모: 캔버스 설명. 실행하지 않는다
export type NoteNodeData = { label: string; text: string }

// wait: 선이 둘 이상 들어올 때 모두(all, 기본) 또는 먼저 끝난 하나(any) 기다렸다 시작
export type JoinWait = 'all' | 'any'
type N<T extends string, D> = { id: string; type: T; position: XY; data: D & { wait?: JoinWait } }
export type WorkflowNode =
  | N<'start', StartNodeData> | N<'end', EndNodeData>
  | N<'agent', AgentNodeData> | N<'approval', ApprovalNodeData>
  | N<'condition', ConditionNodeData> | N<'switch', SwitchNodeData> | N<'parallel', ParallelNodeData> | N<'merge', MergeNodeData>
  | N<'loop', LoopNodeData> | N<'wait', WaitNodeData>
  | N<'tool', ToolNodeData> | N<'transform', TransformNodeData> | N<'subworkflow', SubworkflowNodeData> | N<'notify', NotifyNodeData>
  | N<'note', NoteNodeData>
export type WorkflowNodeType = WorkflowNode['type']

export interface WorkflowEdge {
  id: string
  source: string
  target: string
  branch?: string // 나가는 갈래 (조건: true/false, 다중 분기: case id·default, 승인: approved/rejected). 하나뿐이면 없음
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
  inputs: FieldDef[] // 이 버전을 실행할 때 물을 값
}

// 공유 상태: approved = 지금 열린 공유, pending = 승인을 기다리는 요청
export interface WorkflowShare { scope: 'dept' | 'company'; release_no: number }
export interface WorkflowShareState { approved?: WorkflowShare; pending?: WorkflowShare }

// 워크플로가 쓰는 에이전트와, 그것을 부서·전사 사람들이 쓸 수 있는지
export interface WorkflowUsedAgent { id: number; name: string | null; scope: AgentScope | null; dept: boolean; company: boolean }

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
  share: WorkflowShareState
}

// PUT /api/workflows/:id
export interface SaveWorkflowDraftRequest {
  name: string
  draft_graph: WorkflowGraph
  base_updated_at?: string // 고치기 시작한 초안의 updated_at. 그 뒤에 다른 창이 저장했으면 409, 비우면 덮어쓴다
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

// POST /api/workflows/:id/runs → RunStarted (thread_id = workflow_run.id, 최신 배포 버전으로 돈다)
export interface StartWorkflowRunRequest {
  inputs: Record<string, string | number | boolean>
}

// ── 스트림 이벤트: GET /api/threads/:thread_id/events (SSE, data 에 JSON 한 줄) ──
// 채팅·테스트 채팅·워크플로 실행이 같은 이벤트를 쓴다.

export type StreamEvent =
  | { type: 'run_started'; thread_id: string }
  // saved_id: 저장된 답의 번호 (대화 내용 API 의 id). 답이 저장된 뒤 끝 신호가 오기 전에 연 대화에서 같은 답인지 가린다
  | { type: 'message_delta'; message_id: string; saved_id: string | null; text: string } // AI 답 조각
  | { type: 'step'; message_id: string; step: RunStep } // 진행 상황 (같은 step.id 면 갱신)
  | { type: 'approval_required'; message_id: string | null; approval: Approval }
  | { type: 'node'; node_id: string; status: 'running' | 'done' | 'waiting' | 'failed' | 'skipped'; output?: Record<string, unknown>; activity?: string } // 워크플로 노드
  | ({ type: 'memory_updated'; message_id: string; saved_id: string | null } & MemoryResult) // 기억해 달라고 한 말을 저장한 결과
  | { type: 'documents'; message_id: string; saved_id: string | null; documents: MadeDocument[] } // 이 답 중에 도구가 만든 문서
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
  tool: string // 도구 id 또는 "*"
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
  event_type?: string
  tool_ok?: boolean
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
  id: number | string // 워크플로 요청은 'w12' 처럼 앞에 w 가 붙는다
  kind: 'agent' | 'workflow'
  name: string
  version_no: number | null
  requester: UserRef
  requested_scope: 'dept' | 'company'
  status: 'pending' | 'approved' | 'rejected' | 'revoked' // revoked: 승인됐다가 끝난 공유 (새 버전 승인·공유 그만하기)
  comment: string | null
  requested_at: ISODate
  decided_at: ISODate | null
  decided_by: UserRef | null
  decision_comment: string | null
  can_decide?: boolean
  stage?: 'dept_head' | 'admin' | null
}
// GET /api/share-requests/:id: 결정하기 전에 보는 제출본. 게시본이라 서브에이전트는 id 또는 풀어 쓴 설정이다
export interface ShareRequestDetail extends ShareRequest {
  submitted_graph?: WorkflowGraph | null // 워크플로 요청일 때
  agents?: WorkflowUsedAgent[]
  description: string | null
  safeguard: { checked: number; unchecked: number; flagged: { name: string; excerpt: string; where?: string }[] } | null // 지시문 판정. 걸린 문장이 없으면 flagged 가 빈 목록. null = 검사하지 않고 게시함, unchecked = 검사하지 못한 조각 수
  submitted_spec: (Partial<Omit<AgentSpec, 'subagents'>> & { subagents?: (string | { name?: string; system_prompt?: string })[] }) | null
  knowledge?: { id: number; title: string; security_grade: number; scope: AgentScope }[]
  missing_knowledge?: number // 제출한 뒤 지워진 문서 수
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

// ── 지식 (RAG 문서) ──
// GET /api/knowledge/documents?q=&category= : 내가 볼 수 있는 사내 문서 + 지식으로 쓸 수 있는 개인 문서 (doc 표). 빌더 '지식' 단계에서 고른다
export interface KnowledgeDoc {
  id: number
  title: string
  category: string // 내규 | 매뉴얼 | 상품 | 법령 | 공문 | 개인 문서
  scope: 'company' | 'dept' | 'personal' // personal = 내가 올린 문서·나에게 공유된 문서 (실행자가 볼 수 있을 때만 검색)
  security_grade: number
  owner_dept: string
  updated_at: ISODate
}

// ── MCP 서버 (관리자) ──
// GET /api/admin/mcp-servers, POST, PUT /:id, DELETE /:id, POST /:id/reconnect (다시 연결해 도구 목록 받기)
// GET /api/admin/mcp-servers/profiles (고를 수 있는 프로필), GET /:id/history (연결 기록)
export interface McpServer {
  id: string // 도구 이름 앞에 붙는다 (서버id__도구)
  label: string
  builtin: boolean // 사내 기본 서버(메일·드라이브·시장). 프로필이 없고, 도구 효과를 못 바꾸고, 지울 수 없다
  profile: string | null // 운영자가 정해 둔 연결 프로필 (주소·토큰은 서버 환경변수에만 있다)
  enabled: boolean
  status: McpStatus
  error: string | null // 연결이 안 될 때 이유
  external: boolean // 회사 밖 서버인지 (반출 검사가 읽는다)
  max_doc_grade: number | null // 외부 서버에 보낼 수 있는 최고 문서 등급. null 이면 문서를 읽은 실행에서는 못 쓴다
  latency_ms: number | null // 마지막 연결 응답 시간
  checked_at: ISODate | null
  tools: McpTool[]
}
export interface McpTool {
  id: string // 카탈로그 도구 id (AgentSpec.tools 에 저장). 추가 서버는 '서버id__도구이름'
  name: string // 서버가 준 이름
  description: string | null
  display_name: string
  summary: string | null // 직원에게 보일 한 줄 설명. 없으면 description
  effect: ToolEffect // 서버가 이름으로 짐작하고 관리자가 고칠 수 있다. 모르면 write
  enabled: boolean // 끄면 빌더에 안 보인다
}
export interface McpServerSaveRequest {
  id: string
  label: string
  profile: string | null // 범용 서버만. 기본 서버는 null
  enabled: boolean
  external: boolean
  max_doc_grade: number | null
  // 도구별 효과·켜기와 직원에게 보일 이름·설명 고치기. 이름·설명은 고친 것만 보내고, 빈 글이면 서버가 준 것으로 돌아간다
  tools?: (Pick<McpTool, 'id' | 'effect' | 'enabled'> & { display_name?: string; summary?: string })[]
}
