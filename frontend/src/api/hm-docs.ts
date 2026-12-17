// [hm] 관리자 대시보드 · 전사 문서 관리 · 내 문서함 화면이 쓰는 API.
// 팀 공용 client.ts·types.ts 를 건드리지 않으려고 이 파일 하나에 타입과 함수를 같이 둔다. 합칠 때 그쪽으로 옮겨도 된다.
//
// 서버 주소
//   GET    /api/admin/dashboard?days=  (export_csv=true 면 CSV)
//   GET    /api/knowledge/documents?q=&category=          → 내가 읽을 수 있는 사내 문서 (scope 포함)
//   GET    /api/documents?q=&kind=&limit=&offset=          → 에이전트가 만든 내 문서
//   GET    /api/documents/:id/download?format=pdf|docx, DELETE /api/documents/:id
//   GET    /api/admin/knowledge/documents?scope=&q=&category=&status=&enabled=&before_id=&limit=  (화면 권한 admin_knowledge)
//   POST   /api/admin/knowledge/documents  (multipart: file, scope, security_grade, category, title?, domain?) → 202
//   GET    /api/admin/knowledge/documents/:id,  PATCH { enabled },  POST :id/retry,  POST :id/accept-partial
//   GET    /api/admin/knowledge/documents/:id/files/original|parsed
//   GET·POST /api/me/collections, PUT·DELETE /api/me/collections/:id → 묶음집 (서버에 아직 없음)
//
// 묶음집처럼 서버에 아직 없는 주소(404·405)는 ready=false 로 돌려준다. 화면은 그 안내를 띄운다.
import { getChosenLang } from '@/lib/i18n'
import { apiUrl, ApiRequestError } from './client'
import { userApi, type Attachment } from './user-extra'

// ── 타입 (서버 응답 그대로) ──

export type DocScope = 'company' | 'dept' | 'job' | 'personal'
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
  pending_approvals: { execution: number; share: number; oldest_at: string | null }
}

// GET /api/admin/knowledge/documents 한 줄 (routers/knowledge.py _document_out)
export interface ManagedDoc {
  id: number
  title: string
  category: string
  scope: DocScope
  domain: string | null
  security_grade: number
  owner_dept: string
  enabled: boolean
  version: number
  file_name: string
  registered_at: string
  status: ParseStatus | string
  parsing: {
    status: string
    attempts: number
    pages: number | null
    missing_pages: number[]
    error: string | null
    finished_at: string | null
  } | null
}
export interface ManagedDocPage { items: ManagedDoc[]; next_before_id: number | null }
export interface ManagedDocQuery { q?: string; category?: string; status?: string; enabled?: boolean; before_id?: number; limit?: number }

export interface DocUpload { file: File; title?: string; category: string; security_grade: number; domain?: string }

// 내 문서함 한 줄. generated = 에이전트가 만든 내 문서, knowledge = 사내 문서
export type LibraryScope = 'mine' | 'dept' | 'job' | 'company'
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
  upload?: Attachment
}

export interface DocCollection { id: string; name: string; description: string | null; item_keys: string[]; updated_at: string }
export type CollectionSave = Pick<DocCollection, 'name' | 'description' | 'item_keys'>

export type Maybe<R> = { ready: true; data: R } | { ready: false; data: R; reason: string }

// ── 요청 ──

async function req<R>(method: string, path: string, body?: unknown): Promise<R> {
  const form = body instanceof FormData
  const res = await fetch(apiUrl(path), {
    method,
    headers: body === undefined || form ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : form ? body : JSON.stringify(body),
    credentials: 'include',
  })
  if (!res.ok) {
    const err = (await res.json().catch(() => null)) as { detail?: unknown } | null
    throw new ApiRequestError(res.status, typeof err?.detail === 'string' ? err.detail : res.statusText)
  }
  return res.status === 204 ? (undefined as R) : res.json()
}

function qs(params: Record<string, string | number | boolean | undefined>) {
  const entries = Object.entries(params).filter(([, v]) => v !== undefined && v !== '')
  return entries.length ? `?${new URLSearchParams(entries.map(([k, v]) => [k, String(v)]))}` : ''
}

const missing = (e: unknown) => e instanceof ApiRequestError && (e.status === 404 || e.status === 405)

async function maybe<R>(call: () => Promise<R>, empty: R, reason: string): Promise<Maybe<R>> {
  try {
    return { ready: true, data: await call() }
  } catch (e) {
    if (!missing(e)) throw e
    return { ready: false, data: empty, reason }
  }
}

type KnowledgeRow = { id: number; title: string; category: string; security_grade: number; owner_dept: string; updated_at: string; scope: DocScope }
type GeneratedRow = { document_id: string; kind: string; title: string; created_at: string; has_customer_info: boolean }
const LIBRARY_SCOPE: Record<DocScope, LibraryScope | null> = { company: 'company', dept: 'dept', job: 'job', personal: null }
const ADMIN_DOCS = '/admin/knowledge/documents'

export const hmApi = {
  dashboard: (days: number) => req<AdminDashboard>('GET', `/admin/dashboard${qs({ days })}`),
  dashboardCsvUrl: (days: number) => apiUrl(`/admin/dashboard${qs({ days, export_csv: true })}`),

  // 전사 문서 관리: 관리자 문서 API 에 scope=company 를 붙여 전사 문서만 받는다
  companyDocs: {
    list: (q: ManagedDocQuery) => req<ManagedDocPage>('GET', `${ADMIN_DOCS}${qs({ scope: 'company', ...q })}`),
    get: (id: number) => req<ManagedDoc>('GET', `${ADMIN_DOCS}/${id}`),
    upload: (b: DocUpload) => {
      const form = new FormData()
      form.append('file', b.file)
      form.append('scope', 'company')
      form.append('security_grade', String(b.security_grade))
      form.append('category', b.category)
      if (b.title?.trim()) form.append('title', b.title.trim())
      if (b.domain) form.append('domain', b.domain)
      return req<{ id: number; title: string; status: string }>('POST', ADMIN_DOCS, form)
    },
    setEnabled: (id: number, enabled: boolean) => req<ManagedDoc>('PATCH', `${ADMIN_DOCS}/${id}`, { enabled }),
    retry: (id: number) => req<ManagedDoc>('POST', `${ADMIN_DOCS}/${id}/retry`, {}),
    acceptPartial: (id: number) => req<ManagedDoc>('POST', `${ADMIN_DOCS}/${id}/accept-partial`, {}),
    fileUrl: (id: number, kind: 'original' | 'parsed') => apiUrl(`${ADMIN_DOCS}/${id}/files/${kind}`),
  },

  // 내 문서함: 내 문서(/api/documents) + 읽을 수 있는 사내 문서(/api/knowledge/documents)를 합친다
  library: {
    list: async (q: string): Promise<{ items: LibraryItem[] }> => {
      const [mine, shared, uploads] = await Promise.all([
        req<{ items: GeneratedRow[] }>('GET', `/documents${qs({ q, limit: 100 })}`),
        req<KnowledgeRow[]>('GET', `/knowledge/documents${qs({ q })}`),
        userApi.documentUploads.list(q),
      ])
      const visible = shared.filter((d) => d.scope !== 'personal')
      return {
        items: [
          ...uploads.map((d): LibraryItem => ({ key: `upload:${d.id}`, source: 'upload', id: d.id, title: d.filename,
            scope: 'mine', kind: '올린 문서', owner: null, updated_at: d.uploaded_at, upload: d })),
          ...mine.items.map((d): LibraryItem => ({ key: `generated:${d.document_id}`, source: 'generated', id: d.document_id, title: d.title,
            scope: 'mine', kind: d.kind, owner: null, updated_at: d.created_at, has_customer_info: d.has_customer_info })),
          ...visible.map((d): LibraryItem => ({ key: `knowledge:${d.id}`, source: 'knowledge', id: d.id, title: d.title,
            scope: LIBRARY_SCOPE[d.scope], kind: d.category, owner: d.owner_dept, updated_at: d.updated_at })),
        ],
      }
    },
    downloadUrl: (documentId: string, format: 'pdf' | 'docx') => apiUrl(`/documents/${documentId}/download${qs({ format })}`),
    remove: (documentId: string) => req<void>('DELETE', `/documents/${documentId}`),
  },

  collections: {
    list: () => maybe(() => req<DocCollection[]>('GET', '/me/collections'), [], '묶음집 API(/api/me/collections)가 서버에 아직 없어요. 만들어지면 여기서 바로 쓸 수 있어요.'),
    create: (b: CollectionSave) => req<DocCollection>('POST', '/me/collections', b),
    update: (id: string, b: CollectionSave) => req<DocCollection>('PUT', `/me/collections/${encodeURIComponent(id)}`, b),
    remove: (id: string) => req<void>('DELETE', `/me/collections/${encodeURIComponent(id)}`),
  },
}

export const LIBRARY_SCOPE_LABEL: Record<LibraryScope, string> = { mine: '내 문서', dept: '부서', job: '직무', company: '전사' }
// 내 문서함·묶음집·에이전트 지식 창이 같이 쓰는 범위 칸: 내 문서·부서·전사는 늘, 직무는 그 문서가 있을 때만
export const libraryScopes = (has: (scope: LibraryScope) => boolean): LibraryScope[] =>
  ['mine', 'dept', ...(has('job') ? ['job' as const] : []), 'company']
export const formatDate = (iso: string | null | undefined) => {
  const en = getChosenLang() === 'en'
  return iso ? new Date(iso).toLocaleDateString(en ? 'en-US' : 'ko-KR', { year: 'numeric', month: en ? 'short' : 'numeric', day: 'numeric' }) : '-'
}
