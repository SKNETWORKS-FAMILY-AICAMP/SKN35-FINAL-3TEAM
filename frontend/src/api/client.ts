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

export const api = {
  me: () => get<T.Me>('/me'), // GET /api/me
  catalog: () => get<T.Catalog>('/catalog'), // GET /api/catalog
  users: (q: string) => get<T.UserSearchResponse>(`/users${qs({ q })}`), // GET /api/users?q=

  agents: {
    list: (view: 'mine' | 'usable') => get<T.AgentSummary[]>(`/agents${qs({ view })}`), // GET /api/agents?view=
    create: (b: T.CreateAgentRequest) => post<T.AgentDetail>('/agents', b), // POST /api/agents
    get: (id: number) => get<T.AgentDetail>(`/agents/${id}`), // GET /api/agents/:id
    saveDraft: (id: number, b: T.SaveAgentDraftRequest) => put<T.AgentDetail>(`/agents/${id}`, b), // PUT /api/agents/:id
    publish: (id: number, b: T.PublishRequest) => post<T.AgentVersionSummary>(`/agents/${id}/versions`, b), // POST /api/agents/:id/versions
    versions: (id: number) => get<T.AgentVersionSummary[]>(`/agents/${id}/versions`), // GET /api/agents/:id/versions
    draftEdit: (b: T.DraftEditRequest) => post<T.DraftEditResponse>('/agents/draft-edit', b), // POST /api/agents/draft-edit
    requestShare: (id: number, b: T.ShareRequestCreate) => post<T.ShareRequest>(`/agents/${id}/share-requests`, b), // POST /api/agents/:id/share-requests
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

  permissions: () => get<T.MyPermissions>('/page-permissions'), // GET /api/page-permissions
  documents: (q: string) => get<T.KnowledgeDoc[]>(`/documents${qs({ q })}`), // GET /api/documents?q=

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
    shareRequests: (status: 'pending' | 'done') => get<T.ShareRequest[]>(`/admin/share-requests${qs({ status })}`), // GET /api/admin/share-requests?status=
    decideShare: (id: number, b: T.ShareDecisionRequest) => post<T.ShareRequest>(`/admin/share-requests/${id}/decision`, b), // POST /api/admin/share-requests/:id/decision
    templates: () => get<T.AgentTemplate[]>('/admin/templates'), // GET /api/admin/templates
    createTemplate: (b: T.TemplateSaveRequest) => post<T.AgentTemplate>('/admin/templates', b), // POST /api/admin/templates
    updateTemplate: (id: number, b: T.TemplateSaveRequest) => put<T.AgentTemplate>(`/admin/templates/${id}`, b), // PUT /api/admin/templates/:id
    deleteTemplate: (id: number) => del(`/admin/templates/${id}`), // DELETE /api/admin/templates/:id
    mcpServers: () => get<T.McpServer[]>('/admin/mcp-servers'), // GET /api/admin/mcp-servers
    createMcpServer: (b: T.McpServerSaveRequest) => post<T.McpServer>('/admin/mcp-servers', b), // POST /api/admin/mcp-servers (등록하면 바로 연결해 도구 목록을 받는다)
    updateMcpServer: (id: string, b: T.McpServerSaveRequest) => put<T.McpServer>(`/admin/mcp-servers/${encodeURIComponent(id)}`, b), // PUT /api/admin/mcp-servers/:id
    deleteMcpServer: (id: string) => del(`/admin/mcp-servers/${encodeURIComponent(id)}`), // DELETE /api/admin/mcp-servers/:id
    refreshMcpServer: (id: string) => post<T.McpServer>(`/admin/mcp-servers/${encodeURIComponent(id)}/refresh`, {}), // POST /api/admin/mcp-servers/:id/refresh
    pagePermissions: () => get<T.PagePermissionTable>('/admin/page-permissions'), // GET /api/admin/page-permissions
    setPagePermission: (key: string, b: T.PagePermissionUpdate) => put<T.PagePermissionItem>(`/admin/page-permissions/${encodeURIComponent(key)}`, b), // PUT /api/admin/page-permissions/:key
  },
}

// GET /api/threads/:thread_id/events (SSE)
export const threadEventsUrl = (threadId: string) => apiUrl(`/threads/${encodeURIComponent(threadId)}/events`)
