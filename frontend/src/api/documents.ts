// 관리자 대시보드 · 전사 문서 관리 · 문서함 · 묶음집 화면이 쓰는 API.
//
// 서버 주소
//   GET    /api/admin/dashboard?days=  (export_csv=true 면 CSV)
//   GET    /api/knowledge/documents?q=&category=          → 내가 읽을 수 있는 사내 문서 (scope 포함)
//   GET    /api/documents?q=&kind=&limit=&offset=          → 에이전트가 만든 내 문서
//   GET    /api/documents/:id/download?format=pdf|docx, DELETE /api/documents/:id
//   GET·POST /api/documents/:id/form                      → 대화로 채우는 중인 회사 양식 (질문·확인·미리보기)
//   GET    /api/admin/knowledge/documents?scope=&q=&category=&status=&enabled=&before_id=&limit=  (화면 권한 admin_knowledge)
//   POST   /api/admin/knowledge/documents  (multipart: file, scope, security_grade, category, title?) → 202
//   GET    /api/admin/knowledge/documents/:id,  PATCH { enabled },  POST :id/retry,  POST :id/accept-partial
//   GET    /api/admin/knowledge/documents/:id/files/original|parsed
//   GET·POST /api/me/collections, PUT·DELETE /api/me/collections/:id → 묶음집
import { getChosenLang } from '@/lib/i18n'
import { apiUrl, http } from './client'
import { meApi, type Attachment } from './me'
import type { FormAnswer, FormFill } from './types'

// ── 타입 (서버 응답 그대로) ──

export type DocScope = 'company' | 'dept' | 'personal'
export type ParseStatus = 'processing' | 'ready' | 'partial' | 'failed' // doc_version.status

export interface AdminDashboard {
  from: string
  to: string
  enabled_users: number
  users_signed_in_during_period: number
  policy_decisions: Record<string, number>
  daily_workflow_runs: { date: string; by_status: Record<string, number> }[]
  daily_agent_runs: { date: string; by_status: { completed: number; failed: number } }[]
  executions: { completed: number; failed: number; previous_total: number; success_rate: number | null }
  pending_approvals: { execution: number; share: number; share_oldest_at: string | null } // share_oldest_at: 가장 오래 기다린 공유 요청
  daily_users: { date: string; users: number }[] // 날마다 에이전트·워크플로를 실행한 사람 수
  subagent_usage: { // 서브에이전트: 켜진 게시 에이전트(최신 버전)에 넣은 수 + 이 기간 에이전트 실행에서 맡긴 횟수
    published_agents: number
    agents_with_subagents: number
    agent_runs: number
    runs_with_subagents: number
    items: { name: string; label: string; agents: number; uses: number }[] // 맡긴 횟수 많은 순
  }
  dept_usage: { dept_name: string | null; members: number; users: number; runs: number }[] // 부서마다 활성 구성원 수 · 이 기간에 쓴 사람 · 실행 수 (안 쓴 부서 포함), 실행 많은 순
}

// GET /api/admin/knowledge/documents 한 줄 (routers/knowledge.py _document_out)
export interface ManagedDoc {
  id: number
  title: string
  category: string
  scope: DocScope
  security_grade: number
  owner_dept: string
  enabled: boolean
  delete_requested?: boolean
  version: number
  file_name: string
  registered_at: string
  status: ParseStatus | string
  hidden_passages: number // 지시문 검사에 걸려 검색·답에 쓰지 않는 조각 수
  parsing: {
    status: string
    attempts: number
    pages: number | null
    missing_pages: number[]
    error: string | null
    finished_at: string | null
  } | null
}
// 이 문서를 지식으로 고른 에이전트·템플릿 (지우기 전에 보여 준다)
export interface DocUsage {
  agents: { id: number; name: string; scope: DocScope; owner: { id: number; name: string; is_active: boolean } }[]
  templates: { id: number; name: string }[]
}
export interface ManagedDocPage {
  items: ManagedDoc[]; next_before_id: number | null; total_count?: number
  counts: { category: string; enabled: boolean; status: string; count: number }[] // 분류·상태 조건과 쪽에 상관없이 센 개수
}
export interface ManagedDocQuery { q?: string; category?: string; status?: string; enabled?: boolean; before_id?: number; limit?: number }

export interface DocUpload { file: File; title?: string; category: string; security_grade: number; department_id?: number }

// 문서함 한 줄. generated = 에이전트가 만든 내 문서, knowledge = 사내 문서
export type LibraryScope = 'mine' | 'dept' | 'company'
export interface LibraryItem {
  key: string // `${source}:${id}` — 묶음집이 이 값으로 문서를 가리킨다 (백엔드 services/bundles.py 의 '데이터 묶음'과는 다른 것)
  source: 'generated' | 'knowledge' | 'upload'
  id: string | number
  title: string
  scope: LibraryScope | null // null = 개인 문서
  kind: string
  owner: string | null
  updated_at: string
  has_customer_info?: boolean
  file?: boolean // 에이전트가 만든 파일(엑셀 등): PDF 로 바꾸지 않고 받은 그대로 내려받는다
  upload?: Attachment
}

export interface DocCollection { id: string; name: string; description: string | null; item_keys: string[]; updated_at: string }
export type CollectionSave = Pick<DocCollection, 'name' | 'description' | 'item_keys'>

type KnowledgeRow = { id: number; title: string; category: string; security_grade: number; owner_dept: string; updated_at: string; scope: DocScope; owner_name?: string | null }
type GeneratedRow = { document_id: string; kind: string; title: string; created_at: string; has_customer_info: boolean }
// 에이전트가 만든 문서의 종류 (백엔드 output_file.kind) → 화면 이름
const GENERATED_KIND: Record<string, string> = { form: '업무서식', market_report: '시장 리포트', document: '만든 문서', file: '만든 파일' }
const LIBRARY_SCOPE: Record<DocScope, LibraryScope | null> = { company: 'company', dept: 'dept', personal: null }
const ADMIN_DOCS = '/admin/knowledge/documents'

// 사내 문서 올리기: 관리자는 전사(관리자 주소), 부서장은 자기 부서(직원 주소). 서버가 역할과 범위를 다시 검사한다 (routers/knowledge.py)
function uploadDoc(path: string, scope: 'company' | 'dept', b: DocUpload) {
  const form = new FormData()
  form.append('file', b.file)
  form.append('scope', scope)
  form.append('security_grade', String(b.security_grade))
  form.append('category', b.category)
  if (b.title?.trim()) form.append('title', b.title.trim())
  if (b.department_id) form.append('department_id', String(b.department_id))
  return http.post<{ id: number; title: string; status: string }>(path, form)
}

export const documentsApi = {
  categories: () => http.get<{ categories: string[] }>('/document-library/categories'), // 올릴 때 고를 분류 (app.yaml doc_categories)
  deptDocs: {
    departments: () => http.get<{ id: number; name: string }[]>('/dept-documents/departments'),
    list: (q = '') => http.get<ManagedDocPage>(`/dept-documents${http.qs({ q })}`),
    upload: (b: DocUpload) => uploadDoc('/dept-documents', 'dept', b),
    setEnabled: (id: number, enabled: boolean) => http.patch<ManagedDoc>(`/dept-documents/${id}`, { enabled }),
    retry: (id: number) => http.post<ManagedDoc>(`/dept-documents/${id}/retry`, {}),
    requestDelete: (id: number) => http.post<ManagedDoc>(`/dept-documents/${id}/delete-request`, {}),
    fileUrl: (id: number) => apiUrl(`/dept-documents/${id}/original`),
    libraryFileUrl: (id: number) => apiUrl(`/dept-documents/library/${id}/original`),
  },
  dashboard: (days: number) => http.get<AdminDashboard>(`/admin/dashboard${http.qs({ days })}`),
  dashboardCsvUrl: (days: number) => apiUrl(`/admin/dashboard${http.qs({ days, export_csv: true })}`),

  // 전사 문서 관리: 관리자 문서 API 에 scope=company 를 붙여 전사 문서만 받는다
  companyDocs: {
    list: (q: ManagedDocQuery) => http.get<ManagedDocPage>(`${ADMIN_DOCS}${http.qs({ scope: 'company', ...q })}`),
    get: (id: number) => http.get<ManagedDoc>(`${ADMIN_DOCS}/${id}`),
    upload: (b: DocUpload) => uploadDoc(ADMIN_DOCS, 'company', b),
    setEnabled: (id: number, enabled: boolean) => http.patch<ManagedDoc>(`${ADMIN_DOCS}/${id}`, { enabled }),
    retry: (id: number) => http.post<ManagedDoc>(`${ADMIN_DOCS}/${id}/retry`, {}),
    usage: (id: number) => http.get<DocUsage>(`${ADMIN_DOCS}/${id}/usage`),
    remove: (id: number) => http.del(`${ADMIN_DOCS}/${id}`),
    acceptPartial: (id: number) => http.post<ManagedDoc>(`${ADMIN_DOCS}/${id}/accept-partial`, {}),
    fileUrl: (id: number, kind: 'original' | 'parsed') => apiUrl(`${ADMIN_DOCS}/${id}/files/${kind}`),
  },
  departmentDeleteRequests: {
    list: () => http.get<{ items: ManagedDoc[] }>(`${ADMIN_DOCS}/delete-requests`),
    finalize: (id: number) => http.post<void>(`${ADMIN_DOCS}/${id}/finalize-delete`, {}),
  },

  // 문서함: 내 문서(/api/documents) + documents 화면 권한으로 읽는 사내 문서
  library: {
    list: async (q: string): Promise<{ items: LibraryItem[] }> => {
      const [mine, shared, uploads] = await Promise.all([
        http.get<{ items: GeneratedRow[] }>(`/documents${http.qs({ q, limit: 100 })}`),
        http.get<KnowledgeRow[]>(`/document-library/knowledge${http.qs({ q })}`),
        meApi.documentUploads.list(q),
      ])
      const visible = shared.filter((d) => d.scope !== 'personal')
      // 개인 문서 중 내가 올린 것이 아니면 나에게 공유된 것이다 (서버 knowledge_docs: 내 문서 + 공유받은 것, 내 채팅 첨부는 빠짐)
      const myUploads = new Set(uploads.map((d) => d.id))
      const sharedToMe = shared.filter((d) => d.scope === 'personal' && !myUploads.has(d.id))
      return {
        items: [
          ...uploads.map((d): LibraryItem => ({ key: `upload:${d.id}`, source: 'upload', id: d.id, title: d.filename,
            scope: 'mine', kind: '올린 문서', owner: null, updated_at: d.uploaded_at, upload: d })),
          ...mine.items.map((d): LibraryItem => ({ key: `generated:${d.document_id}`, source: 'generated', id: d.document_id, title: d.title,
            scope: 'mine', kind: GENERATED_KIND[d.kind] ?? d.kind, owner: null, updated_at: d.created_at, has_customer_info: d.has_customer_info,
            file: d.kind === 'file' })),
          ...sharedToMe.map((d): LibraryItem => ({ key: `knowledge:${d.id}`, source: 'knowledge', id: d.id, title: d.title,
            scope: 'mine', kind: '공유받은 문서', owner: d.owner_name ?? d.owner_dept, updated_at: d.updated_at })),
          ...visible.map((d): LibraryItem => ({ key: `knowledge:${d.id}`, source: 'knowledge', id: d.id, title: d.title,
            scope: LIBRARY_SCOPE[d.scope], kind: d.category, owner: d.owner_dept, updated_at: d.updated_at })),
        ],
      }
    },
    downloadUrl: (documentId: string, format: 'pdf' | 'docx') => apiUrl(`/documents/${documentId}/download${http.qs({ format })}`),
    remove: (documentId: string) => http.del(`/documents/${documentId}`),
    form: (documentId: string) => http.get<FormFill>(`/documents/${documentId}/form`),
    answerForm: (documentId: string, b: FormAnswer) => http.post<FormFill>(`/documents/${documentId}/form`, b),
  },

  collections: {
    list: () => http.get<DocCollection[]>('/me/collections'),
    create: (b: CollectionSave) => http.post<DocCollection>('/me/collections', b),
    update: (id: string, b: CollectionSave) => http.put<DocCollection>(`/me/collections/${encodeURIComponent(id)}`, b),
    remove: (id: string) => http.del(`/me/collections/${encodeURIComponent(id)}`),
  },
}

export const LIBRARY_SCOPE_LABEL: Record<LibraryScope, string> = { mine: '내 문서', dept: '부서', company: '전사' }
// 문서함·묶음집·에이전트 지식 창이 같이 쓰는 범위 칸 (문서가 없어도 늘 보인다)
export const LIBRARY_SCOPES: LibraryScope[] = ['mine', 'dept', 'company']
export const formatDate = (iso: string | null | undefined) => {
  const en = getChosenLang() === 'en'
  return iso ? new Date(iso).toLocaleDateString(en ? 'en-US' : 'ko-KR', { year: 'numeric', month: en ? 'short' : 'numeric', day: 'numeric' }) : '-'
}
