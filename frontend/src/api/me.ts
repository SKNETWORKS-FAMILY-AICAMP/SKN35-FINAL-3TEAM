// 사용자 화면이 쓰는 API 중 client.ts 밖에 둔 것 (채팅 첨부 · 계정 연결 · 템플릿 미리 써 보기 · 내 에이전트를 템플릿으로).
// 모양은 백엔드 코드에서 확인한 그대로다:
//   routers/attachments.py + services/attachments.py(attachment_out), services/uploads.py(MAX_UPLOAD_BYTES·ALLOWED_EXTENSIONS·MAX_ATTACHMENTS)
//   routers/connections.py, routers/templates.py(preview_template · submit_agent_template)
import { apiUrl, http } from '@/api/client'
import type { AgentTemplate, RunStarted } from '@/api/types'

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
  extensions: ['.hwp', '.hwpx', '.pdf', '.docx', '.xlsx', '.pptx', '.html', '.htm', '.eml', '.csv', '.tsv', '.txt', '.md', '.markdown',
    '.png', '.jpg', '.jpeg', '.tif', '.tiff', '.gif', '.bmp'],
}

// 대화 기록(GET /chat/sessions/:id/messages)의 사용자 메시지에 붙어 오는 첨부 (services/live_runs.py)
export type MessageAttachment = { file_id: string; filename: string }

function upload(file: File, endpoint: '/attachments' | '/document-uploads' = '/attachments'): Promise<Attachment> {
  const form = new FormData()
  form.append('file', file)
  return http.post<Attachment>(endpoint, form)
}

// ── 계정 연결 ──
// GET /api/connections → [{ provider: 'gmail'|'drive', status }]
// status: connected | disconnected | unconfigured(서버에 MCP 설정 없음) | unknown | unreachable
// POST /api/connections/:provider/connect → { url } (조직 계정 연결 포털). 포털이 없으면 503 과 이유 문장.
export type ConnectionProvider = 'gmail' | 'drive'
export type ConnectionStatus = 'connected' | 'disconnected' | 'unconfigured' | 'unknown' | 'unreachable'
export interface Connection { provider: ConnectionProvider; status: ConnectionStatus }

// ── 개인 문서 공유 (routers/attachments.py) ──
// 공유하면 바로 열리지 않고 적재 워커가 문서 등급을 판단한 뒤 받는 쪽 보안등급이 되면 열린다 (pending → active | denied).
// GET  /api/attachments/shares?attachment_id=  → 내가 연 공유 + (부서장이면) 우리 부서 사람이 연 공유
// GET  /api/attachments/share-targets?q=       → 공유할 사람·부서 찾기
// POST /api/attachments/:id/shares {user_id | dept_id},  POST /api/attachments/shares/:id/revoke {reason?}
export type DocShareStatus = 'pending' | 'active' | 'denied' | 'revoked' | 'expired'
export interface DocShare {
  id: number
  attachment_id: number
  title: string
  requested_by: string
  target: { type: 'user' | 'dept'; id: number; name: string | null }
  status: DocShareStatus
  ai_grade: number | null
  has_customer_info: boolean | null
  reason: string | null
  created_at: string
  denied_because: string | null
  decided_at: string | null
  revoked_by: string | null
  revoked_at: string | null
  revoke_reason: string | null
}
export interface ShareTargets { users: { id: number; name: string; dept_name: string }[]; depts: { id: number; name: string }[] }
export type ShareTarget = { user_id: number } | { dept_id: number }

export const meApi = {
  docShares: {
    list: (attachmentId?: number) => http.get<DocShare[]>(`/attachments/shares${http.qs({ attachment_id: attachmentId })}`),
    targets: (q: string) => http.get<ShareTargets>(`/attachments/share-targets${http.qs({ q })}`),
    share: (attachmentId: number, target: ShareTarget) => http.post<{ id: number; status: DocShareStatus }>(`/attachments/${attachmentId}/shares`, target),
    revoke: (shareId: number, reason?: string) => http.post<void>(`/attachments/shares/${shareId}/revoke`, { reason: reason || undefined }),
  },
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
