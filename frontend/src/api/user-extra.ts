// 사용자 화면이 쓰는 API 중 client.ts 밖에 둔 것 (채팅 첨부 · 계정 연결 · 템플릿 미리 써 보기 · 내 에이전트를 템플릿으로).
// 모양은 백엔드 코드에서 확인한 그대로다:
//   routers/attachments.py + services/attachments.py(attachment_out), services/uploads.py(MAX_UPLOAD_BYTES·ALLOWED_EXTENSIONS·MAX_ATTACHMENTS)
//   routers/connections.py, routers/templates.py(preview_template · submit_agent_template)
import { ApiRequestError, apiUrl, http } from '@/api/client'
import type { AgentTemplate, ApiError, RunStarted } from '@/api/types'

// ── 채팅 첨부 ──
// POST /api/attachments (multipart file) → 202, 올리자마자 적재 워커가 읽기 시작한다.
// processing(읽는 중) | ready | partial(못 읽은 쪽이 있어 올린 사람 확인 대기) | failed
// 메시지에는 ready 인 것만 붙일 수 있다 (POST /chat/sessions/:id/messages 의 attachment_ids, 최대 5개).
export type AttachmentStatus = 'processing' | 'ready' | 'partial' | 'failed'

export interface Attachment {
  id: number
  filename: string
  owner_name: string
  mine: boolean
  status: AttachmentStatus
  pages: number | null
  missing_pages: number[]
  error: string | null
  uploaded_at: string
  expires_at: string | null
}

// 서버 제한 (services/uploads.py). 서버가 다시 검사하므로 여기 값은 미리 알려 주는 용도다.
export const ATTACHMENT_LIMIT = {
  maxBytes: 20 * 1024 * 1024,
  maxPerMessage: 5,
  extensions: ['.hwp', '.hwpx', '.pdf', '.docx', '.xlsx', '.pptx', '.html', '.htm', '.eml', '.csv', '.tsv', '.md', '.markdown',
    '.png', '.jpg', '.jpeg', '.tif', '.tiff', '.gif', '.bmp'],
}

// 대화 기록(GET /chat/sessions/:id/messages)의 사용자 메시지에 붙어 오는 첨부 (services/live_runs.py)
export type MessageAttachment = { file_id: string; filename: string }

async function upload(file: File, endpoint: '/attachments' | '/document-uploads' = '/attachments'): Promise<Attachment> {
  const form = new FormData()
  form.append('file', file)
  const res = await fetch(apiUrl(endpoint), { method: 'POST', body: form, credentials: 'include' })
  if (!res.ok) {
    const err = (await res.json().catch(() => null)) as ApiError | null
    throw new ApiRequestError(res.status, err?.detail ?? res.statusText)
  }
  return res.json()
}

// ── 계정 연결 ──
// GET /api/connections → [{ provider: 'gmail'|'drive', status }]
// status: connected | disconnected | simulated(시연용 가짜 계정) | unconfigured(서버에 MCP 설정 없음) | unknown | unreachable
// POST /api/connections/:provider/connect → { url } (조직 계정 연결 포털). 포털이 없으면 503 과 이유 문장.
export type ConnectionProvider = 'gmail' | 'drive'
export type ConnectionStatus = 'connected' | 'disconnected' | 'simulated' | 'unconfigured' | 'unknown' | 'unreachable'
export interface Connection { provider: ConnectionProvider; status: ConnectionStatus }

export const userApi = {
  documentUploads: {
    list: (q: string) => http.get<Attachment[]>(`/document-uploads?${new URLSearchParams({ q })}`),
    upload: (file: File) => upload(file, '/document-uploads'),
    downloadUrl: (id: number) => apiUrl(`/document-uploads/${id}/download`),
    remove: (id: number) => http.del(`/document-uploads/${id}`),
    acceptPartial: (id: number) => http.post<Attachment>(`/document-uploads/${id}/accept-partial`),
  },
  attachments: {
    list: () => http.get<Attachment[]>('/attachments'), // GET /api/attachments (내 것 + 공유받은 ready 것, 최근 200개)
    get: (id: number) => http.get<Attachment>(`/attachments/${id}`),
    upload: (file: File) => upload(file),
    acceptPartial: (id: number) => http.post<Attachment>(`/attachments/${id}/accept-partial`), // 못 읽은 쪽은 빼고 쓰기
    remove: (id: number) => http.del(`/attachments/${id}`),
  },
  connections: {
    list: () => http.get<Connection[]>('/connections'),
    connect: (provider: ConnectionProvider) => http.post<{ url: string }>(`/connections/${provider}/connect`),
  },
  templates: {
    // POST /api/templates/:id/preview { message } → 202 { thread_id }. 진행은 /threads/:id/events 로 (빌더 시험 대화와 같음)
    preview: (id: number, message: string) => http.post<RunStarted>(`/templates/${id}/preview`, { message }),
    // POST /api/agents/:id/template → 201 템플릿 (꺼진 상태로 만들어져 관리자가 켜야 목록에 나온다)
    // 내가 만든 active 에이전트만, 배포한 판이 있어야 한다 (없으면 409)
    fromAgent: (agentId: number) => http.post<AgentTemplate>(`/agents/${agentId}/template`),
  },
}
