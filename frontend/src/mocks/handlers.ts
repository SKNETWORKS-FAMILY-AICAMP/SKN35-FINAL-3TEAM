// MSW 목 서버. api/client.ts 의 엔드포인트를 흉내 낸다 (VITE_USE_MOCK=true 일 때만 켜진다).
// 실행은 대본을 흘려보내는 식으로 흉내 낸다: 스트림 이벤트를 조금씩 보내고, 승인이 필요하면 멈췄다가 결정되면 이어 간다.
import { http, HttpResponse, sse } from 'msw'
import { apiUrl } from '@/api/client'
import type * as T from '@/api/types'
import * as db from './data'

const STEP_MS = 450 // 목 이벤트 사이 간격

const now = () => new Date().toISOString()
const uid = (p: string) => `${p}-${Math.random().toString(36).slice(2, 9)}`
const fail = (status: number, detail: string) => HttpResponse.json<T.ApiError>({ detail }, { status })
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

// ── 스레드 이벤트 버스 ──
const listeners = new Map<string, Set<(e: T.StreamEvent) => void>>()
const backlog = new Map<string, T.StreamEvent[]>() // 아직 아무도 안 듣는 스레드 이벤트

function emit(threadId: string, event: T.StreamEvent) {
  const set = listeners.get(threadId)
  if (set?.size) set.forEach((fn) => fn(event))
  else backlog.set(threadId, [...(backlog.get(threadId) ?? []), event])
}

// 승인이 결정되면 이어 갈 대본 (approval id → 결과별 이어 가기)
const continuations = new Map<number, (outcome: T.ApprovalOutcome) => void>()

function openApproval(a: Omit<T.Approval, 'id' | 'status' | 'created_at' | 'decided_at' | 'decided_by'>) {
  const approval: T.Approval = { ...a, id: Math.max(...db.approvals.map((x) => x.id)) + 1, status: 'pending', created_at: now(), decided_at: null, decided_by: null }
  db.approvals.unshift(approval)
  return approval
}

async function streamText(threadId: string, messageId: string, text: string) {
  for (const chunk of text.match(/.{1,12}/gs) ?? []) {
    emit(threadId, { type: 'message_delta', message_id: messageId, text: chunk })
    await sleep(60)
  }
}

// ── 대화 흉내 ──
async function playAgentRun(opts: {
  threadId: string
  agent: T.AgentDetail
  text: string
  source: T.Approval['source']
  onReply?: (msg: T.ChatMessage) => void
}) {
  const { threadId, agent, text, source } = opts
  const spec = agent.draft_spec
  const messageId = uid('m')
  const steps: T.RunStep[] = []
  const step = async (s: T.RunStep) => {
    const i = steps.findIndex((x) => x.id === s.id)
    if (i >= 0) steps[i] = s
    else steps.push(s)
    emit(threadId, { type: 'step', message_id: messageId, step: s })
    await sleep(STEP_MS)
  }
  const finish = async (reply: string) => {
    await streamText(threadId, messageId, reply)
    opts.onReply?.({ id: messageId, role: 'assistant', content: reply, steps, created_at: now() })
    emit(threadId, { type: 'run_finished', status: 'completed' })
  }

  emit(threadId, { type: 'run_started', thread_id: threadId })
  await sleep(STEP_MS)
  if (spec.middleware.some((m) => m.key === 'todo_list')) await step({ id: 'todo', kind: 'todo', label: '할 일 정리', status: 'done', detail: '1. 자료 찾기 2. 정리해서 답하기' })
  const sub = db.catalog.subagents.find((s) => spec.subagents.includes(s.id))
  if (sub) {
    await step({ id: 'sub', kind: 'subagent', label: sub.label, status: 'running' })
    await step({ id: 'sub', kind: 'subagent', label: sub.label, status: 'done' })
  }
  const readTool = db.catalog.tools.find((t) => spec.tools.includes(t.id) && t.effect === 'read')
  if (readTool) {
    await step({ id: 'read', kind: 'tool', label: readTool.display_name, status: 'running', detail: `"${text.slice(0, 20)}"` })
    await step({ id: 'read', kind: 'tool', label: readTool.display_name, status: 'done', detail: `"${text.slice(0, 20)}"` })
  }

  const actTool = db.catalog.tools.find((t) => spec.tools.includes(t.id) && t.needs_approval)
  const wantsAction = /보내|발송|등록|의뢰|작성/.test(text)
  if (!actTool || !wantsAction) {
    // 마크다운(제목·목록·표·굵게)이 화면에서 어떻게 보이는지 확인할 수 있게 섞어 둔다
    await finish([
      `### 정리했어요`,
      `"${text}" 에 대해 ${readTool ? `**${readTool.display_name}** 결과를 바탕으로` : ''} 정리했어요.`,
      '',
      '- 확인한 것: 관련 자료 2건',
      '- 다음 할 일: 담당자 확인',
      '',
      '| 항목 | 값 |',
      '| --- | ---: |',
      '| 대상 | 14건 |',
      '| 기한 | 2027-01-31 |',
      '',
      '> 백엔드가 붙으면 실제 답이 여기에 나와요.',
    ].join('\n'))
    return
  }

  await step({ id: 'act', kind: 'tool', label: actTool.display_name, status: 'waiting', detail: '승인 대기' })
  const approval = openApproval({
    kind: 'tool', thread_id: threadId, source, requester: db.me, approver: null, tool_name: actTool.id,
    title: `${actTool.display_name} — ${text.slice(0, 30)}`, payload: { request: text, tool: actTool.id },
    reason: `${actTool.effect === 'send' ? '발송' : '쓰기'} 툴은 승인 후 실행합니다.`,
  })
  emit(threadId, { type: 'approval_required', message_id: messageId, approval })
  emit(threadId, { type: 'run_finished', status: 'waiting' })
  continuations.set(approval.id, async (outcome) => {
    emit(threadId, { type: 'run_started', thread_id: threadId })
    if (outcome === 'approved') {
      await step({ id: 'act', kind: 'tool', label: actTool.display_name, status: 'running' })
      await step({ id: 'act', kind: 'tool', label: actTool.display_name, status: 'done' })
      await finish(`승인돼서 ${actTool.display_name}을(를) 실행했어요.`)
    } else {
      await step({ id: 'act', kind: 'tool', label: actTool.display_name, status: 'failed', detail: '거절됨' })
      await finish(`승인이 거절돼서 ${actTool.display_name}은(는) 실행하지 않았어요.`)
    }
  })
}

// ── 워크플로 실행 흉내 ──
function evalRule(rule: T.ConditionRule, values: Record<string, unknown>) {
  const v = values[rule.attr]
  const x = rule.value
  switch (rule.op) {
    case 'eq': return v == x
    case 'ne': return v != x
    case 'gt': return Number(v) > Number(x)
    case 'gte': return Number(v) >= Number(x)
    case 'lt': return Number(v) < Number(x)
    case 'lte': return Number(v) <= Number(x)
    case 'contains': return String(v ?? '').includes(String(x))
    case 'in': return String(x).split(',').map((s) => s.trim()).includes(String(v))
    case 'not_in': return !String(x).split(',').map((s) => s.trim()).includes(String(v))
  }
}

async function playWorkflow(threadId: string, wf: T.WorkflowDetail, inputs: Record<string, unknown>) {
  const g = wf.draft_graph
  const values: Record<string, unknown> = Object.fromEntries(Object.entries(inputs).map(([k, v]) => [`input.${k}`, v]))
  const targets = new Set(g.edges.map((e) => e.target))

  const runFrom = async (ids: string[]): Promise<void> => {
    for (const id of ids) {
      const node = g.nodes.find((n) => n.id === id)
      if (!node) continue
      emit(threadId, { type: 'node', node_id: id, status: 'running' })
      await sleep(STEP_MS * 2)
      const out = g.edges.filter((e) => e.source === id)
      if (node.type === 'agent') {
        const output = Object.fromEntries(node.data.outputs.map((f) => [f.key,
          f.type === 'number' ? 3 : f.type === 'boolean' ? true : f.type === 'file' ? `/runs/${threadId}/${f.key}.md` : `${node.data.label} 결과`]))
        Object.entries(output).forEach(([k, v]) => (values[`${id}.${k}`] = v))
        emit(threadId, { type: 'node', node_id: id, status: 'done', output })
        await runFrom(out.map((e) => e.target))
      } else if (node.type === 'condition') {
        const hits = node.data.rules.map((r) => evalRule(r, values))
        const ok = node.data.match === 'all' ? hits.every(Boolean) : hits.some(Boolean)
        emit(threadId, { type: 'node', node_id: id, status: 'done', output: { result: ok } })
        for (const e of out) if ((e.branch ?? 'true') !== String(ok)) emit(threadId, { type: 'node', node_id: e.target, status: 'skipped' })
        await runFrom(out.filter((e) => (e.branch ?? 'true') === String(ok)).map((e) => e.target))
      } else {
        const approver = db.users.find((u) => u.id === node.data.approver_user_id) ?? null
        const approval = openApproval({
          kind: 'workflow_step', thread_id: threadId, source: { type: 'workflow', name: wf.name }, requester: db.me, approver,
          tool_name: null, title: `${node.data.label} — ${wf.name}`,
          payload: { message: node.data.message.replace(/\{\{(.+?)\}\}/g, (_, k) => String(values[k.trim()] ?? '')) }, reason: null,
        })
        emit(threadId, { type: 'node', node_id: id, status: 'waiting' })
        emit(threadId, { type: 'approval_required', message_id: null, approval })
        emit(threadId, { type: 'run_finished', status: 'waiting' })
        continuations.set(approval.id, async (outcome) => {
          emit(threadId, { type: 'run_started', thread_id: threadId })
          emit(threadId, { type: 'node', node_id: id, status: outcome === 'approved' ? 'done' : 'failed' })
          if (outcome !== 'approved') return emit(threadId, { type: 'run_finished', status: 'cancelled' })
          try {
            await runFrom(out.map((e) => e.target))
            emit(threadId, { type: 'run_finished', status: 'completed' })
          } catch {
            /* 다음 승인 칸에서 다시 멈춤 */
          }
        })
        throw new Error('waiting') // 이 갈래는 승인 뒤에 이어 간다
      }
    }
  }

  emit(threadId, { type: 'run_started', thread_id: threadId })
  try {
    await runFrom(g.nodes.filter((n) => !targets.has(n.id)).map((n) => n.id))
    emit(threadId, { type: 'run_finished', status: 'completed' })
  } catch {
    /* 승인 대기로 멈춤 */
  }
}

// ── 자연어 흉내 ──
function mockDraftEdit(spec: T.AgentSpec, instruction: string): T.DraftEditResponse {
  const next: T.AgentSpec = structuredClone(spec)
  const changes: string[] = []
  const remove = /빼|제거|없애/.test(instruction)
  const fresh = !spec.system_prompt.trim() // 말로 설명해 새로 만드는 경우
  for (const t of db.catalog.tools) {
    if (!instruction.includes(t.display_name)) continue
    next.tools = remove ? next.tools.filter((x) => x !== t.id) : [...new Set([...next.tools, t.id])]
    changes.push(`툴 '${t.display_name}' ${remove ? '뺌' : '추가'}`)
  }
  for (const s of db.catalog.subagents) {
    const head = s.label.split(/[·\s]/)[0] // 새로 만들 때는 이름 첫 낱말로 느슨하게 맞춘다 (예: '시장 데이터' → '시장')
    if (!instruction.includes(fresh ? head : s.label)) continue
    next.subagents = remove ? next.subagents.filter((x) => x !== s.id) : [...new Set([...next.subagents, s.id])]
    changes.push(`서브에이전트 '${s.label}' ${remove ? '뺌' : '추가'}`)
  }
  for (const m of db.catalog.models) {
    if (instruction.includes(m.label.split(' ')[0])) { next.model_id = m.id; changes.push(`모델을 ${m.label}(으)로`) }
  }
  if (fresh) {
    next.system_prompt = `너는 은행 직원을 돕는 에이전트다.\n할 일: ${instruction.trim()}`
    next.middleware = [{ key: 'todo_list', params: {} }]
    changes.unshift('설명으로 지시문을 만듦')
  } else if (!changes.length) {
    next.system_prompt = `${next.system_prompt.trim()}\n- ${instruction.trim()}`.trim()
    changes.push('지시문에 한 줄 추가')
  }
  return { spec: next, summary: `목 응답: ${changes.join(', ')}` }
}

function mockWorkflowDraft(prompt: string): T.WorkflowDraftResponse {
  const usable = db.agents.filter((a) => a.latest_version_no)
  const picks = usable.filter((a) => prompt.includes(a.name.split(' ')[0])).slice(0, 2)
  const chosen = picks.length ? picks : usable.slice(0, 2)
  const nodes: T.WorkflowNode[] = chosen.map((a, i) => ({
    id: `n${i + 1}`, type: 'agent', position: { x: 60 + i * 560, y: 120 },
    data: { label: a.name, agent_id: a.id, version_no: a.latest_version_no!, task: i === 0 ? prompt : '{{n1.summary}} 를 이어받아 처리한다.',
      outputs: [{ key: 'summary', type: 'string', description: '결과 요약' }] },
  }))
  const edges: T.WorkflowEdge[] = []
  if (nodes.length === 2) {
    if (/승인|확인|검토/.test(prompt)) {
      nodes.push({ id: 'n3', type: 'approval', position: { x: 340, y: 120 }, data: { label: '진행 전 확인', approver_user_id: null, message: '{{n1.summary}}' } })
      edges.push({ id: 'e1', source: 'n1', target: 'n3' }, { id: 'e2', source: 'n3', target: 'n2' })
    } else edges.push({ id: 'e1', source: 'n1', target: 'n2' })
  }
  return { graph: { inputs: [], nodes, edges }, summary: `목 응답: 딥에이전트 ${nodes.filter((n) => n.type === 'agent').length}개${nodes.length > 2 ? '와 승인 칸' : ''}으로 초안을 만들었어요.` }
}

// ── 핸들러 ──
const u = (p: string) => apiUrl(p)
const findAgent = (id: unknown) => db.agents.find((a) => a.id === Number(id))
const findWorkflow = (id: unknown) => db.workflows.find((w) => w.id === id)
const summary = ({ draft_spec: _d, versions: _v, has_unpublished_changes: _h, ...rest }: T.AgentDetail): T.AgentSummary => rest
const canDecide = (a: T.Approval) => (a.approver ?? a.requester).id === db.me.id
// 템플릿이 쓸 수 있는 상태인지: 모델·도구·서브에이전트가 모두 카탈로그에 있어야 한다
const withReady = (t: T.AgentTemplate): T.AgentTemplate => ({
  ...t,
  ready: db.catalog.models.some((m) => m.id === t.spec.model_id)
    && t.spec.tools.every((id) => db.catalog.tools.some((x) => x.id === id))
    && t.spec.subagents.every((id) => db.catalog.subagents.some((x) => x.id === id)),
})

export const handlers = [
  http.get(u('/me'), () => HttpResponse.json(db.me)),
  http.get(u('/catalog'), () => HttpResponse.json(db.catalog)),
  http.get(u('/users'), ({ request }) => {
    const q = new URL(request.url).searchParams.get('q') ?? ''
    return HttpResponse.json(db.users.filter((x) => x.name.includes(q) || (x.dept_name ?? '').includes(q)))
  }),

  // 스트림
  sse(u('/threads/:threadId/events'), ({ client, params, request }) => {
    const threadId = String(params.threadId)
    const send = (e: T.StreamEvent) => client.send({ data: JSON.stringify(e) })
    const set = listeners.get(threadId) ?? new Set()
    listeners.set(threadId, set.add(send))
    backlog.get(threadId)?.forEach(send)
    backlog.delete(threadId)
    request.signal.addEventListener('abort', () => set.delete(send))
  }),

  // 딥에이전트
  http.get(u('/agents'), ({ request }) => {
    const view = new URL(request.url).searchParams.get('view')
    const list = view === 'mine' ? db.agents.filter((a) => a.owner.id === db.me.id) : db.agents.filter((a) => a.latest_version_no && a.status === 'active')
    return HttpResponse.json(list.map(summary))
  }),
  http.post(u('/agents'), async ({ request }) => {
    const b = (await request.json()) as T.CreateAgentRequest
    const from = b.from_agent_id ? findAgent(b.from_agent_id) : undefined
    if (b.from_agent_id && !from?.latest_version_no) return fail(404, '복사할 에이전트가 없거나 게시 전입니다.')
    const template = b.from_template_id ? db.templates.find((t) => t.id === b.from_template_id && t.enabled) : undefined
    if (b.from_template_id && !template) return fail(404, '템플릿이 없거나 꺼져 있습니다.')
    if (template && !withReady(template).ready) return fail(409, '아직 준비 중인 템플릿입니다.')
    const base = from?.draft_spec ?? template?.spec ?? b.draft_spec // 목에서는 최신 게시본 대신 초안을 복사
    const agent: T.AgentDetail = {
      id: Math.max(...db.agents.map((a) => a.id)) + 1, name: b.name, description: b.description ?? null, owner: db.me, scope: 'personal',
      status: 'active', latest_version_no: null, updated_at: now(), versions: [], has_unpublished_changes: true,
      draft_spec: base ? { ...structuredClone(base), name: b.name }
        : { name: b.name, system_prompt: '', model_id: db.catalog.default_model, tools: [], subagents: [], middleware: [] },
    }
    db.agents.unshift(agent)
    return HttpResponse.json(agent, { status: 201 })
  }),
  http.get(u('/agents/:id'), ({ params }) => {
    const a = findAgent(params.id)
    return a ? HttpResponse.json(a) : fail(404, '에이전트가 없습니다.')
  }),
  http.put(u('/agents/:id'), async ({ params, request }) => {
    const a = findAgent(params.id)
    if (!a) return fail(404, '에이전트가 없습니다.')
    const b = (await request.json()) as T.SaveAgentDraftRequest
    Object.assign(a, { name: b.name, description: b.description, draft_spec: b.draft_spec, updated_at: now(), has_unpublished_changes: true })
    return HttpResponse.json(a)
  }),
  http.get(u('/agents/:id/versions'), ({ params }) => HttpResponse.json(findAgent(params.id)?.versions ?? [])),
  http.post(u('/agents/:id/versions'), async ({ params, request }) => {
    const a = findAgent(params.id)
    if (!a) return fail(404, '에이전트가 없습니다.')
    if (!a.draft_spec.system_prompt.trim()) return fail(422, '지시문을 적어야 게시할 수 있습니다.')
    const b = (await request.json()) as T.PublishRequest
    const v: T.AgentVersionSummary = { version_no: (a.latest_version_no ?? 0) + 1, note: b.note || null, published_by: db.me, published_at: now() }
    a.versions.unshift(v)
    Object.assign(a, { latest_version_no: v.version_no, has_unpublished_changes: false })
    return HttpResponse.json(v, { status: 201 })
  }),
  http.post(u('/agents/draft-edit'), async ({ request }) => {
    const b = (await request.json()) as T.DraftEditRequest
    await sleep(STEP_MS * 2)
    return HttpResponse.json(mockDraftEdit(b.spec, b.instruction))
  }),
  http.post(u('/agents/:id/share-requests'), async ({ params, request }) => {
    const a = findAgent(params.id)
    if (!a) return fail(404, '에이전트가 없습니다.')
    if (!a.latest_version_no) return fail(422, '게시한 버전이 있어야 공유를 요청할 수 있습니다.')
    const b = (await request.json()) as T.ShareRequestCreate
    const r: T.ShareRequest = {
      id: Math.max(...db.shareRequests.map((x) => x.id)) + 1, agent: { id: a.id, name: a.name, latest_version_no: a.latest_version_no },
      requester: db.me, requested_scope: b.requested_scope, status: 'pending', comment: b.comment || null, requested_at: now(),
      decided_at: null, decided_by: null, decision_comment: null,
    }
    db.shareRequests.unshift(r)
    return HttpResponse.json(r, { status: 201 })
  }),
  http.post(u('/agents/:id/test-runs'), async ({ params, request }) => {
    const a = findAgent(params.id)
    if (!a) return fail(404, '에이전트가 없습니다.')
    const b = (await request.json()) as T.TestRunRequest
    const threadId = b.thread_id ?? uid('test')
    void playAgentRun({ threadId, agent: a, text: b.message, source: { type: 'test', name: `${a.name} 시험` } })
    return HttpResponse.json({ thread_id: threadId }, { status: 202 })
  }),

  // 채팅
  http.get(u('/chat/sessions'), () => HttpResponse.json([...db.chatSessions].sort((a, b) => b.updated_at.localeCompare(a.updated_at)))),
  http.post(u('/chat/sessions'), async ({ request }) => {
    const b = (await request.json()) as T.CreateChatSessionRequest
    const a = findAgent(b.agent_id)
    if (!a?.latest_version_no) return fail(422, '게시된 에이전트만 대화할 수 있습니다.')
    const s: T.ChatSession = { id: uid('s'), agent_id: a.id, agent_name: a.name, agent_version_no: a.latest_version_no, title: null, updated_at: now(), agent_removed: false }
    db.chatSessions.unshift(s)
    db.chatMessages[s.id] = []
    return HttpResponse.json(s, { status: 201 })
  }),
  http.get(u('/chat/sessions/:id/messages'), ({ params }) => HttpResponse.json(db.chatMessages[String(params.id)] ?? [])),
  http.post(u('/chat/sessions/:id/messages'), async ({ params, request }) => {
    const s = db.chatSessions.find((x) => x.id === params.id)
    const a = findAgent(s?.agent_id)
    if (!s || !a) return fail(404, '대화가 없습니다.')
    const b = (await request.json()) as T.SendMessageRequest
    const msgs = (db.chatMessages[s.id] ??= [])
    msgs.push({ id: uid('m'), role: 'user', content: b.text, created_at: now() })
    Object.assign(s, { title: s.title ?? b.text.slice(0, 30), updated_at: now() })
    void playAgentRun({ threadId: s.id, agent: a, text: b.text, source: { type: 'chat', name: s.title! }, onReply: (m) => msgs.push(m) })
    return HttpResponse.json({ thread_id: s.id }, { status: 202 })
  }),

  // 승인 대기함
  http.get(u('/approvals'), ({ request }) => {
    const p = new URL(request.url).searchParams
    const box = p.get('box') as T.ApprovalBox
    const pending = p.get('status') !== 'done'
    return HttpResponse.json(db.approvals.filter((a) =>
      (box === 'requested' ? a.requester.id === db.me.id : canDecide(a)) && (a.status === 'pending') === pending))
  }),
  http.get(u('/approvals/:id'), ({ params }) => {
    const a = db.approvals.find((x) => x.id === Number(params.id))
    return a ? HttpResponse.json(a) : fail(404, '승인 요청이 없습니다.')
  }),
  http.post(u('/approvals/:id/decision'), async ({ params, request }) => {
    const a = db.approvals.find((x) => x.id === Number(params.id))
    if (!a) return fail(404, '승인 요청이 없습니다.')
    if (!canDecide(a)) return fail(403, '이 승인을 결정할 권한이 없습니다.')
    if (a.status !== 'pending') return fail(409, '이미 결정된 승인입니다.')
    const b = (await request.json()) as T.ApprovalDecisionRequest
    Object.assign(a, { status: b.outcome, decided_at: now(), decided_by: db.me })
    const next = continuations.get(a.id)
    continuations.delete(a.id)
    if (next) setTimeout(() => next(b.outcome), STEP_MS)
    return HttpResponse.json({ approval: a, resumed: Boolean(next) })
  }),

  // 워크플로
  http.get(u('/workflows'), () => HttpResponse.json(db.workflows.map(({ draft_graph: _g, releases: _r, ...w }) => w))),
  http.post(u('/workflows'), async ({ request }) => {
    const { name } = (await request.json()) as { name: string }
    const w: T.WorkflowDetail = { id: uid('wf'), name, latest_release_no: null, updated_at: now(), releases: [], draft_graph: { inputs: [], nodes: [], edges: [] } }
    db.workflows.unshift(w)
    return HttpResponse.json(w, { status: 201 })
  }),
  http.get(u('/workflows/:id'), ({ params }) => {
    const w = findWorkflow(params.id)
    return w ? HttpResponse.json(w) : fail(404, '워크플로가 없습니다.')
  }),
  http.put(u('/workflows/:id'), async ({ params, request }) => {
    const w = findWorkflow(params.id)
    if (!w) return fail(404, '워크플로가 없습니다.')
    const b = (await request.json()) as T.SaveWorkflowDraftRequest
    Object.assign(w, { name: b.name, draft_graph: b.draft_graph, updated_at: now() })
    return HttpResponse.json(w)
  }),
  http.post(u('/workflows/:id/releases'), async ({ params, request }) => {
    const w = findWorkflow(params.id)
    if (!w) return fail(404, '워크플로가 없습니다.')
    if (!w.draft_graph.nodes.length) return fail(422, '칸이 하나도 없는 워크플로는 게시할 수 없습니다.')
    const b = (await request.json()) as T.PublishRequest
    const r: T.WorkflowReleaseSummary = { release_no: (w.latest_release_no ?? 0) + 1, note: b.note || null, published_by: db.me, published_at: now() }
    w.releases.unshift(r)
    w.latest_release_no = r.release_no
    return HttpResponse.json(r, { status: 201 })
  }),
  http.post(u('/workflows/draft-from-text'), async ({ request }) => {
    const b = (await request.json()) as T.WorkflowDraftRequest
    await sleep(STEP_MS * 2)
    return HttpResponse.json(mockWorkflowDraft(b.prompt))
  }),
  http.post(u('/workflows/:id/runs'), async ({ params, request }) => {
    const w = findWorkflow(params.id)
    if (!w) return fail(404, '워크플로가 없습니다.')
    if (!w.latest_release_no) return fail(422, '게시본이 있어야 실행할 수 있습니다.')
    const b = (await request.json()) as T.StartWorkflowRunRequest
    const threadId = uid('run')
    void playWorkflow(threadId, w, b.inputs)
    return HttpResponse.json({ thread_id: threadId }, { status: 202 })
  }),

  // 관리자
  http.get(u('/admin/policy-rules'), () => HttpResponse.json([...db.policyRules].sort((a, b) => a.priority - b.priority))),
  http.post(u('/admin/policy-rules'), async ({ request }) => {
    const r = (await request.json()) as T.PolicyRule
    if (db.policyRules.some((x) => x.policy_rule_id === r.policy_rule_id)) return fail(409, '같은 ID 의 규칙이 있습니다.')
    if (r.decision !== 'allow' && !r.reason) return fail(422, 'deny·ask 규칙은 사유가 필요합니다.')
    db.policyRules.push(r)
    return HttpResponse.json(r, { status: 201 })
  }),
  http.put(u('/admin/policy-rules/:id'), async ({ params, request }) => {
    const i = db.policyRules.findIndex((x) => x.policy_rule_id === params.id)
    if (i < 0) return fail(404, '규칙이 없습니다.')
    const r = (await request.json()) as T.PolicyRule
    if (r.decision !== 'allow' && !r.reason) return fail(422, 'deny·ask 규칙은 사유가 필요합니다.')
    db.policyRules[i] = r
    return HttpResponse.json(r)
  }),
  http.delete(u('/admin/policy-rules/:id'), ({ params }) => {
    const i = db.policyRules.findIndex((x) => x.policy_rule_id === params.id)
    if (i >= 0) db.policyRules.splice(i, 1)
    return new HttpResponse(null, { status: 204 })
  }),
  http.get(u('/admin/audit-logs'), ({ request }) => {
    const p = new URL(request.url).searchParams
    const limit = Number(p.get('limit') ?? 20)
    const start = Number(p.get('cursor') ?? 0)
    const rows = db.auditLogs.filter((l) =>
      (!p.get('user_id') || l.user.id === Number(p.get('user_id'))) &&
      (!p.get('tool_name') || l.tool_name === p.get('tool_name')) &&
      (!p.get('decision') || l.decision === p.get('decision')) &&
      (!p.get('from') || l.ts >= p.get('from')!) && (!p.get('to') || l.ts <= `${p.get('to')}T23:59:59`))
    const items = rows.slice(start, start + limit)
    return HttpResponse.json({ items, next_cursor: start + limit < rows.length ? String(start + limit) : null } satisfies T.Page<T.AuditLog>)
  }),
  http.get(u('/admin/share-requests'), ({ request }) => {
    const pending = new URL(request.url).searchParams.get('status') !== 'done'
    return HttpResponse.json(db.shareRequests.filter((r) => (r.status === 'pending') === pending))
  }),
  http.post(u('/admin/share-requests/:id/decision'), async ({ params, request }) => {
    const r = db.shareRequests.find((x) => x.id === Number(params.id))
    if (!r) return fail(404, '공유 요청이 없습니다.')
    if (r.status !== 'pending') return fail(409, '이미 처리한 요청입니다.')
    const b = (await request.json()) as T.ShareDecisionRequest
    Object.assign(r, { status: b.outcome, decided_at: now(), decided_by: db.me, decision_comment: b.comment || null })
    const a = findAgent(r.agent.id)
    if (a && b.outcome === 'approved') a.scope = r.requested_scope
    return HttpResponse.json(r)
  }),

  // 추천 템플릿
  http.get(u('/templates'), () => HttpResponse.json(db.templates.filter((t) => t.enabled).map(withReady))),
  http.get(u('/admin/templates'), () => HttpResponse.json(db.templates.map(withReady))),
  http.post(u('/admin/templates'), async ({ request }) => {
    const b = (await request.json()) as T.TemplateSaveRequest
    if (!b.name.trim()) return fail(422, '이름을 적어 주세요.')
    const t: T.AgentTemplate = { ...b, id: Math.max(0, ...db.templates.map((x) => x.id)) + 1, ready: true, updated_at: now(), updated_by: db.me }
    db.templates.unshift(t)
    return HttpResponse.json(withReady(t), { status: 201 })
  }),
  http.put(u('/admin/templates/:id'), async ({ params, request }) => {
    const t = db.templates.find((x) => x.id === Number(params.id))
    if (!t) return fail(404, '템플릿이 없습니다.')
    Object.assign(t, (await request.json()) as T.TemplateSaveRequest, { updated_at: now(), updated_by: db.me })
    return HttpResponse.json(withReady(t))
  }),
  http.delete(u('/admin/templates/:id'), ({ params }) => {
    const i = db.templates.findIndex((x) => x.id === Number(params.id))
    if (i < 0) return fail(404, '템플릿이 없습니다.')
    db.templates.splice(i, 1)
    return new HttpResponse(null, { status: 204 })
  }),

  // 화면 권한
  http.get(u('/page-permissions'), () =>
    HttpResponse.json(Object.fromEntries(db.pagePermissions.items.map((p) => [p.key, p.grades.includes(db.me.security_grade)])))),
  http.get(u('/admin/page-permissions'), () => HttpResponse.json(db.pagePermissions)),
  http.put(u('/admin/page-permissions/:key'), async ({ params, request }) => {
    const item = db.pagePermissions.items.find((p) => p.key === params.key)
    if (!item) return fail(404, '없는 권한 항목입니다.')
    const b = (await request.json()) as T.PagePermissionUpdate
    item.grades = [...new Set(b.grades)].filter((g) => db.pagePermissions.grades.includes(g)).sort()
    return HttpResponse.json(item)
  }),
]
