// 딥에이전트 설정(AgentSpec)을 한 단계씩 고르는 조각들과, 지금 구성을 보여 주는 미리보기 카드.
// 고를 수 있는 값은 모두 카탈로그(GET /api/catalog)에서 온다.
import { useQuery } from '@tanstack/react-query'
import { Check, RotateCcw, Search } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { api } from '@/api/client'
import { config } from '@/config'
import type { AgentSpec, Catalog, McpStatus, MiddlewareChoice, ModelOption, ToolEffect } from '@/api/types'
import { QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'
import { cn, formatTime } from '@/lib/utils'

export type StepKey = 'role' | 'model' | 'tools' | 'knowledge' | 'team' | 'safety' | 'test'

export const STEPS: { key: StepKey; title: string; sub?: string; question: string; hint: string; filled?: (s: AgentSpec) => boolean }[] = [
  { key: 'role', title: '프롬프트', sub: 'System prompt', question: '어떤 일을 맡길까요?', hint: '에이전트가 할 일과 꼭 지킬 규칙을 적어요.', filled: (s) => !!s.system_prompt.trim() },
  { key: 'model', title: '모델', sub: 'LLM', question: '어떤 모델을 쓸까요?', hint: '다루는 문서 등급에 따라 골라요. 파라미터는 아래에서 조정해요.', filled: (s) => !!s.model_id },
  { key: 'tools', title: '도구', sub: 'Tools · MCP', question: '어떤 도구를 연결할까요?', hint: '사내 도구와 관리자가 등록한 MCP 서버의 도구를 골라요. 쓰기·발송 도구는 실행 전에 항상 승인을 받아요.', filled: (s) => s.tools.length > 0 },
  { key: 'knowledge', title: '지식', sub: 'RAG', question: '어떤 문서를 참고할까요?', hint: '고른 문서 안에서만 찾아 답해요. 비워 두면 권한 안의 전체 사내 문서를 찾아요.', filled: (s) => !!s.knowledge?.length },
  { key: 'team', title: '서브에이전트', sub: 'Subagents', question: '어떤 서브에이전트에게 일을 나눌까요?', hint: '메인 에이전트가 맡길 일이 있는 서브에이전트만 골라요.', filled: (s) => s.subagents.length > 0 },
  { key: 'safety', title: '미들웨어', sub: 'Guardrails', question: '미들웨어를 더할까요?', hint: '권한 검사·문서 등급·개인정보 가리기·쓰기 전 승인은 늘 켜져 있어요. 여기서는 더할 것만 골라요.', filled: (s) => s.middleware.length > 0 },
  { key: 'test', title: '테스트·배포', question: '테스트해 보고 배포해요', hint: config.useMock
    ? '저장한 초안으로 대화해 봐요. 배포하면 채팅과 워크플로에서 쓸 수 있어요.'
    // 실서버엔 초안 테스트 실행 API 가 아직 없어 배포한 버전으로 대화한다
    : '배포한 버전으로 대화해 봐요. 초안을 고쳤으면 다시 배포해야 대화에 반영돼요.' },
]

const EFFECT: Record<ToolEffect, string> = { read: '읽기', write: '쓰기', send: '발송' }
const MATE_COLORS = ['bg-chart-1', 'bg-chart-2', 'bg-chart-3', 'bg-chart-4', 'bg-chart-5']
export const mateColor = (catalog: Catalog, id: string) => MATE_COLORS[Math.max(0, catalog.subagents.findIndex((s) => s.id === id)) % MATE_COLORS.length]

const toggle = (list: string[], id: string) => (list.includes(id) ? list.filter((x) => x !== id) : [...list, id])

type StepProps = { spec: AgentSpec; catalog: Catalog; onChange: (s: AgentSpec) => void }

function Choice({ on, tone = 'primary', disabled, className, onClick, children }: {
  on: boolean; tone?: 'primary' | 'success'; disabled?: boolean; className?: string; onClick: () => void; children: ReactNode
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={cn(
        'relative rounded-xl border bg-card p-4 text-left transition enabled:hover:border-input enabled:hover:shadow-md disabled:cursor-not-allowed disabled:opacity-55',
        on && (tone === 'primary' ? 'border-primary bg-accent/40 ring-3 ring-ring/20 hover:border-primary' : 'border-success bg-success/5 ring-3 ring-success/20 hover:border-success'),
        className,
      )}
    >
      <span className={cn('absolute top-3.5 right-3.5 grid size-5 place-items-center rounded-full border-2',
        on && (tone === 'primary' ? 'border-primary bg-primary text-white' : 'border-success bg-success text-white'))}>
        {on && <Check className="size-3" strokeWidth={3} />}
      </span>
      {children}
    </button>
  )
}

export function RoleStep({ spec, description, onChange, onDescription }: Omit<StepProps, 'catalog'> & { description: string | null; onDescription: (d: string | null) => void }) {
  return (
    <div className="space-y-4">
      <div className="space-y-1.5">
        <Label>시스템 프롬프트</Label>
        <Textarea rows={9} value={spec.system_prompt} onChange={(e) => onChange({ ...spec, system_prompt: e.target.value })}
          placeholder="예: 너는 여신 심사 보조 담당이다. 답에는 근거 조문을 꼭 적는다." />
      </div>
      <div className="space-y-1.5">
        <Label>한 줄 설명 <span className="font-normal text-muted-foreground">(목록에 보여요)</span></Label>
        <Input value={description ?? ''} onChange={(e) => onDescription(e.target.value || null)} />
      </div>
    </div>
  )
}

export function ModelStep({ spec, catalog, onChange }: StepProps) {
  const modelId = spec.model_id ?? catalog.default_model
  const model = catalog.models.find((m) => m.id === modelId)
  return (
    <div className="space-y-5">
    <div className="grid gap-3 sm:grid-cols-2">
      {catalog.models.map((m) => (
        // 모델을 바꾸면 파라미터는 새 모델 기본값으로 (범위가 모델마다 다르다)
        <Choice key={m.id} on={m.id === modelId} onClick={() => m.id !== modelId && onChange({ ...spec, model_id: m.id, model_params: undefined })}>
          <div className="text-base font-bold">{m.label}</div>
          <div className="mt-2 flex flex-wrap gap-1.5 text-xs">
            <span className={cn('rounded-md px-2 py-0.5', m.external ? 'bg-warning/10 text-warning' : 'bg-success/10 text-success')}>
              {m.external ? '외부 모델' : '사내 모델'}
            </span>
            {m.small && <span className="rounded-md bg-muted px-2 py-0.5 text-muted-foreground">가벼운 모델</span>}
            {m.id === catalog.default_model && <span className="rounded-md bg-muted px-2 py-0.5 text-muted-foreground">기본값</span>}
          </div>
          <p className="mt-2 text-xs text-muted-foreground">
            {m.external
              ? (m.max_doc_grade == null ? '사내 문서는 보내지 않아요. 개인정보는 가려서 보내요.' : `${m.max_doc_grade}등급 문서까지만 보내요. 개인정보는 가려서 보내요.`)
              : '회사 안에서 돌아요. 등급 문서도 다룰 수 있어요.'}
          </p>
        </Choice>
      ))}
    </div>
    {model?.params && <ModelParamsPanel spec={spec} model={model} onChange={onChange} />}
    </div>
  )
}

// 모델 파라미터: 범위·기본값은 카탈로그가 준다. 바꾼 값만 spec.model_params 에 담는다
function ModelParamsPanel({ spec, model, onChange }: { spec: AgentSpec; model: ModelOption; onChange: (s: AgentSpec) => void }) {
  const p = model.params!
  const v = spec.model_params ?? {}
  const set = (patch: Partial<NonNullable<AgentSpec['model_params']>>) => onChange({ ...spec, model_params: { ...v, ...patch } })
  return (
    <div className="space-y-4 rounded-xl border bg-card p-4">
      <div className="flex items-center justify-between">
        <div className="font-semibold">파라미터 <span className="text-xs font-normal text-muted-foreground">{model.label}</span></div>
        <Button size="sm" variant="ghost" disabled={!spec.model_params} onClick={() => onChange({ ...spec, model_params: undefined })}><RotateCcw /> 기본값으로</Button>
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        {p.temperature && (
          <div className="space-y-1.5">
            <Label className="flex justify-between">Temperature <span className="font-mono text-muted-foreground">{v.temperature ?? p.temperature.default}</span></Label>
            <input type="range" className="w-full accent-primary" min={p.temperature.min} max={p.temperature.max} step={p.temperature.step}
              value={v.temperature ?? p.temperature.default} onChange={(e) => set({ temperature: Number(e.target.value) })} />
            <p className="text-xs text-muted-foreground">낮을수록 같은 질문에 같은 답, 높을수록 다양한 답을 내요.</p>
          </div>
        )}
        {p.max_tokens && (
          <div className="space-y-1.5">
            <Label>최대 출력 토큰</Label>
            <Input type="number" min={p.max_tokens.min} max={p.max_tokens.max} step={p.max_tokens.step}
              value={v.max_tokens ?? p.max_tokens.default} onChange={(e) => set({ max_tokens: Number(e.target.value) })} />
            <p className="text-xs text-muted-foreground">{p.max_tokens.min.toLocaleString()} ~ {p.max_tokens.max.toLocaleString()}</p>
          </div>
        )}
        {p.reasoning_effort && (
          <div className="space-y-1.5">
            <Label>추론 강도 (reasoning effort)</Label>
            <Select value={v.reasoning_effort ?? p.reasoning_effort.default} onValueChange={(e) => set({ reasoning_effort: e })}>
              <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent>{p.reasoning_effort.choices.map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}</SelectContent>
            </Select>
          </div>
        )}
      </div>
    </div>
  )
}

const NO_CATEGORY = '기타'
const BUILTIN = 'builtin'
const MCP_STATUS: Record<McpStatus, { label: string; dot: string }> = {
  connected: { label: '연결됨', dot: 'bg-success' },
  error: { label: '연결 끊김', dot: 'bg-destructive' },
  disabled: { label: '꺼짐', dot: 'bg-muted-foreground' },
}

// 도구: 출처(사내 도구·MCP 서버) 칩 + 검색 + 업무 분류별 묶음. 아래에서 도구별 실행 전 승인(HITL)을 정한다
export function ToolsStep({ spec, catalog, onChange }: StepProps) {
  const [query, setQuery] = useState('')
  const [source, setSource] = useState('')
  const servers = catalog.mcp_servers ?? []
  const server = servers.find((x) => x.id === source)
  const q = query.trim().toLowerCase()
  const fromSource = (t: Catalog['tools'][number]) => !source || (source === BUILTIN ? !t.mcp_server : t.mcp_server === source)
  const shown = catalog.tools.filter((t) => fromSource(t) && (!q || [t.display_name, t.id, t.description, t.category].some((v) => v?.toLowerCase().includes(q))))
  const groups = [...new Set(shown.map((t) => t.category ?? NO_CATEGORY))]
  const down = (t: Catalog['tools'][number]) => !!t.mcp_server && servers.find((x) => x.id === t.mcp_server)?.status !== 'connected'
  const setTools = (tools: string[]) => onChange({ ...spec, tools, interrupt_on: spec.interrupt_on?.filter((id) => tools.includes(id)) })
  const serverTools = server ? catalog.tools.filter((t) => t.mcp_server === server.id).map((t) => t.id) : []

  const chip = (key: string, label: ReactNode, count: number) => (
    <button key={key} type="button" onClick={() => setSource(key)}
      className={cn('inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-[13px] transition hover:border-input',
        source === key ? 'border-primary bg-accent font-semibold text-accent-foreground' : 'bg-card text-muted-foreground')}>
      {label}<span className="text-xs opacity-70">{count}</span>
    </button>
  )

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-1.5">
        {chip('', '전체', catalog.tools.length)}
        {chip(BUILTIN, '사내 도구', catalog.tools.filter((t) => !t.mcp_server).length)}
        {servers.map((x) => chip(x.id, <><i className={cn('size-1.5 rounded-full', MCP_STATUS[x.status].dot)} />MCP · {x.label}</>, x.tool_count))}
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <div className="relative w-72">
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input className="pl-9" placeholder="도구 이름·설명으로 검색" value={query} onChange={(e) => setQuery(e.target.value)} />
        </div>
        <span className="text-[13px] text-muted-foreground">고른 도구 <b className="text-foreground">{spec.tools.length}</b>개</span>
        {server && (
          <span className="ml-auto flex items-center gap-2 text-[13px] text-muted-foreground">
            {MCP_STATUS[server.status].label}
            <Button size="sm" variant="outline" disabled={server.status !== 'connected'} onClick={() => setTools([...new Set([...spec.tools, ...serverTools])])}>이 서버 도구 모두 연결</Button>
            <Button size="sm" variant="ghost" onClick={() => setTools(spec.tools.filter((id) => !serverTools.includes(id)))}>모두 빼기</Button>
          </span>
        )}
      </div>
      {!shown.length && <p className="py-6 text-center text-sm text-muted-foreground">{q ? `'${query}' 에 맞는 도구가 없어요.` : '이 출처에는 도구가 없어요.'}</p>}
      {groups.map((group) => (
        <div key={group} className="space-y-2">
          <div className="text-sm font-semibold">{group}</div>
          <div className="grid grid-cols-2 gap-2 lg:grid-cols-3">
            {shown.filter((t) => (t.category ?? NO_CATEGORY) === group).map((t) => {
              const on = spec.tools.includes(t.id)
              return (
                <Choice key={t.id} on={on} disabled={down(t) && !on} className="rounded-lg px-3 py-2.5 pr-9 text-sm" onClick={() => setTools(toggle(spec.tools, t.id))}>
                  <span className="flex flex-wrap items-center gap-1.5 font-semibold">
                    {t.display_name}
                    {t.mcp_server && <span className="rounded bg-muted px-1.5 text-[11px] font-semibold text-muted-foreground">MCP</span>}
                    {t.effect !== 'read' && <span className="rounded bg-warning/10 px-1.5 text-[11px] font-semibold text-warning">{EFFECT[t.effect]}</span>}
                    {down(t) && <span className="rounded bg-destructive/10 px-1.5 text-[11px] font-semibold text-destructive">연결 끊김</span>}
                  </span>
                  {t.description && <span className="mt-0.5 block text-xs text-muted-foreground">{t.description}</span>}
                </Choice>
              )
            })}
          </div>
        </div>
      ))}
      <ApprovalPanel spec={spec} catalog={catalog} onChange={onChange} />
    </div>
  )
}

// 실행 전 승인 (Human-in-the-loop): 쓰기·발송 도구는 늘 켜져 있고, 읽기 도구는 골라서 켠다 (spec.interrupt_on)
function ApprovalPanel({ spec, catalog, onChange }: StepProps) {
  const picked = catalog.tools.filter((t) => spec.tools.includes(t.id))
  if (!picked.length) return null
  const extra = spec.interrupt_on ?? []
  return (
    <div className="rounded-xl border bg-card">
      <div className="border-b px-4 py-3">
        <div className="font-semibold">실행 전 승인 (Human-in-the-loop)</div>
        <p className="text-xs text-muted-foreground">켜 둔 도구는 실행하기 전에 멈추고 승인함에서 승인을 받아요. 쓰기·발송 도구는 항상 승인을 받아요.</p>
      </div>
      <ul className="divide-y">
        {picked.map((t) => {
          const always = t.effect !== 'read'
          return (
            <li key={t.id} className="flex items-center gap-3 px-4 py-2.5 text-sm">
              <span className="min-w-0 flex-1 truncate">{t.display_name} <code className="text-xs text-muted-foreground">{t.id}</code></span>
              <span className="text-xs text-muted-foreground">{always ? `${EFFECT[t.effect]} · 항상` : EFFECT[t.effect]}</span>
              <Switch aria-label={`${t.display_name} 실행 전 승인`} checked={always || extra.includes(t.id)} disabled={always}
                onCheckedChange={(v) => onChange({ ...spec, interrupt_on: v ? [...extra, t.id] : extra.filter((id) => id !== t.id) })} />
            </li>
          )
        })}
      </ul>
    </div>
  )
}

// 지식 (RAG): 에이전트가 참고할 사내 문서를 고정한다. 문서 검색 도구가 이 안에서만 찾는다
export function KnowledgeStep({ spec, catalog, onChange }: StepProps) {
  const [query, setQuery] = useState('')
  const docs = useQuery({ queryKey: ['documents', query.trim()], queryFn: () => api.documents(query.trim()), enabled: config.useMock })
  const picked = spec.knowledge ?? []
  const model = catalog.models.find((m) => m.id === (spec.model_id ?? catalog.default_model))
  const limit = model?.external ? (model.max_doc_grade ?? 0) : null // 외부 모델에 보낼 수 있는 최고 등급
  const set = (ids: number[]) => onChange({ ...spec, knowledge: ids.length ? ids : undefined })
  // 백엔드에 문서 목록 API(GET /api/documents)가 생기면 이 줄을 지운다
  if (!config.useMock) return <p className="text-sm text-muted-foreground">문서 목록 API가 아직 없어서 지식 문서를 고를 수 없어요.</p>
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <div className="relative w-72">
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input className="pl-9" placeholder="문서 제목·분류·부서로 검색" value={query} onChange={(e) => setQuery(e.target.value)} />
        </div>
        <span className="text-[13px] text-muted-foreground">
          {picked.length ? <>고른 문서 <b className="text-foreground">{picked.length}</b>개</> : '고른 문서 없음 · 권한 안의 전체 문서에서 찾아요'}
        </span>
        {picked.length > 0 && <Button size="sm" variant="ghost" onClick={() => set([])}>모두 빼기</Button>}
      </div>
      {!catalog.tools.some((t) => t.uses_knowledge && spec.tools.includes(t.id)) && (
        <p className="rounded-lg bg-warning/10 px-3 py-2 text-xs text-warning">문서 검색 도구를 연결하지 않았어요. 도구 단계에서 사내 문서 도구를 골라야 지식을 찾아 써요.</p>
      )}
      <QueryStatus query={docs} />
      {docs.data && (
        <div className="overflow-hidden rounded-xl border bg-card">
          <ul className="divide-y">
            {docs.data.map((d) => {
              const on = picked.includes(d.id)
              const blocked = limit != null && d.security_grade > limit
              return (
                <li key={d.id}>
                  <label className="flex cursor-pointer items-center gap-3 px-4 py-3 hover:bg-muted/40">
                    <Checkbox checked={on} onCheckedChange={(v) => set(v === true ? [...picked, d.id] : picked.filter((x) => x !== d.id))} />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-sm font-semibold">{d.title}</span>
                      <span className="text-xs text-muted-foreground">{d.category} · {d.owner_dept} · {formatTime(d.updated_at)}</span>
                    </span>
                    {blocked && on && <span className="text-xs text-warning">외부 모델에 안 보내요</span>}
                    <span className="rounded-md bg-muted px-2 py-0.5 text-xs text-muted-foreground">{d.security_grade}등급</span>
                  </label>
                </li>
              )
            })}
            {!docs.data.length && <li className="px-4 py-8 text-center text-sm text-muted-foreground">맞는 문서가 없어요.</li>}
          </ul>
        </div>
      )}
    </div>
  )
}

export function TeamStep({ spec, catalog, onChange }: StepProps) {
  const toolName = (id: string) => catalog.tools.find((t) => t.id === id)?.display_name ?? id
  return (
    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
      {catalog.subagents.map((s) => (
        <Choice key={s.id} tone="success" on={spec.subagents.includes(s.id)} onClick={() => onChange({ ...spec, subagents: toggle(spec.subagents, s.id) })}>
          <div className={cn('mb-2 grid size-10 place-items-center rounded-xl text-base font-extrabold text-white', mateColor(catalog, s.id))}>{s.label[0]}</div>
          <div className="text-[15px] font-bold">{s.label}</div>
          <p className="mt-0.5 text-xs text-muted-foreground">{s.description}</p>
          <div className="mt-2 flex flex-wrap gap-1">
            {s.tools.map((id) => <span key={id} className="rounded bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">{toolName(id)}</span>)}
          </div>
        </Choice>
      ))}
    </div>
  )
}

export function SafetyStep({ spec, catalog, onChange }: StepProps) {
  const setMw = (key: string, choice: MiddlewareChoice | null) => onChange({
    ...spec, middleware: choice ? [...spec.middleware.filter((m) => m.key !== key), choice] : spec.middleware.filter((m) => m.key !== key),
  })
  return (
    <div className="space-y-3">
      {catalog.middleware.map((m) => {
        const choice = spec.middleware.find((x) => x.key === m.key)
        return (
          <div key={m.key}>
            <Choice on={!!choice} className="w-full" onClick={() => setMw(m.key, choice ? null : { key: m.key, params: {} })}>
              <div className="font-semibold">{m.label}</div>
            </Choice>
            {choice && m.params.length > 0 && (
              <div className="mt-2 grid grid-cols-2 gap-2 px-4">
                {m.params.map((p) => (
                  <div key={p} className="space-y-1">
                    <Label className="text-xs">{p}</Label>
                    <Input value={String(choice.params[p] ?? '')} onChange={(e) =>
                      setMw(m.key, { ...choice, params: { ...choice.params, [p]: /^\d+$/.test(e.target.value) ? Number(e.target.value) : e.target.value } })} />
                  </div>
                ))}
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}

function SummaryRow({ label, onClick, children }: { label: string; onClick: () => void; children: ReactNode }) {
  return (
    <button type="button" onClick={onClick} className="flex w-full items-center justify-between gap-3 border-b border-muted py-2.5 text-left text-sm last:border-0 hover:text-primary">
      <span className="shrink-0 text-muted-foreground">{label}</span>
      <span className="min-w-0 truncate text-right font-semibold">{children}</span>
    </button>
  )
}

// 오른쪽 미리보기: 지금 구성을 한눈에. 줄을 누르면 그 단계로 간다.
export function SpecSummary({ spec, catalog, onStep }: { spec: AgentSpec; catalog: Catalog; onStep: (k: StepKey) => void }) {
  const model = catalog.models.find((m) => m.id === (spec.model_id ?? catalog.default_model))
  const mates = catalog.subagents.filter((s) => spec.subagents.includes(s.id))
  const tools = catalog.tools.filter((t) => spec.tools.includes(t.id))
  const guarded = tools.filter((t) => t.needs_approval || spec.interrupt_on?.includes(t.id)).length
  const mcp = new Set(tools.flatMap((t) => (t.mcp_server ? [t.mcp_server] : []))).size
  const mw = catalog.middleware.filter((m) => spec.middleware.some((x) => x.key === m.key))
  return (
    <div>
      <SummaryRow onClick={() => onStep('model')} label="모델">{model?.label ?? '-'}{spec.model_params?.temperature != null && ` · T ${spec.model_params.temperature}`}</SummaryRow>
      <SummaryRow onClick={() => onStep('team')} label="서브에이전트">
        {mates.length ? (
          <span className="flex items-center justify-end gap-1.5">
            <span className="flex">{mates.map((s) => <i key={s.id} className={cn('-ml-1 size-5 rounded-md border-2 border-card', mateColor(catalog, s.id))} />)}</span>
            {mates.map((s) => s.label).join(', ')}
          </span>
        ) : <span className="font-normal text-muted-foreground">없음</span>}
      </SummaryRow>
      <SummaryRow onClick={() => onStep('tools')} label="도구">{tools.length}개{mcp > 0 && ` · MCP ${mcp}`}{guarded > 0 && ` · 승인 ${guarded}`}</SummaryRow>
      <SummaryRow onClick={() => onStep('knowledge')} label="지식">{spec.knowledge?.length ? `문서 ${spec.knowledge.length}개` : <span className="font-normal text-muted-foreground">전체 문서</span>}</SummaryRow>
      <SummaryRow onClick={() => onStep('safety')} label="미들웨어">{mw.length ? mw.map((m) => m.label).join(', ') : <span className="font-normal text-muted-foreground">기본만</span>}</SummaryRow>
    </div>
  )
}
