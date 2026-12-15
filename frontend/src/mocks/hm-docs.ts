// [hm] 목 서버: 관리자 대시보드 · 전사 문서 관리 · 내 문서함 (VITE_USE_MOCK=true 일 때만).
// 화면이 도는지 보는 시험용이라 항목은 한두 개만 둔다. 팀 목(handlers.ts)이 이미 답하는 주소는 건드리지 않는다 (browser.ts 에서 팀 목 뒤에 붙임).
import { http, HttpResponse } from 'msw'
import { apiUrl } from '@/api/client'
import type { AdminDashboard, DocCollection, ManagedDoc } from '@/api/hm-docs'

const u = (p: string) => apiUrl(p)
const now = () => new Date().toISOString()
const fail = (status: number, detail: string) => HttpResponse.json({ detail }, { status })
const ADMIN_DOCS = '/admin/knowledge/documents'

// 시험용 전사 문서 2개: 정상 1, 일부만 읽힘 1
const docs: ManagedDoc[] = [
  { id: 1, title: '시험 문서 A', category: '내규', scope: 'company', domain: null, security_grade: 1, owner_dept: '시험부서', enabled: true,
    version: 1, file_name: 'test-a.pdf', registered_at: now(), status: 'ready',
    parsing: { status: 'done', attempts: 1, pages: 3, missing_pages: [], error: null, finished_at: now() } },
  { id: 2, title: '시험 문서 B', category: '매뉴얼', scope: 'company', domain: null, security_grade: 1, owner_dept: '시험부서', enabled: true,
    version: 1, file_name: 'test-b.pdf', registered_at: now(), status: 'partial',
    parsing: { status: 'done', attempts: 1, pages: 4, missing_pages: [3], error: null, finished_at: now() } },
]
const generated = [{ document_id: 'test0001', kind: 'form', title: '시험 생성 문서', created_at: now(), has_customer_info: false }]
const collections: DocCollection[] = [{ id: 'test', name: '시험 묶음집', description: null, item_keys: ['knowledge:503', 'generated:test0001'], updated_at: now() }]

// 처리 중 문서는 잠시 뒤 끝난 것으로 바꾼다 (상태 갱신을 시험하려고)
const finishLater = (d: ManagedDoc) => setTimeout(() => {
  if (d.status !== 'processing') return
  d.status = 'ready'
  d.parsing = { status: 'done', attempts: d.parsing?.attempts ?? 1, pages: d.parsing?.pages ?? 1, missing_pages: [], error: null, finished_at: now() }
}, 5000)

function dashboard(days: number): AdminDashboard {
  const dates = Array.from({ length: days }, (_, i) => new Date(Date.now() - (days - 1 - i) * 86_400_000).toISOString().slice(0, 10))
  const last = days - 1 // 오늘만 시험 실행 2건 (에이전트 완료 1, 워크플로 실패 1)
  return {
    from: dates[0], to: dates[last], enabled_users: 1, users_signed_in_during_period: 1, policy_decisions: { allow: 1 },
    daily_agent_runs: dates.map((date, i) => ({ date, by_status: { completed: i === last ? 1 : 0, failed: 0 } })),
    daily_workflow_runs: dates.map((date, i) => ({ date, by_status: (i === last ? { failed: 1 } : {}) as Record<string, number> })),
    executions: { completed: 1, failed: 1, previous_total: 0, success_rate: 0.5 },
    pending_approvals: { execution: 0, share: 0, oldest_at: null },
  }
}

const findDoc = (id: unknown) => docs.find((d) => d.id === Number(id))

export const hmHandlers = [
  http.get(u('/admin/dashboard'), ({ request }) => {
    const p = new URL(request.url).searchParams
    const d = dashboard(Math.min(31, Math.max(1, Number(p.get('days') ?? 7))))
    if (p.get('export_csv') !== 'true') return HttpResponse.json(d)
    const rows = d.daily_agent_runs.map((a, i) => [a.date, a.by_status.completed, a.by_status.failed,
      d.daily_workflow_runs[i].by_status.completed ?? 0, d.daily_workflow_runs[i].by_status.failed ?? 0].join(','))
    return new HttpResponse(`﻿date,agent_completed,agent_failed,workflow_completed,workflow_failed\n${rows.join('\n')}\n`,
      { headers: { 'Content-Type': 'text/csv', 'Content-Disposition': 'attachment; filename="usage-report.csv"' } })
  }),

  http.get(u(ADMIN_DOCS), ({ request }) => {
    const p = new URL(request.url).searchParams
    const q = (p.get('q') ?? '').trim()
    const rows = docs.filter((d) => (!p.get('scope') || d.scope === p.get('scope')) && (!p.get('status') || d.status === p.get('status'))
      && (!p.get('category') || d.category === p.get('category')) && (!q || d.title.includes(q) || d.file_name.includes(q)))
    return HttpResponse.json({ items: [...rows].sort((a, b) => b.id - a.id), next_before_id: null })
  }),
  http.get(u(`${ADMIN_DOCS}/:id`), ({ params }) => {
    const d = findDoc(params.id)
    return d ? HttpResponse.json(d) : fail(404, '관리할 사내 문서를 찾을 수 없습니다.')
  }),
  http.patch(u(`${ADMIN_DOCS}/:id`), async ({ params, request }) => {
    const d = findDoc(params.id)
    if (!d) return fail(404, '관리할 사내 문서를 찾을 수 없습니다.')
    d.enabled = Boolean(((await request.json()) as { enabled: boolean }).enabled)
    return HttpResponse.json(d)
  }),
  http.post(u(`${ADMIN_DOCS}/:id/retry`), ({ params }) => {
    const d = findDoc(params.id)
    if (!d) return fail(404, '관리할 사내 문서를 찾을 수 없습니다.')
    if (d.status !== 'failed' && d.status !== 'partial') return fail(409, '파싱 실패 또는 부분 완료 문서만 다시 처리할 수 있습니다.')
    d.status = 'processing'
    d.parsing = { status: 'queued', attempts: 0, pages: null, missing_pages: [], error: null, finished_at: null }
    finishLater(d)
    return HttpResponse.json(d, { status: 202 })
  }),
  http.post(u(`${ADMIN_DOCS}/:id/accept-partial`), ({ params }) => {
    const d = findDoc(params.id)
    if (!d) return fail(404, '관리할 사내 문서를 찾을 수 없습니다.')
    if (d.status !== 'partial') return fail(409, '부분 완료 문서만 승인할 수 있습니다.')
    d.status = 'ready'
    return HttpResponse.json(d)
  }),
  http.get(u(`${ADMIN_DOCS}/:id/files/:kind`), ({ params }) => {
    const d = findDoc(params.id)
    if (!d) return fail(404, '문서 파일을 찾을 수 없습니다.')
    return new HttpResponse(`목 파일: ${d.file_name} (${String(params.kind)})`, { headers: { 'Content-Type': 'text/plain; charset=utf-8' } })
  }),
  http.post(u(ADMIN_DOCS), async ({ request }) => {
    const form = await request.formData()
    const file = form.get('file')
    if (!(file instanceof File)) return fail(422, '파일을 골라 주세요.')
    const d: ManagedDoc = { id: Math.max(0, ...docs.map((x) => x.id)) + 1, title: String(form.get('title') || '') || file.name.replace(/\.[^.]+$/, ''),
      category: String(form.get('category')), scope: String(form.get('scope')) as ManagedDoc['scope'], domain: null, security_grade: Number(form.get('security_grade')),
      owner_dept: '시험부서', enabled: true, version: 1, file_name: file.name, registered_at: now(), status: 'processing',
      parsing: { status: 'queued', attempts: 0, pages: null, missing_pages: [], error: null, finished_at: null } }
    docs.push(d)
    finishLater(d)
    return HttpResponse.json({ id: d.id, title: d.title, status: 'processing' }, { status: 202 })
  }),

  http.get(u('/documents'), () => HttpResponse.json({ items: generated, total: generated.length, next_offset: null })),
  http.delete(u('/documents/:id'), ({ params }) => {
    const i = generated.findIndex((d) => d.document_id === params.id)
    if (i < 0) return fail(404, '문서를 찾을 수 없습니다.')
    generated.splice(i, 1)
    return new HttpResponse(null, { status: 204 })
  }),

  http.get(u('/me/collections'), () => HttpResponse.json(collections)),
  http.post(u('/me/collections'), async ({ request }) => {
    const b = (await request.json()) as Pick<DocCollection, 'name' | 'description' | 'item_keys'>
    if (!b.name?.trim()) return fail(422, '묶음집 이름을 적어 주세요.')
    const c: DocCollection = { id: `c${Date.now()}`, name: b.name.trim(), description: b.description, item_keys: [...new Set(b.item_keys)], updated_at: now() }
    collections.unshift(c)
    return HttpResponse.json(c, { status: 201 })
  }),
  http.put(u('/me/collections/:id'), async ({ params, request }) => {
    const c = collections.find((x) => x.id === params.id)
    if (!c) return fail(404, '묶음집을 찾을 수 없습니다.')
    const b = (await request.json()) as Pick<DocCollection, 'name' | 'description' | 'item_keys'>
    Object.assign(c, { name: b.name.trim() || c.name, description: b.description, item_keys: [...new Set(b.item_keys)], updated_at: now() })
    return HttpResponse.json(c)
  }),
  http.delete(u('/me/collections/:id'), ({ params }) => {
    const i = collections.findIndex((x) => x.id === params.id)
    if (i < 0) return fail(404, '묶음집을 찾을 수 없습니다.')
    collections.splice(i, 1)
    return new HttpResponse(null, { status: 204 })
  }),
]
