// 엔드포인트 함수. 화면은 이 함수만 부른다. 서버 응답 모양이 화면과 다른 곳은 여기서 맞춘다.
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

// body 가 FormData 면 파일 올리기 (multipart, Content-Type 은 브라우저가 정한다), 아니면 JSON
async function request<R>(method: string, path: string, body?: unknown): Promise<R> {
  const form = body instanceof FormData
  const res = await fetch(apiUrl(path), {
    method,
    headers: body === undefined || form ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : form ? body : JSON.stringify(body),
    credentials: 'include',
  })
  if (!res.ok) {
    const err = (await res.json().catch(() => null)) as Partial<T.ApiError> | null
    throw new ApiRequestError(res.status, typeof err?.detail === 'string' ? err.detail : res.statusText) // 422 는 detail 이 목록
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

// 화면별 API 파일(api/admin·documents·me·workflows.ts)이 같은 요청 방식(쿠키·오류 문장)을 쓰게 내보낸다
// 파일로 받는다. 서버가 거절하면(기간 초과 등) 오류 글을 파일로 저장하지 않고 화면에 알릴 수 있게 던진다
async function download(path: string) {
  const res = await fetch(apiUrl(path), { credentials: 'include' })
  if (!res.ok) throw new ApiRequestError(res.status, ((await res.json().catch(() => null)) as T.ApiError | null)?.detail ?? res.statusText)
  const link = document.createElement('a')
  link.href = URL.createObjectURL(await res.blob())
  link.download = /filename="([^"]+)"/.exec(res.headers.get('Content-Disposition') ?? '')?.[1] ?? ''
  link.click()
  URL.revokeObjectURL(link.href)
}

export const http = { get, post, put, del, patch: <R>(p: string, b: unknown) => request<R>('PATCH', p, b), qs }

function agentSummary(agent: T.HomeAgent): T.AgentSummary {
  return { ...agent, status: 'active', owner: { id: agent.creator_id, name: agent.creator_name, dept_name: null } }
}

type LiveDetail = T.HomeAgent & Pick<T.AgentDetail, 'versions' | 'has_unpublished_changes' | 'can_edit' | 'can_request_share'> & {
  draft_spec: T.AgentSpec | null
}

async function getAgent(id: number): Promise<T.AgentDetail> {
  const agent = await get<LiveDetail>(`/agents/${id}`)
  return { ...agent, ...agentSummary(agent), draft_spec: agent.draft_spec ??
    { name: agent.name, system_prompt: '', model_id: null, tools: [], subagents: [], middleware: [] } }
}

// GET /api/agents 는 { personal, dept, company } 묶음이다. 배포된 것만 펼친다 (워크플로·채팅·새로 만들기에서 고를 수 있는)
async function usableAgents(): Promise<T.AgentSummary[]> {
  const home = await get<T.HomeAgents>('/agents')
  return Object.values(home).flat().map(agentSummary).filter((a) => a.latest_version_no)
}

type LiveShare = Omit<T.ShareRequest, 'decided_by'> & { decider: T.UserRef | null }
const shareOut = (record: LiveShare): T.ShareRequest => ({ ...record, decided_by: record.decider })

export const api = {
  me: () => get<T.Me>('/auth/me'),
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
    usable: usableAgents, // GET /api/agents (범위별 묶음을 펼쳐 배포된 것만)
    home: () => get<T.HomeAgents>('/agents'),
    default: () => get<T.DefaultAgent | null>('/agents/default'), // GET /api/agents/default (목록에는 안 나온다)
    create: (b: T.CreateAgentRequest) => post<T.AgentDetail>('/agents', b), // POST /api/agents
    get: getAgent,
    saveDraft: async (id: number, b: T.SaveAgentDraftRequest) => { // PATCH /api/agents/:id 뒤 상세를 다시 읽는다
      await request('PATCH', `/agents/${id}`, b)
      return getAgent(id)
    },
    publish: (id: number, b: T.PublishRequest) => post<T.AgentVersionSummary>(`/agents/${id}/publish`, b), // POST /api/agents/:id/publish
    versions: async (id: number) => (await getAgent(id)).versions, // 상세(GET /api/agents/:id)에 들어 있다
    version: (id: number, no: number) => get<T.AgentVersionPreview>(`/agents/${id}/versions/${no}`), // GET /api/agents/:id/versions/:no
    draftEdit: (b: T.DraftEditRequest) => post<T.DraftEditResponse>('/agents/draft-edit', b), // POST /api/agents/draft-edit
    requestShare: (id: number, b: T.ShareRequestCreate) => // POST /api/agents/:id/share-requests
      post<T.ShareRequest>(`/agents/${id}/share-requests`, { scope: b.requested_scope, comment: b.comment }),
    stopShare: (id: number) => del(`/agents/${id}/share`), // DELETE /api/agents/:id/share (관리자·부서장만)
    testRun: (id: number, b: T.TestRunRequest) => post<T.RunStarted>(`/agents/${id}/test-runs`, b), // POST /api/agents/:id/test-runs
    remove: (id: number) => del(`/agents/${id}`), // DELETE /api/agents/:id (워크플로·다른 에이전트가 쓰면 409)
  },

  chat: {
    sessions: () => get<T.ChatSession[]>('/chat/sessions'), // GET /api/chat/sessions
    create: (b: T.CreateChatSessionRequest) => post<T.ChatSession>('/chat/sessions', b), // POST /api/chat/sessions
    messages: (id: string) => get<T.ChatMessage[]>(`/chat/sessions/${id}/messages`), // GET /api/chat/sessions/:id/messages
    send: (id: string, b: T.SendMessageRequest) => post<T.RunStarted>(`/chat/sessions/${id}/messages`, b), // POST /api/chat/sessions/:id/messages
    stop: (id: string) => post<void>(`/chat/sessions/${id}/stop`),
    remove: (id: string) => del(`/chat/sessions/${id}`),
    removeMany: (ids: string[]) => post<T.DeleteChatSessionsResponse>('/chat/sessions/delete', { ids }), // POST /api/chat/sessions/delete (선택 삭제)
  },

  templates: {
    list: () => get<T.AgentTemplate[]>('/templates'), // GET /api/templates (켠 것만)
  },

  documents: (q: string) => get<T.KnowledgeDoc[]>(`/knowledge/documents${qs({ q })}`), // GET /api/knowledge/documents?q= (빌더 지식 단계)
  documentsByIds: (ids: number[]) => get<T.KnowledgeDoc[]>(`/knowledge/documents?${new URLSearchParams(ids.map((id) => ['ids', String(id)]))}`), // 그중 지금 쓸 수 있는 것만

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
    stop: (id: string, runId: string) => post<void>(`/workflows/${id}/runs/${runId}/stop`),
    remove: (id: string) => del(`/workflows/${id}`),
  },

  inbox: {
    list: () => get<T.InboxItem[]>('/inbox'),
    unread: () => get<{ unread: number }>('/inbox/unread-count'),
    open: (id: string) => get<T.InboxDetail>(`/inbox/${encodeURIComponent(id)}`),
    remove: (id: string) => del(`/inbox/${encodeURIComponent(id)}`),
  },

  admin: {
    rules: () => get<T.PolicyRule[]>('/admin/policy-rules'), // GET /api/admin/policy-rules
    createRule: (b: T.PolicyRule) => post<T.PolicyRule>('/admin/policy-rules', b), // POST /api/admin/policy-rules
    updateRule: (id: string, b: T.PolicyRule) => put<T.PolicyRule>(`/admin/policy-rules/${encodeURIComponent(id)}`, b), // PUT /api/admin/policy-rules/:id
    deleteRule: (id: string) => del(`/admin/policy-rules/${encodeURIComponent(id)}`), // DELETE /api/admin/policy-rules/:id
    auditCsv: (q: T.AuditLogQuery) => download(`/admin/audit-logs${qs({ ...q, export_csv: true })}`), // 같은 주소, 기간 필수
    auditLogs: (q: T.AuditLogQuery) => get<T.Page<T.AuditLog>>(`/admin/audit-logs${qs(q)}`), // GET /api/admin/audit-logs
    shareRequests: async (status: 'pending' | 'done') => { // GET /api/share-requests (내가 결정할 것·한 것)
      const shares = await get<LiveShare[]>('/share-requests')
      return shares.filter((share) => (share.status === 'pending') === (status === 'pending')).map(shareOut)
    },
    decideShare: async (id: T.ShareRequest['id'], b: T.ShareDecisionRequest) => { // POST /api/share-requests/:id/decision
      return shareOut(await post<LiveShare>(`/share-requests/${id}/decision`, {
        approved: b.outcome === 'approved', comment: b.comment,
      }))
    },
    shareRequest: (id: T.ShareRequest['id']) => get<T.ShareRequestDetail>(`/share-requests/${id}`), // GET /api/share-requests/:id (제출본)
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
