// 목 데이터. 카탈로그는 backend/config/*.yaml 내용을 옮겨 왔다. 백엔드가 생기면 이 파일은 쓰지 않는다.
import type * as T from '@/api/types'

const ago = (minutes: number) => new Date(Date.now() - minutes * 60_000).toISOString()

export const users: T.UserRef[] = [
  { id: 1, name: '김여신', dept_name: '여신심사부' },
  { id: 2, name: '박준법', dept_name: '준법감시부' },
  { id: 3, name: '이수신', dept_name: '수신영업부' },
  { id: 4, name: '최부장', dept_name: '여신심사부' },
]
const [kim, park, lee, choi] = users

export const me: T.Me = { ...kim, job: '여신', security_grade: 3, roles: ['staff', 'admin'], is_admin: true }

const tool = (id: string, display_name: string, effect: T.ToolEffect, category: string, description: string): T.ToolOption => ({
  id, display_name, effect, needs_approval: effect !== 'read', category, description, mcp_server: null,
})

// 카탈로그의 고정 부분. 도구 목록은 내장 도구 + 켠 MCP 서버의 켠 도구 (handlers 의 catalogNow 가 합친다)
export const catalog: Omit<T.Catalog, 'mcp_servers'> = {
  default_model: 'raon',
  models: [
    { id: 'raon', label: 'Raon-1-mini (사내)', external: false, max_doc_grade: null, small: true,
      params: { temperature: { min: 0, max: 1, step: 0.1, default: 0.2 }, max_tokens: { min: 256, max: 8192, step: 256, default: 2048 } } },
    { id: 'openai', label: 'OpenAI', external: true, max_doc_grade: null, small: false,
      params: { temperature: { min: 0, max: 2, step: 0.1, default: 0.7 }, max_tokens: { min: 256, max: 32768, step: 256, default: 4096 },
        reasoning_effort: { choices: ['low', 'medium', 'high'], default: 'medium' } } },
  ],
  tools: [
    // 사내 문서
    { ...tool('search_doc', '내규·지침 검색', 'read', '사내 문서', '내규·지침에서 관련 조문을 찾는다'), uses_knowledge: true },
    { ...tool('get_doc_chunk', '내규 조문 열람', 'read', '사내 문서', '찾은 조문의 원문을 연다'), uses_knowledge: true },
    tool('parse_doc', '첨부서류 판독', 'read', '사내 문서', '올린 PDF·이미지 서류를 읽어 항목을 뽑는다'),
    tool('fill_document', '업무서식 작성', 'write', '사내 문서', '정해진 양식에 값을 채워 문서를 만든다'),
    // 시장·보고
    tool('search_report_templates', '보고서 서식 검색', 'read', '시장·보고', '보고서 양식을 찾는다'),
    tool('get_report_template', '보고서 서식 열람', 'read', '시장·보고', '양식 내용을 연다'),
    tool('save_morning_report', '일일 시장동향 보고 등록', 'write', '시장·보고', '오늘 시장동향 보고를 등록한다'),
    // 여신
    tool('loans_maturing', '만기도래 여신 조회', 'read', '여신', '기간 안에 만기가 오는 여신을 찾는다'),
    tool('send_maturity_alert', '만기도래 알림 등록', 'write', '여신', '담당자 알림함에 만기 알림을 남긴다'),
    tool('prepare_maturity_notices', '만기 안내문 작성', 'read', '여신', '고객에게 보낼 만기 안내문 초안을 만든다'),
    tool('send_maturity_notice', '만기 안내문 발송', 'send', '여신', '고객에게 만기 안내 메일을 보낸다'),
    tool('get_review_case', '여신심사 진행 조회', 'read', '여신', '심사 건의 진행 상태를 본다'),
    tool('submit_review_request', '여신심사 의뢰', 'send', '여신', '여신심사부에 심사를 의뢰한다'),
    // 계산
    tool('calculate', '계산', 'read', '계산', '이자·금액 같은 계산을 한다'),
    tool('today', '영업일 계산', 'read', '계산', '오늘과 영업일을 계산한다'),
  ],
  subagents: [
    { id: 'doc-researcher', label: '문서 조사', tools: ['search_doc', 'get_doc_chunk', 'parse_doc'],
      description: '사내 내규·지침을 찾아 원문을 확인하거나, 사용자가 올린 첨부 서류를 판독할 때 맡긴다.' },
    { id: 'mail-drive-reader', label: '메일·드라이브 정리', tools: ['search_mail', 'read_mail', 'search_drive', 'list_drive_files', 'read_drive_file'],
      description: '메일함이나 Drive 에서 메일·파일을 찾아 읽고 요점을 정리할 때 맡긴다. 읽기만 한다.' },
    { id: 'market-analyst', label: '시장 데이터', tools: ['market_snapshot', 'market_history', 'search_report_templates', 'get_report_template', 'save_morning_report'],
      description: '고시환율·기준금리를 조회하거나 기간 추이를 정리할 때, 일일 시장동향 보고를 등록할 때 맡긴다.' },
    { id: 'calculator', label: '계산 검증', tools: ['calculate', 'today'],
      description: '합계·차액·증감률·비율 계산이나 영업일·날짜 계산을 정확히 해야 할 때 맡긴다.' },
    { id: 'form-writer', label: '서식 작성', tools: ['fill_document'],
      description: '정해진 업무 서식으로 문서를 만들어 저장할 때 맡긴다.' },
  ],
  middleware: [
    { key: 'user_memory', label: '사용자 기억 (직원별 메모를 읽고 씀)', params: [] },
    { key: 'todo_list', label: '할 일 목록 (write_todos)', params: [] },
    { key: 'tool_call_limit', label: '도구 호출 횟수 제한', params: ['tool_name', 'run_limit'] },
  ],
}

const spec = (name: string, system_prompt: string, tools: string[], subagents: string[] = []): T.AgentSpec => ({
  name, system_prompt, model_id: 'raon', tools, subagents, middleware: [{ key: 'todo_list', params: {} }],
})

export const agents: T.AgentDetail[] = [
  {
    id: 101, name: '내규 질의응답', description: '내규·지침을 찾아 근거 조문과 함께 답한다', owner: kim, scope: 'company', status: 'active',
    latest_version_no: 3, updated_at: ago(60 * 24), has_unpublished_changes: false,
    draft_spec: spec('내규 질의응답', '너는 은행 내규 안내 담당이다. 답에는 반드시 근거 조문을 적는다.', ['search_doc', 'get_doc_chunk'], ['doc-researcher']),
    versions: [
      { version_no: 3, note: '근거 조문 형식 정리', published_by: kim, published_at: ago(60 * 24) },
      { version_no: 2, note: null, published_by: kim, published_at: ago(60 * 24 * 5) },
      { version_no: 1, note: '첫 배포', published_by: kim, published_at: ago(60 * 24 * 9) },
    ],
  },
  {
    id: 102, name: '메일 요약·회신', description: '메일함을 정리하고 회신 초안을 보낸다', owner: kim, scope: 'personal', status: 'active',
    latest_version_no: 1, updated_at: ago(90), has_unpublished_changes: true,
    draft_spec: spec('메일 요약·회신', '받은 메일을 요약하고, 요청하면 회신을 보낸다. 보내기 전에 받는 사람을 다시 확인한다.', ['search_mail', 'read_mail', 'send_mail'], ['mail-drive-reader']),
    versions: [{ version_no: 1, note: '첫 배포', published_by: kim, published_at: ago(60 * 30) }],
  },
  {
    id: 103, name: '시장동향 보고', description: '고시환율·기준금리로 아침 보고를 만든다', owner: lee, scope: 'dept', status: 'active',
    latest_version_no: 2, updated_at: ago(60 * 48), has_unpublished_changes: false,
    draft_spec: spec('시장동향 보고', '오늘 시장 지표를 조회해 정해진 양식으로 보고를 등록한다.', ['market_snapshot', 'save_morning_report'], ['market-analyst']),
    versions: [
      { version_no: 2, note: null, published_by: lee, published_at: ago(60 * 48) },
      { version_no: 1, note: null, published_by: lee, published_at: ago(60 * 24 * 7) },
    ],
  },
  {
    id: 104, name: '서류 판독 (작성 중)', description: null, owner: kim, scope: 'personal', status: 'active',
    latest_version_no: null, updated_at: ago(15), has_unpublished_changes: true,
    draft_spec: spec('서류 판독 (작성 중)', '', ['parse_doc']), versions: [],
  },
]

export const memories: T.UserMemory[] = [
  { id: 1, agent: null, content: '- 보고서는 표로 정리\n- 금액은 원 단위, 천 단위 쉼표', updated_via: 'agent', updated_at: '2026-12-10T09:12:00+09:00' },
]

export const chatSessions: T.ChatSession[] = [
  { id: 's-1', agent_id: 101, agent_name: '내규 질의응답', agent_version_no: 3, title: '외화 대출 한도 문의', updated_at: ago(30), agent_removed: false },
  { id: 's-2', agent_id: 102, agent_name: '메일 요약·회신', agent_version_no: 1, title: '어제 받은 메일 정리', updated_at: ago(60 * 5), agent_removed: false },
]

export const chatMessages: Record<string, T.ChatMessage[]> = {
  's-1': [
    { id: 'm-1', role: 'user', content: '개인사업자 외화 대출 한도 기준이 뭐예요?', created_at: ago(31) },
    {
      id: 'm-2', role: 'assistant', created_at: ago(30),
      content: '개인사업자 외화 대출은 여신업무지침 제12조에 따라 연간 외화 수입 실적의 50% 안에서 정해요.\n\n근거: 여신업무지침 제12조 2항 (doc_id 4821)',
      steps: [
        { id: 'st-1', kind: 'subagent', label: '문서 조사', status: 'done' },
        { id: 'st-2', kind: 'tool', label: '내규·지침 검색', status: 'done', detail: '"외화 대출 한도 개인사업자"' },
        { id: 'st-3', kind: 'tool', label: '내규 조문 열람', status: 'done', detail: '여신업무지침 제12조' },
      ],
    },
  ],
  's-2': [],
}

export const approvals: T.Approval[] = [
  {
    id: 501, kind: 'tool', thread_id: 's-9', source: { type: 'chat', name: '거래처 회신 (메일 요약·회신)' },
    requester: lee, approver: kim, tool_name: 'send_mail', title: '메일 발송 — 거래처 담당자에게 회신',
    payload: { to: ['partner@example.com'], subject: '요청하신 서류 회신', body: '안녕하세요. 요청하신 서류를 첨부합니다.' },
    reason: '외부로 메일을 보내는 도구는 팀장 승인이 필요합니다.', status: 'pending', created_at: ago(12), decided_at: null, decided_by: null,
  },
  {
    id: 502, kind: 'workflow_step', thread_id: 'run-7', source: { type: 'workflow', name: '만기 안내 일괄 발송' },
    requester: kim, approver: null, tool_name: null, title: '발송 전 확인 — 만기 안내문 14건',
    payload: { count: 14, preview_file: '/runs/run-7/notices.pdf' }, reason: null,
    status: 'pending', created_at: ago(40), decided_at: null, decided_by: null,
  },
  {
    id: 503, kind: 'tool', thread_id: 's-8', source: { type: 'chat', name: '심사 의뢰' },
    requester: kim, approver: choi, tool_name: 'submit_review_request', title: '여신심사 의뢰 — 사업자 대출 2건',
    payload: { cases: ['C-2026-1188', 'C-2026-1190'] }, reason: '심사 의뢰는 부서장 승인 대상입니다.',
    status: 'pending', created_at: ago(70), decided_at: null, decided_by: null,
  },
  {
    id: 504, kind: 'tool', thread_id: 's-7', source: { type: 'chat', name: '보고 등록' },
    requester: kim, approver: null, tool_name: 'save_morning_report', title: '일일 시장동향 보고 등록',
    payload: { date: '2026-12-13' }, reason: '쓰기 도구는 승인 후 실행합니다.',
    status: 'approved', created_at: ago(60 * 26), decided_at: ago(60 * 25), decided_by: kim,
  },
]

const emptyGraph = (): T.WorkflowGraph => ({ inputs: [], nodes: [], edges: [] })

export const workflows: T.WorkflowDetail[] = [
  {
    id: 'wf-1', name: '만기 안내 일괄 발송', latest_release_no: 1, updated_at: ago(60 * 3),
    releases: [{ release_no: 1, note: '첫 배포', published_by: kim, published_at: ago(60 * 20) }],
    draft_graph: {
      inputs: [{ key: 'month', type: 'string', description: '대상 월 (예: 2027-01)' }],
      nodes: [
        { id: 'start', type: 'start', position: { x: 40, y: 160 }, data: { label: '매월 1일 아침', trigger: { type: 'schedule', cron: '0 9 1 * *' } } },
        { id: 'n1', type: 'agent', position: { x: 340, y: 160 }, data: {
          label: '만기 대상 정리', agent_id: 103, version_no: 2, task: '{{input.month}} 만기 도래 여신을 조회해 안내 대상 목록을 만든다.',
          outputs: [{ key: 'count', type: 'number', description: '대상 건수' }, { key: 'list_file', type: 'file', description: '대상 목록 파일' }],
          retry: 1, on_error: 'stop',
        } },
        { id: 'n2', type: 'condition', position: { x: 640, y: 160 }, data: {
          label: '대상이 있나', match: 'all', rules: [{ attr: 'n1.count', op: 'gt', value: 0 }],
        } },
        { id: 'n3', type: 'approval', position: { x: 940, y: 60 }, data: {
          label: '발송 전 확인', approver_user_id: 4, message: '{{n1.count}}건 안내문을 보냅니다.', timeout_hours: 24,
        } },
        { id: 'n4', type: 'agent', position: { x: 1240, y: 60 }, data: {
          label: '안내문 발송', agent_id: 102, version_no: 1, task: '{{n1.list_file}} 의 고객에게 만기 안내문을 보낸다.',
          outputs: [{ key: 'sent', type: 'number', description: '보낸 건수' }],
        } },
        { id: 'n5', type: 'notify', position: { x: 1540, y: 60 }, data: {
          label: '담당자에게 결과 알림', channel: 'inbox', to_user_ids: [], title: '{{input.month}} 만기 안내 발송 완료', message: '{{n4.sent}}건 보냈어요.',
        } },
        { id: 'n6', type: 'end', position: { x: 1840, y: 60 }, data: { label: '발송 완료', outputs: [{ key: 'sent', value: '{{n4.sent}}' }] } },
        { id: 'n7', type: 'end', position: { x: 1240, y: 300 }, data: { label: '대상 없음', outputs: [{ key: 'sent', value: '0' }] } },
        { id: 'n8', type: 'note', position: { x: 340, y: -20 }, data: { label: '메모', text: '반려되면 실행을 멈춰요. 반려 갈래에 알림을 이으면 담당자에게 알릴 수 있어요.' } },
      ],
      edges: [
        { id: 'e0', source: 'start', target: 'n1' },
        { id: 'e1', source: 'n1', target: 'n2' },
        { id: 'e2', source: 'n2', target: 'n3', branch: 'true' },
        { id: 'e3', source: 'n3', target: 'n4', branch: 'approved' },
        { id: 'e4', source: 'n4', target: 'n5' },
        { id: 'e5', source: 'n5', target: 'n6' },
        { id: 'e6', source: 'n2', target: 'n7', branch: 'false' },
      ],
    },
  },
  { id: 'wf-2', name: '새 워크플로', latest_release_no: null, updated_at: ago(10), releases: [], draft_graph: emptyGraph() },
]

export const policyRules: T.PolicyRule[] = [
  { policy_rule_id: 'deny-external-send-grade4', priority: 10, tool: 'send_mail', decision: 'deny', roles: [],
    conditions: [{ attr: 'envelope.label', op: 'gte', value: 4 }, { attr: 'recipient.external', op: 'eq', value: true }],
    reason: '4등급 이상 문서는 외부로 보낼 수 없습니다.', enabled: true },
  { policy_rule_id: 'ask-send', priority: 50, tool: '*', decision: 'ask', roles: [],
    conditions: [{ attr: 'tool.effect', op: 'eq', value: 'send' }], reason: '발송 도구는 승인 후 실행합니다.', enabled: true },
  { policy_rule_id: 'allow-read', priority: 90, tool: '*', decision: 'allow', roles: [],
    conditions: [{ attr: 'tool.effect', op: 'eq', value: 'read' }], reason: null, enabled: true },
  { policy_rule_id: 'deny-review-non-loan', priority: 20, tool: 'submit_review_request', decision: 'deny', roles: [],
    conditions: [{ attr: 'principal.job', op: 'ne', value: '여신' }], reason: '여신 직무만 심사를 의뢰할 수 있습니다.', enabled: false },
]

const toolNames = ['search_doc', 'send_mail', 'market_snapshot', 'submit_review_request', 'read_mail', 'fill_document']
export const auditLogs: T.AuditLog[] = Array.from({ length: 57 }, (_, i) => {
  const toolName = toolNames[i % toolNames.length]
  const user = users[i % users.length]
  const effect = catalog.tools.find((t) => t.id === toolName)?.effect
  const decision = effect === 'send' ? (i % 4 === 0 ? 'deny' : 'ask') : effect === 'write' ? 'ask' : 'allow'
  return {
    id: 9000 - i, event_type: 'tool_call', ts: ago(i * 37), user, agent_id: 101 + (i % 3), agent_name: agents[i % 3].name,
    session_id: `s-${i % 5}`, run_id: null, tool_name: toolName,
    arguments: toolName === 'send_mail' ? { to: ['[가림]@example.com'], subject: '회신' } : { query: '외화 대출 한도' },
    context: { 'tool.effect': effect, 'envelope.label': (i % 5) + 1 },
    decision, reason: decision === 'allow' ? null : decision === 'deny' ? '4등급 이상 문서는 외부로 보낼 수 없습니다.' : '발송 도구는 승인 후 실행합니다.',
    rule_id: decision === 'allow' ? 'allow-read' : decision === 'deny' ? 'deny-external-send-grade4' : 'ask-send',
    approval: decision === 'ask' ? (i % 3 === 0 ? 'rejected' : 'approved') : null,
    executed: decision === 'allow' || (decision === 'ask' && i % 3 !== 0), tool_ok: decision === 'deny' ? null : true,
  }
})

export const shareRequests: T.ShareRequest[] = [
  { id: 71, agent: { id: 103, name: '시장동향 보고', latest_version_no: 2 }, requester: lee, requested_scope: 'company', status: 'pending',
    comment: '다른 부서에서도 아침 보고에 쓰고 싶다는 요청이 있었습니다.', requested_at: ago(60 * 5), decided_at: null, decided_by: null, decision_comment: null },
  { id: 72, agent: { id: 102, name: '메일 요약·회신', latest_version_no: 1 }, requester: kim, requested_scope: 'dept', status: 'pending',
    comment: null, requested_at: ago(60 * 2), decided_at: null, decided_by: null, decision_comment: null },
  { id: 70, agent: { id: 101, name: '내규 질의응답', latest_version_no: 3 }, requester: kim, requested_scope: 'company', status: 'approved',
    comment: null, requested_at: ago(60 * 24 * 8), decided_at: ago(60 * 24 * 7), decided_by: park, decision_comment: '근거 조문 표시 확인했습니다.' },
]

// 관리자 추천 템플릿 (나중에 실제로 등록한다). ready 는 핸들러가 카탈로그와 맞춰 본다
export const templates: T.AgentTemplate[] = [
  { id: 1, name: '내규 질의응답', description: '내규·지침을 찾아 근거 조문과 함께 답해요',
    example: '외화 대출 한도는 어떻게 정해져?', enabled: true, ready: true, updated_at: ago(60 * 24 * 3), updated_by: park,
    spec: spec('내규 질의응답', '너는 은행 내규 안내 담당이다. 답에는 반드시 근거 조문을 적는다.', ['search_doc', 'get_doc_chunk'], ['doc-researcher']) },
  { id: 2, name: '만기 안내 발송', description: '만기가 다가오는 여신을 찾아 고객 안내문을 쓰고 승인 뒤 보내요',
    example: '다음 달 만기 대상에게 안내문 보내줘', enabled: true, ready: true, updated_at: ago(60 * 24 * 6), updated_by: park,
    spec: spec('만기 안내 발송', '너는 여신 만기 안내 담당이다. 발송 전에 대상과 문구를 요약해 보여 준다.',
      ['loans_maturing', 'prepare_maturity_notices', 'send_maturity_notice', 'today']) },
  { id: 3, name: '일일 시장동향 보고', description: '고시환율·기준금리를 모아 아침 보고 양식으로 정리해요',
    example: '오늘 시장동향 보고 만들어줘', enabled: true, ready: true, updated_at: ago(60 * 24), updated_by: park,
    spec: spec('일일 시장동향 보고', '너는 시장동향 보고 담당이다. 수치는 조회한 값만 쓴다.', ['market_snapshot', 'market_history'], ['market-analyst']) },
  { id: 4, name: '고객 상담 기록 정리', description: '상담 메모를 CRM 양식으로 옮겨요 (CRM 도구 등록 전)',
    example: '오늘 상담 메모 정리해줘', enabled: false, ready: false, updated_at: ago(60 * 3), updated_by: park,
    spec: spec('고객 상담 기록 정리', '너는 상담 기록 정리 담당이다.', ['crm_write_note']) },
]

// 화면 권한 표. 행 = 화면 보기와 그 화면의 기능, 열 = 보안 등급. 서버의 page_permissions 와 같은 키를 쓴다
const ALL_GRADES = [1, 2, 3, 4, 5]
const row = (key: string, label: string, grades = ALL_GRADES): T.PagePermissionItem => ({ key, page: key.split('.')[0], label, grades: [...grades] })
export const pagePermissions: T.PagePermissionTable = {
  grades: ALL_GRADES,
  items: [
    row('chat', '작업 채팅 보기'), row('chat.send', '메시지 보내기'),
    row('approvals', '승인함 보기'),
    row('new', '새로 만들기 보기'), row('new.text', '말로 설명해 만들기'), row('new.template', '템플릿·공개 에이전트로 만들기'), row('new.workflow', '워크플로 만들기', [2, 3, 4, 5]),
    row('agents', '에이전트 목록 보기'), row('agents.run', '대화하기'), row('agents.edit', '편집·저장'), row('agents.publish', '배포', [2, 3, 4, 5]),
    row('agents.share', '공유 요청', [3, 4, 5]),
    row('workflows', '워크플로 보기', [2, 3, 4, 5]), row('workflows.edit', '편집·저장', [2, 3, 4, 5]), row('workflows.publish', '배포', [3, 4, 5]),
    row('workflows.run', '실행', [2, 3, 4, 5]),
  ],
}

// 관리자가 등록한 MCP 서버 (tools.yaml 의 mcp_servers 와 EXTRA_MCP_URLS 를 화면으로 옮긴 것)
const mcpTool = (id: string, name: string, display_name: string, effect: T.ToolEffect, description: string): T.McpTool =>
  ({ id, name, display_name, effect, description, enabled: true })
export const mcpServers: T.McpServer[] = [
  { id: 'gmail', builtin: true, label: 'Gmail', url: 'https://mcp.internal/gmail/mcp', token_env: 'GMAIL_MCP_TOKEN', enabled: true, status: 'connected', error: null, checked_at: ago(5),
    tools: [mcpTool('search_mail', 'search_mail', '메일함 검색', 'read', '내 메일함에서 메일을 찾는다'), mcpTool('read_mail', 'read_mail', '메일 열람', 'read', '메일 본문과 첨부를 연다'),
      mcpTool('send_mail', 'send_mail', '메일 발송', 'send', '내 계정으로 메일을 보낸다')] },
  { id: 'drive', builtin: true, label: 'Google Drive', url: 'https://mcp.internal/drive/mcp', token_env: 'GDRIVE_MCP_TOKEN', enabled: true, status: 'connected', error: null, checked_at: ago(5),
    tools: [mcpTool('search_drive', 'search_drive', 'Drive 검색', 'read', 'Drive에서 파일을 찾는다'), mcpTool('list_drive_files', 'list_drive_files', 'Drive 폴더 보기', 'read', '폴더 안 파일 목록을 본다'),
      mcpTool('read_drive_file', 'read_drive_file', 'Drive 파일 읽기', 'read', 'Drive 파일 내용을 읽는다')] },
  { id: 'market', builtin: true, label: '시장 데이터', url: 'https://mcp.internal/market/mcp', token_env: 'MARKET_MCP_TOKEN', enabled: true, status: 'connected', error: null, checked_at: ago(5),
    tools: [mcpTool('market_snapshot', 'market_snapshot', '고시환율·기준금리 조회', 'read', '오늘 고시환율과 기준금리를 가져온다'),
      mcpTool('market_history', 'market_history', '환율·기준금리 기간 추이 조회', 'read', '기간별 환율·금리 추이를 가져온다')] },
  { id: 'fetch', builtin: false, label: '웹 페이지 읽기', url: 'http://127.0.0.1:9105/mcp', token_env: null, enabled: true, status: 'connected', error: null, checked_at: ago(30),
    tools: [mcpTool('fetch__fetch', 'fetch', '웹 페이지 읽기', 'read', '인터넷 주소의 웹 페이지 본문을 마크다운으로 가져온다')] },
  { id: 'excel', builtin: false, label: '엑셀', url: 'http://127.0.0.1:9103/mcp', token_env: null, enabled: true, status: 'error', error: '연결할 수 없어요 (connection refused)', checked_at: ago(12),
    tools: [mcpTool('excel__create_workbook', 'create_workbook', '엑셀 파일 만들기', 'write', '빈 엑셀 파일(xlsx)을 새로 만든다'),
      mcpTool('excel__write_range', 'write_range', '엑셀에 값 쓰기', 'write', '지정한 시트·칸부터 표 형태의 값을 쓴다')] },
]

// 지식(RAG)으로 고를 수 있는 사내 문서 (doc 표). 서버가 사용자 권한·등급으로 걸러 준다
export const documents: T.KnowledgeDoc[] = [
  { id: 501, title: '여신업무 취급 세칙', category: '내규', security_grade: 2, owner_dept: '여신기획부', updated_at: ago(60 * 24 * 20) },
  { id: 502, title: '외화대출 취급 지침', category: '내규', security_grade: 2, owner_dept: '외환사업부', updated_at: ago(60 * 24 * 41) },
  { id: 503, title: '여신 만기 관리 매뉴얼', category: '매뉴얼', security_grade: 1, owner_dept: '여신기획부', updated_at: ago(60 * 24 * 7) },
  { id: 504, title: '고객 안내문 작성 가이드', category: '매뉴얼', security_grade: 1, owner_dept: '소비자보호부', updated_at: ago(60 * 24 * 3) },
  { id: 505, title: '기업 운전자금대출 상품설명서', category: '상품', security_grade: 1, owner_dept: '기업금융부', updated_at: ago(60 * 24 * 60) },
  { id: 506, title: '금융소비자보호법 주요 조문', category: '법령', security_grade: 1, owner_dept: '준법감시부', updated_at: ago(60 * 24 * 90) },
  { id: 507, title: '여신심사 기준 개정 안내', category: '공문', security_grade: 3, owner_dept: '여신심사부', updated_at: ago(60 * 24 * 2) },
  { id: 508, title: '내부통제 운영 규정', category: '내규', security_grade: 3, owner_dept: '준법감시부', updated_at: ago(60 * 24 * 15) },
]
