// 엔드포인트 함수. 화면은 이 함수만 부른다 (목이든 진짜 백엔드든 같은 주소로 나간다).
import { config } from '@/config'
import type * as T from './types'

export class ApiRequestError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

export function apiUrl(path: string) {
  return `${config.apiBaseUrl}/api${path}`
}

async function request<R>(method: string, path: string, body?: unknown): Promise<R> {
  const res = await fetch(apiUrl(path), {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: 'include',
  })
  if (!res.ok) {
    const err = (await res.json().catch(() => null)) as T.ApiError | null
    throw new ApiRequestError(res.status, err?.detail ?? res.statusText)
  }
  return res.status === 204 ? (undefined as R) : res.json()
}

function qs(params: object) {
  const entries = Object.entries(params).filter(([, v]) => v !== undefined && v !== '')
  return entries.length ? `?${new URLSearchParams(entries.map(([k, v]) => [k, String(v)]))}` : ''
}

const get = <R>(p: string) => request<R>('GET', p)
const post = <R>(p: string, b?: unknown) => request<R>('POST', p, b ?? {})
const put = <R>(p: string, b: unknown) => request<R>('PUT', p, b)
const del = (p: string) => request<void>('DELETE', p)

function agentSummary(agent: T.HomeAgent): T.AgentSummary {
  return { ...agent, status: 'active', owner: { id: agent.creator_id, name: agent.creator_name, dept_name: null } }
}

type LiveDetail = T.HomeAgent & Pick<T.AgentDetail, 'versions' | 'has_unpublished_changes' | 'can_edit' | 'can_request_share'> & {
  draft_spec: T.AgentSpec | null
}

async function getAgent(id: number): Promise<T.AgentDetail> {
  if (config.useMock) return get<T.AgentDetail>(`/agents/${id}`)
  const agent = await get<LiveDetail>(`/agents/${id}`)
  return { ...agent, ...agentSummary(agent), draft_spec: agent.draft_spec ??
    { name: agent.name, system_prompt: '', model_id: null, tools: [], subagents: [], middleware: [] } }
}

// 실서버 GET /api/agents 는 { personal, dept, company } 묶음이다. mine = 내가 만든 것, usable = 배포된 것 (워크플로·채팅에서 고를 수 있는)
async function listAgents(view: 'mine' | 'usable'): Promise<T.AgentSummary[]> {
  if (config.useMock) return get<T.AgentSummary[]>(`/agents${qs({ view })}`)
  const [home, me] = await Promise.all([get<T.HomeAgents>('/agents'), get<T.Me>('/auth/me')])
  const all = Object.values(home).flat().map(agentSummary)
  return view === 'mine' ? all.filter((a) => a.owner.id === me.id) : all.filter((a) => a.latest_version_no)
}

type LiveShare = Omit<T.ShareRequest, 'decided_by'> & { decider: T.UserRef | null }
const shareOut = (record: LiveShare): T.ShareRequest => ({ ...record, decided_by: record.decider })

export const api = {
  me: () => get<T.Me>(config.useMock ? '/me' : '/auth/me'),
  memories: {
    list: () => get<T.UserMemory[]>('/me/memories'), // GET /api/me/memories
    save: (agentId: number | null, content: string) =>
      put<T.UserMemory>(agentId ? `/me/memories/agents/${agentId}` : '/me/memories/common', { content }),
    remove: (agentId: number | null) => del(agentId ? `/me/memories/agents/${agentId}` : '/me/memories/common'),
  },
  login: (login_id: string, password: string) => post('/auth/login', { login_id, password }),
  logout: () => post<void>('/auth/logout'),
  catalog: () => get<T.Catalog>('/catalog'), // GET /api/catalog
  users: (q: string) => get<T.UserSearchResponse>(`/users${qs({ q })}`), // GET /api/users?q=

  agents: {
    list: listAgents, // GET /api/agents?view= (실서버는 범위별 묶음을 펼쳐서)
    home: () => get<T.HomeAgents>('/agents'),
    create: (b: T.CreateAgentRequest) => post<T.AgentDetail>('/agents', b), // POST /api/agents
    get: getAgent,
    saveDraft: async (id: number, b: T.SaveAgentDraftRequest) => {
      if (config.useMock) return put<T.AgentDetail>(`/agents/${id}`, b)
      await request('PATCH', `/agents/${id}`, b)
      return getAgent(id)
    },
    publish: (id: number, b: T.PublishRequest) =>
      post<T.AgentVersionSummary>(`/agents/${id}/${config.useMock ? 'versions' : 'publish'}`, b),
    // GET /api/agents/:id/versions (실서버는 상세에 들어 있는 versions 를 쓴다)
    versions: async (id: number) => (config.useMock ? get<T.AgentVersionSummary[]>(`/agents/${id}/versions`) : (await getAgent(id)).versions),
    draftEdit: (b: T.DraftEditRequest) => post<T.DraftEditResponse>('/agents/draft-edit', b), // POST /api/agents/draft-edit
    requestShare: (id: number, b: T.ShareRequestCreate) => post<T.ShareRequest>(`/agents/${id}/share-requests`,
      config.useMock ? b : { scope: b.requested_scope, comment: b.comment }),
    run: (id: number, message: string) => post<{ reply: string | null; status: 'waiting' | 'completed'; approval_ids: number[] }>(
      `/agents/${id}/run`, { message }),
    testRun: (id: number, b: T.TestRunRequest) => post<T.RunStarted>(`/agents/${id}/test-runs`, b), // POST /api/agents/:id/test-runs
  },

  chat: {
    sessions: () => get<T.ChatSession[]>('/chat/sessions'), // GET /api/chat/sessions
    create: (b: T.CreateChatSessionRequest) => post<T.ChatSession>('/chat/sessions', b), // POST /api/chat/sessions
    messages: (id: string) => get<T.ChatMessage[]>(`/chat/sessions/${id}/messages`), // GET /api/chat/sessions/:id/messages
    send: (id: string, b: T.SendMessageRequest) => post<T.RunStarted>(`/chat/sessions/${id}/messages`, b), // POST /api/chat/sessions/:id/messages
  },

  templates: {
    list: () => get<T.AgentTemplate[]>('/templates'), // GET /api/templates (켠 것만)
  },

  documents: (q: string) => get<T.KnowledgeDoc[]>(`/knowledge/documents${qs({ q })}`), // GET /api/knowledge/documents?q= (빌더 지식 단계)

  approvals: {
    list: (box: T.ApprovalBox, status: 'pending' | 'done') => get<T.Approval[]>(`/approvals${qs({ box, status })}`), // GET /api/approvals?box=&status=
    get: (id: number) => get<T.Approval>(`/approvals/${id}`), // GET /api/approvals/:id
    decide: (id: number, b: T.ApprovalDecisionRequest) => post<T.ApprovalDecisionResponse>(`/approvals/${id}/decision`, b), // POST /api/approvals/:id/decision
  },

  workflows: {
    list: () => get<T.WorkflowSummary[]>('/workflows'), // GET /api/workflows
    create: (name: string) => post<T.WorkflowDetail>('/workflows', { name }), // POST /api/workflows
    get: (id: string) => get<T.WorkflowDetail>(`/workflows/${id}`), // GET /api/workflows/:id
    saveDraft: (id: string, b: T.SaveWorkflowDraftRequest) => put<T.WorkflowDetail>(`/workflows/${id}`, b), // PUT /api/workflows/:id
    publish: (id: string, b: T.PublishRequest) => post<T.WorkflowReleaseSummary>(`/workflows/${id}/releases`, b), // POST /api/workflows/:id/releases
    draftFromText: (b: T.WorkflowDraftRequest) => post<T.WorkflowDraftResponse>('/workflows/draft-from-text', b), // POST /api/workflows/draft-from-text
    run: (id: string, b: T.StartWorkflowRunRequest) => post<T.RunStarted>(`/workflows/${id}/runs`, b), // POST /api/workflows/:id/runs
  },

  admin: {
    rules: () => get<T.PolicyRule[]>('/admin/policy-rules'), // GET /api/admin/policy-rules
    createRule: (b: T.PolicyRule) => post<T.PolicyRule>('/admin/policy-rules', b), // POST /api/admin/policy-rules
    updateRule: (id: string, b: T.PolicyRule) => put<T.PolicyRule>(`/admin/policy-rules/${encodeURIComponent(id)}`, b), // PUT /api/admin/policy-rules/:id
    deleteRule: (id: string) => del(`/admin/policy-rules/${encodeURIComponent(id)}`), // DELETE /api/admin/policy-rules/:id
    auditLogs: (q: T.AuditLogQuery) => get<T.Page<T.AuditLog>>(`/admin/audit-logs${qs(q)}`), // GET /api/admin/audit-logs
    shareRequests: async (status: 'pending' | 'done') => {
      if (config.useMock) return get<T.ShareRequest[]>(`/admin/share-requests${qs({ status })}`)
      const shares = await get<LiveShare[]>('/share-requests')
      return shares.filter((share) => (share.status === 'pending') === (status === 'pending')).map(shareOut)
    },
    decideShare: async (id: number, b: T.ShareDecisionRequest) => {
      if (config.useMock) return post<T.ShareRequest>(`/admin/share-requests/${id}/decision`, b)
      return shareOut(await post<LiveShare>(`/share-requests/${id}/decision`, {
        approved: b.outcome === 'approved', comment: b.comment,
      }))
    },
    templates: () => get<T.AgentTemplate[]>('/admin/templates'), // GET /api/admin/templates
    createTemplate: (b: T.TemplateSaveRequest) => post<T.AgentTemplate>('/admin/templates', b), // POST /api/admin/templates
    updateTemplate: (id: number, b: T.TemplateSaveRequest) => put<T.AgentTemplate>(`/admin/templates/${id}`, b), // PUT /api/admin/templates/:id
    deleteTemplate: (id: number) => del(`/admin/templates/${id}`), // DELETE /api/admin/templates/:id
    mcpServers: () => get<T.McpServer[]>('/admin/mcp-servers'), // GET /api/admin/mcp-servers
    createMcpServer: (b: T.McpServerSaveRequest) => post<T.McpServer>('/admin/mcp-servers', b), // POST /api/admin/mcp-servers (등록하면 바로 연결해 도구 목록을 받는다)
    updateMcpServer: (id: string, b: T.McpServerSaveRequest) => put<T.McpServer>(`/admin/mcp-servers/${encodeURIComponent(id)}`, b), // PUT /api/admin/mcp-servers/:id
    deleteMcpServer: (id: string) => del(`/admin/mcp-servers/${encodeURIComponent(id)}`), // DELETE /api/admin/mcp-servers/:id
    refreshMcpServer: (id: string) => post<T.McpServer>(`/admin/mcp-servers/${encodeURIComponent(id)}/reconnect`, {}), // POST /api/admin/mcp-servers/:id/reconnect
    mcpProfiles: () => get<{ profiles: string[] }>('/admin/mcp-servers/profiles'), // GET /api/admin/mcp-servers/profiles
    screenRoles: () => get<T.ScreenRole[]>('/admin/screen-roles'), // GET /api/admin/screen-roles
    setScreenRole: (name: string, permissions: T.ScreenPermissions) => put<T.ScreenRole>(`/admin/screen-roles/${encodeURIComponent(name)}`, { permissions }), // PUT /api/admin/screen-roles/:role
  },
}

// GET /api/threads/:thread_id/events (SSE)
// after: 다시 연결할 때 마지막으로 받은 이벤트 id (그 뒤 것만 받는다)
export const threadEventsUrl = (threadId: string, after?: string | null) =>
  apiUrl(`/threads/${encodeURIComponent(threadId)}/events${after ? qs({ after }) : ''}`)
