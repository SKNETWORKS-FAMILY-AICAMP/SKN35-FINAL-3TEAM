// 딥에이전트 설정(AgentSpec)을 한 단계씩 고르는 조각들과, 지금 구성을 보여 주는 미리보기 카드.
// 고를 수 있는 값은 모두 카탈로그(GET /api/catalog)에서 온다.
import { useQuery } from '@tanstack/react-query'
import { Check, RotateCcw, Search } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { api } from '@/api/client'
import { documentsApi, LIBRARY_SCOPES, type LibraryScope } from '@/api/documents'
import type { AgentSpec, Catalog, KnowledgeDoc, McpStatus, MiddlewareChoice, ModelOption, PublishedAgentOption, ToolEffect } from '@/api/types'
import { QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'
import { StatusPill } from '@/features/agents/agent-tile'
import { SubagentIcon, ToolTile } from '@/features/templates/template-icon'
import { useT } from '@/lib/i18n'
import { cn, formatTime, SCOPE } from '@/lib/utils'

export type StepKey = 'role' | 'model' | 'tools' | 'knowledge' | 'team' | 'safety' | 'test'

export const STEPS: { key: StepKey; title: string; sub?: string; question: string; hint: string; filled?: (s: AgentSpec) => boolean }[] = [
  { key: 'role', title: '프롬프트', sub: 'System prompt', question: '어떤 일을 맡길까요?', hint: '에이전트가 할 일과 꼭 지킬 규칙을 적어요.', filled: (s) => !!s.system_prompt.trim() },
  { key: 'model', title: '모델', sub: 'LLM', question: '어떤 모델을 쓸까요?', hint: '다루는 문서 등급에 따라 골라요. 파라미터는 아래에서 조정해요.', filled: (s) => !!s.model_id },
  { key: 'tools', title: '도구', sub: 'Tools · MCP', question: '어떤 도구를 연결할까요?', hint: '사내 도구와 관리자가 등록한 MCP 서버의 도구를 골라요. 쓰기·발송 도구는 실행 전에 항상 승인을 받아요.', filled: (s) => s.tools.length > 0 },
  { key: 'knowledge', title: '지식', sub: 'RAG', question: '어떤 문서를 참고할까요?', hint: '고른 문서 안에서만 찾아 답해요. 비워 두면 권한 안의 전체 사내 문서를 찾아요.', filled: (s) => !!s.knowledge?.length },
  { key: 'team', title: '서브에이전트', sub: 'Subagents', question: '어떤 서브에이전트에게 일을 나눌까요?', hint: '메인 에이전트가 맡길 일이 있는 서브에이전트만 골라요.', filled: (s) => s.subagents.length > 0 },
  { key: 'safety', title: '미들웨어', sub: 'Guardrails', question: '미들웨어를 더할까요?', hint: '권한 검사·문서 등급·개인정보 가리기·쓰기 전 승인은 늘 켜져 있어요. 여기서는 더할 것만 골라요.', filled: (s) => s.middleware.length > 0 },
  { key: 'test', title: '저장', question: '저장할까요?', hint: '오른쪽 시험 대화로 확인했으면 저장해요. 저장하면 채팅과 워크플로에서 쓸 수 있어요.' },
]

const EFFECT: Record<ToolEffect, string> = { read: '읽기', write: '쓰기', send: '발송' }
// 서브에이전트 카드 아이콘 색: 목록 순서로 고정 (옅은 바탕 + 같은 색 아이콘)
const MATE_TONES = ['text-chart-1', 'text-chart-2', 'text-chart-3', 'text-chart-4', 'text-chart-5']
const mateTone = (catalog: Catalog, id: string) => MATE_TONES[Math.max(0, catalog.subagents.findIndex((s) => s.id === id)) % MATE_TONES.length]

const toggle = <T,>(list: T[], id: T) => (list.includes(id) ? list.filter((x) => x !== id) : [...list, id])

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
        'relative rounded-xl border bg-card p-4 text-left transition enabled:hover:border-input disabled:cursor-not-allowed disabled:opacity-55',
        on && (tone === 'primary' ? 'border-primary bg-accent/50 ring-1 ring-primary hover:border-primary' : 'border-success bg-success/5 ring-1 ring-success hover:border-success'),
        className,
      )}
    >
      <span aria-hidden className={cn('absolute top-3.5 right-3.5 grid size-5 place-items-center rounded-full border-2 border-input',
        on && (tone === 'primary' ? 'border-primary bg-primary text-white' : 'border-success bg-success text-white'))}>
        {on && <Check className="size-3" strokeWidth={3} />}
      </span>
      {children}
    </button>
  )
}

export function RoleStep({ spec, description, onChange, onDescription }: Omit<StepProps, 'catalog'> & { description: string | null; onDescription: (d: string | null) => void }) {
  const t = useT()
  return (
    <div className="space-y-4">
      <div className="space-y-1.5">
        <Label>{t('시스템 프롬프트')}</Label>
        <Textarea rows={9} value={spec.system_prompt} onChange={(e) => onChange({ ...spec, system_prompt: e.target.value })}
          placeholder={t('예: 너는 여신 심사 보조 담당이다. 답에는 근거 조문을 꼭 적는다.')} />
      </div>
      <div className="space-y-1.5">
        <Label>{t('한 줄 설명')} <span className="font-normal text-muted-foreground">{t('(목록에 보여요)')}</span></Label>
        <Input value={description ?? ''} onChange={(e) => onDescription(e.target.value || null)} />
      </div>
    </div>
  )
}

export function ModelStep({ spec, catalog, onChange }: StepProps) {
  const t = useT()
  const modelId = spec.model_id ?? catalog.default_model
  const model = catalog.models.find((m) => m.id === modelId)
  return (
    <div className="space-y-5">
    <div className="grid gap-3 sm:grid-cols-2">
      {catalog.models.map((m) => (
        // 모델을 바꾸면 파라미터는 새 모델 기본값으로 (범위가 모델마다 다르다)
        <Choice key={m.id} on={m.id === modelId} disabled={m.available === false && m.id !== modelId}
          onClick={() => m.id !== modelId && onChange({ ...spec, model_id: m.id, model_params: undefined })}>
          <div className="text-base font-bold">{m.label}</div>
          <div className="mt-2 flex flex-wrap gap-1.5 text-xs">
            <span className={cn('rounded-md px-2 py-0.5', m.external ? 'bg-warning/10 text-warning' : 'bg-success/10 text-success')}>
              {m.external ? t('외부 모델') : t('사내 모델')}
            </span>
            {m.small && <span className="rounded-md bg-muted px-2 py-0.5 text-muted-foreground">{t('가벼운 모델')}</span>}
            {m.id === catalog.default_model && <span className="rounded-md bg-muted px-2 py-0.5 text-muted-foreground">{t('기본값')}</span>}
            {m.available === false && <span className="rounded-md bg-destructive/10 px-2 py-0.5 text-destructive">{t('서버 설정 없음 · 지금 못 써요')}</span>}
          </div>
          <p className="mt-2 text-xs text-muted-foreground">
            {m.external
              ? (m.max_doc_grade == null ? t('사내 문서는 보내지 않아요. 개인정보는 가려서 보내요.') : t('{n}등급 문서까지만 보내요. 개인정보는 가려서 보내요.', { n: m.max_doc_grade }))
              : t('회사 안에서 돌아요. 등급 문서도 다룰 수 있어요.')}
          </p>
        </Choice>
      ))}
    </div>
    {model?.params && <ModelParamsPanel spec={spec} model={model} onChange={onChange} />}
    </div>
  )
}

// 모델 파라미터: 범위·기본값은 카탈로그가 준다. 바꾼 값만 spec.model_params 에 담는다
export function ModelParamsPanel({ spec, model, onChange }: { spec: AgentSpec; model: ModelOption; onChange: (s: AgentSpec) => void }) {
  const t = useT()
  const p = model.params!
  const v = spec.model_params ?? {}
  const set = (patch: Partial<NonNullable<AgentSpec['model_params']>>) => onChange({ ...spec, model_params: { ...v, ...patch } })
  return (
    <div className="space-y-4 rounded-xl border bg-surface-2/50 p-4">
      <div className="flex items-center justify-between">
        <div className="font-semibold">{t('파라미터')} <span className="text-xs font-normal text-muted-foreground">{model.label}</span></div>
        <Button size="sm" variant="ghost" disabled={!spec.model_params} onClick={() => onChange({ ...spec, model_params: undefined })}><RotateCcw /> {t('기본값으로')}</Button>
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        {p.temperature && (
          <div className="space-y-1.5">
            <Label className="flex justify-between">Temperature <span className="font-mono text-muted-foreground">{v.temperature ?? p.temperature.default}</span></Label>
            <input type="range" className="w-full accent-primary" min={p.temperature.min} max={p.temperature.max} step={p.temperature.step}
              value={v.temperature ?? p.temperature.default} onChange={(e) => set({ temperature: Number(e.target.value) })} />
            <p className="text-xs text-muted-foreground">{t('낮을수록 같은 질문에 같은 답, 높을수록 다양한 답을 내요.')}</p>
          </div>
        )}
        {p.max_tokens && (
          <div className="space-y-1.5">
            <Label>{t('최대 출력 토큰')}</Label>
            <Input type="number" min={p.max_tokens.min} max={p.max_tokens.max} step={p.max_tokens.step}
              value={v.max_tokens ?? p.max_tokens.default} onChange={(e) => set({ max_tokens: Number(e.target.value) })} />
            <p className="text-xs text-muted-foreground">{p.max_tokens.min.toLocaleString()} ~ {p.max_tokens.max.toLocaleString()}</p>
          </div>
        )}
        {p.reasoning_effort && (
          <div className="space-y-1.5">
            <Label>{t('추론 강도 (reasoning effort)')}</Label>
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
const MCP_STATUS: Record<McpStatus, { label: string; dot: string }> = {
  connected: { label: '연결됨', dot: 'bg-success' },
  unreachable: { label: '연결 끊김', dot: 'bg-destructive' },
  unconfigured: { label: '설정 없음', dot: 'bg-destructive' },
  error: { label: '오류', dot: 'bg-destructive' },
  disabled: { label: '꺼짐', dot: 'bg-muted-foreground' },
}

// 도구 고르기 (피그마 U07 도구 추가 모달의 본문): 분류·MCP 서버 칩 + 검색 + 3칸 카드. 분류·서버 이름은 카탈로그에서만 온다.
// 빌더의 '도구 추가' 창과 관리자 템플릿 편집의 도구 단계가 같이 쓴다.
export function ToolBrowser({ catalog, selected, onChange }: { catalog: Catalog; selected: string[]; onChange: (ids: string[]) => void }) {
  const t = useT()
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState('') // '' 전체 · 'c:분류' · 'm:서버 id'
  const servers = catalog.mcp_servers ?? []
  const server = filter.startsWith('m:') ? servers.find((x) => x.id === filter.slice(2)) : undefined
  const categories = [...new Set(catalog.tools.map((tool) => tool.category ?? NO_CATEGORY))]
  const q = query.trim().toLowerCase()
  const inFilter = (tool: Catalog['tools'][number]) => !filter
    || (filter.startsWith('c:') ? (tool.category ?? NO_CATEGORY) === filter.slice(2) : tool.mcp_server === filter.slice(2))
  const shown = catalog.tools.filter((tool) => inFilter(tool) && (!q || [tool.display_name, tool.id, tool.description, tool.category].some((v) => v?.toLowerCase().includes(q))))
  const down = (tool: Catalog['tools'][number]) => !!tool.mcp_server && servers.find((x) => x.id === tool.mcp_server)?.status !== 'connected'
  const serverTools = server ? catalog.tools.filter((tool) => tool.mcp_server === server.id).map((tool) => tool.id) : []

  const chip = (key: string, label: ReactNode, count: number) => (
    <button key={key} type="button" onClick={() => setFilter(key)} aria-pressed={filter === key}
      className={cn('inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-[13px] whitespace-nowrap transition',
        filter === key ? 'border-foreground bg-foreground font-medium text-background' : 'bg-card text-strong hover:border-input')}>
      {label}<span className="text-xs opacity-60 tabular-nums">{count}</span>
    </button>
  )

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex flex-1 flex-wrap items-center gap-1.5">
          {chip('', t('전체'), catalog.tools.length)}
          {categories.map((c) => chip(`c:${c}`, c === NO_CATEGORY ? t(c) : c, catalog.tools.filter((tool) => (tool.category ?? NO_CATEGORY) === c).length))}
          {servers.map((x) => chip(`m:${x.id}`, <><i aria-hidden className={cn('size-1.5 rounded-full', MCP_STATUS[x.status].dot)} />MCP · {x.label}</>, x.tool_count))}
        </div>
        <div className="relative w-56">
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <Input className="h-8 bg-surface-2 pl-9" placeholder={t('도구 이름·기능 검색')} value={query} onChange={(e) => setQuery(e.target.value)} aria-label={t('도구 검색')} />
        </div>
      </div>
      {server && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg bg-surface-2 px-3 py-2 text-[13px] text-muted-foreground">
          <i aria-hidden className={cn('size-1.5 rounded-full', MCP_STATUS[server.status].dot)} />{server.label} · {t(MCP_STATUS[server.status].label)}
          <span className="ml-auto flex gap-1.5">
            <Button size="sm" variant="outline" disabled={server.status !== 'connected'} onClick={() => onChange([...new Set([...selected, ...serverTools])])}>{t('이 서버 도구 모두 고르기')}</Button>
            <Button size="sm" variant="ghost" onClick={() => onChange(selected.filter((id) => !serverTools.includes(id)))}>{t('모두 빼기')}</Button>
          </span>
        </div>
      )}
      {!shown.length && <p className="py-8 text-center text-sm text-muted-foreground">{q ? t("'{query}' 에 맞는 도구가 없어요.", { query }) : t('여기에는 도구가 없어요.')}</p>}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {shown.map((tool) => {
          const on = selected.includes(tool.id)
          const off = down(tool) && !on
          return (
            <button key={tool.id} type="button" disabled={off} aria-pressed={on} onClick={() => onChange(toggle(selected, tool.id))}
              className={cn('flex min-w-0 items-center gap-3 rounded-xl border bg-card p-3.5 text-left transition enabled:hover:border-input disabled:cursor-not-allowed disabled:opacity-55',
                on && 'border-primary bg-accent/50 ring-1 ring-primary enabled:hover:border-primary')}>
              <ToolTile tool={tool} catalog={catalog} />
              <span className="min-w-0 flex-1">
                <span className="flex min-w-0 flex-wrap items-center gap-1.5">
                  <span className="truncate text-[15px] font-semibold">{tool.display_name}</span>
                  {(tool.needs_approval || tool.effect !== 'read') && <StatusPill tone="warning" className="h-5 px-2 text-[11px]">{t('{effect} · 승인', { effect: t(EFFECT[tool.effect]) })}</StatusPill>}
                  {tool.mcp_server && <span className="rounded-full border px-2 text-[11px] text-muted-foreground">MCP</span>}
                  {down(tool) && <span className="rounded-full bg-destructive/10 px-2 text-[11px] text-destructive">{t('연결 끊김')}</span>}
                </span>
                {tool.description && <span className="mt-0.5 block truncate text-xs text-muted-foreground">{tool.description}</span>}
              </span>
              <span aria-hidden className={cn('grid size-5 shrink-0 place-items-center rounded-full border-2 border-input', on && 'border-primary bg-primary text-primary-foreground')}>
                {on && <Check className="size-3" strokeWidth={3} />}
              </span>
            </button>
          )
        })}
      </div>
    </div>
  )
}

// 단계형 편집(관리자 템플릿)에서 쓰는 도구 단계: 고르기 + 실행 전 승인
export function ToolsStep({ spec, catalog, onChange }: StepProps) {
  const setTools = (tools: string[]) => onChange({ ...spec, tools, interrupt_on: spec.interrupt_on?.filter((id) => tools.includes(id)) })
  return (
    <div className="space-y-5">
      <ToolBrowser catalog={catalog} selected={spec.tools} onChange={setTools} />
      <ApprovalPanel spec={spec} catalog={catalog} onChange={onChange} />
    </div>
  )
}

// 실행 전 승인 (Human-in-the-loop): 쓰기·발송 도구는 늘 켜져 있고, 읽기 도구는 골라서 켠다 (spec.interrupt_on)
export function ApprovalPanel({ spec, catalog, onChange }: StepProps) {
  const t = useT()
  const picked = catalog.tools.filter((tool) => spec.tools.includes(tool.id))
  if (!picked.length) return null
  const extra = spec.interrupt_on ?? []
  return (
    <div className="rounded-xl border bg-card">
      <div className="border-b px-4 py-3">
        <div className="font-semibold">{t('실행 전 승인 (Human-in-the-loop)')}</div>
        <p className="text-xs text-muted-foreground">{t('켜 둔 도구는 실행하기 전에 멈추고 승인함에서 승인을 받아요. 쓰기·발송 도구는 항상 승인을 받아요.')}</p>
      </div>
      <ul className="divide-y">
        {picked.map((tool) => {
          const always = tool.effect !== 'read'
          return (
            <li key={tool.id} className="flex items-center gap-3 px-4 py-2.5 text-sm">
              <span className="min-w-0 flex-1 truncate">{tool.display_name} <code className="text-xs text-muted-foreground">{tool.id}</code></span>
              <span className="text-xs text-muted-foreground">{always ? t('{effect} · 항상', { effect: t(EFFECT[tool.effect]) }) : t(EFFECT[tool.effect])}</span>
              <Switch aria-label={t('{name} 실행 전 승인', { name: tool.display_name })} checked={always || extra.includes(tool.id)} disabled={always}
                onCheckedChange={(v) => onChange({ ...spec, interrupt_on: v ? [...extra, tool.id] : extra.filter((id) => id !== tool.id) })} />
            </li>
          )
        })}
      </ul>
    </div>
  )
}

// 지식 (RAG): 에이전트가 참고할 문서를 고정한다. 문서 검색 도구가 이 안에서만 찾는다
type DocTab = 'collections' | LibraryScope
const TAB_LABEL: Record<DocTab, string> = { collections: '묶음집', mine: '내 문서', dept: '부서 문서', company: '전사 문서' }
const DOC_SCOPE: Record<LibraryScope, KnowledgeDoc['scope']> = { mine: 'personal', dept: 'dept', company: 'company' } // 칸 → 서버 문서 범위
const EMPTY_TAB: Record<LibraryScope, string> = {
  mine: "'내 문서'에 올린 문서나 나에게 공유된 문서가 아직 없어요.", dept: '우리 부서에 올라온 문서가 아직 없어요.', company: '맞는 문서가 없어요.',
}

// 지식 문서: 묶음집 · 내 문서 · 부서 · 전사로 나눠 고른다 (문서함과 같은 칸). 검색어와 분류는 지금 고른 칸 안에서만 거른다.
// 내 문서 = 내가 '내 문서'에 올린 것 + 나에게 공유된 것. 실행 때는 실행자가 볼 수 있는 것만 찾는다 (서버 knowledge_docs).
// 묶음집을 고르면 그 안에서 지식으로 쓸 수 있는 문서(사내 문서·올린 문서)가 들어간다. 에이전트가 만든 문서는 지식이 안 된다.
export function KnowledgeStep({ spec, catalog, onChange }: StepProps) {
  const t = useT()
  const [chosen, setTab] = useState<DocTab | null>(null) // 고르기 전에는 문서가 있는 첫 칸
  const [query, setQuery] = useState('')
  const [category, setCategory] = useState('all')
  const docs = useQuery({ queryKey: ['documents', ''], queryFn: () => api.documents('') })
  const collections = useQuery({ queryKey: ['collections'], queryFn: documentsApi.collections.list })
  const picked = spec.knowledge ?? []
  const model = catalog.models.find((m) => m.id === (spec.model_id ?? catalog.default_model))
  const limit = model?.external ? (model.max_doc_grade ?? 0) : null // 외부 모델에 보낼 수 있는 최고 등급
  const set = (ids: number[]) => onChange({ ...spec, knowledge: ids.length ? [...new Set(ids)] : undefined })
  const all = docs.data ?? []
  const known = new Set(all.map((d) => d.id))
  // 고른 뒤 지워졌거나 검색에서 빠졌거나 권한이 없어진 문서. 목록은 앞부분만 올 수 있어서, 목록에 없는 것은 서버에 한 번 더 확인한다
  const unlisted = docs.isSuccess ? picked.filter((id) => !known.has(id)) : []
  const found = useQuery({ queryKey: ['documents', 'ids', unlisted], queryFn: () => api.documentsByIds(unlisted), enabled: unlisted.length > 0 })
  const missing = found.isSuccess ? unlisted.filter((id) => !found.data.some((d) => d.id === id)) : []
  const q = query.trim().toLowerCase()
  const hit = (...texts: (string | null | undefined)[]) => !q || texts.some((x) => x?.toLowerCase().includes(q))
  const count = (key: DocTab) => key === 'collections' ? null : all.filter((d) => d.scope === DOC_SCOPE[key] && picked.includes(d.id)).length
  const tabs = (['collections', ...LIBRARY_SCOPES] as DocTab[]).map((key) => ({ key, label: TAB_LABEL[key] }))
  const tab: DocTab = chosen ?? LIBRARY_SCOPES.find((x) => all.some((d) => d.scope === DOC_SCOPE[x])) ?? 'collections'
  const inTab = tab === 'collections' ? [] : all.filter((d) => d.scope === DOC_SCOPE[tab])
  const categories = [...new Set(inTab.map((d) => d.category))].sort()
  const shown = inTab.filter((d) => (category === 'all' || d.category === category) && hit(d.title, d.category, d.owner_dept))
  const choose = (key: DocTab) => { setTab(key); setCategory('all') }
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-1 rounded-[10px] bg-muted p-1">
        {tabs.map((x) => {
          const n = count(x.key)
          return (
            <button key={x.key} type="button" onClick={() => choose(x.key)}
              className={cn('flex-1 rounded-lg px-3 py-1.5 text-[13px] font-medium whitespace-nowrap text-muted-foreground transition',
                tab === x.key && 'bg-card text-foreground shadow-xs')}>
              {t(x.label)}{n ? <span className="ml-1 text-primary">{n}</span> : null}
            </button>
          )
        })}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative w-64">
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input className="pl-9" value={query} onChange={(e) => setQuery(e.target.value)}
            placeholder={tab === 'collections' ? t('묶음집 이름으로 검색') : t('이 칸에서 제목·분류·부서로 검색')} />
        </div>
        {tab !== 'collections' && categories.length > 1 && (
          <Select value={category} onValueChange={setCategory}>
            <SelectTrigger className="w-36"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">{t('분류 전체')}</SelectItem>
              {categories.map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}
            </SelectContent>
          </Select>
        )}
        <span className="ml-auto text-[13px] text-muted-foreground">
          {picked.length ? t('고른 문서 {n}개', { n: picked.length }) : t('고른 문서 없음 · 권한 안의 전체 문서에서 찾아요')}
        </span>
        {picked.length > 0 && <Button size="sm" variant="ghost" onClick={() => set([])}>{t('모두 빼기')}</Button>}
      </div>
      {!catalog.tools.some((tool) => tool.uses_knowledge && spec.tools.includes(tool.id)) && (
        <p className="rounded-lg bg-warning/10 px-3 py-2 text-xs text-warning">{t('문서 검색 도구를 연결하지 않았어요. 도구 단계에서 사내 문서 도구를 골라야 지식을 찾아 써요.')}</p>
      )}

      {missing.length > 0 && (
        <div className="flex flex-wrap items-center gap-3 rounded-lg bg-warning/10 px-3 py-2 text-xs text-warning">
          <span className="min-w-0 flex-1">{t('고른 문서 중 {n}개를 지금 찾을 수 없어요. 지워졌거나, 검색에서 빠졌거나, 볼 권한이 없어진 문서예요.', { n: missing.length })}</span>
          <Button size="sm" variant="outline" onClick={() => set(picked.filter((id) => !missing.includes(id)))}>{t('찾을 수 없는 문서 빼기')}</Button>
        </div>
      )}

      <div className="h-[420px] overflow-y-auto">

      {tab === 'collections' && (
        <>
          <QueryStatus query={collections} />
          {collections.data && (
            <div className="overflow-hidden rounded-xl border bg-card">
              <ul className="divide-y">
                {collections.data.filter((c) => hit(c.name, c.description)).map((c) => {
                  // 사내 문서(knowledge:)·올린 문서(upload:)는 doc id 라 지식으로 고를 수 있다. 목록에 없는 것(에이전트가 만든 문서 등)은 못 쓴다
                  const ids = c.item_keys.map((k) => /^(knowledge|upload):(\d+)$/.exec(k)).filter((m) => m && known.has(Number(m[2]))).map((m) => Number(m![2]))
                  const others = c.item_keys.length - ids.length
                  const on = ids.length > 0 && ids.every((id) => picked.includes(id))
                  const some = !on && ids.some((id) => picked.includes(id))
                  return (
                    <li key={c.id}>
                      <label className={cn('flex items-center gap-3 px-4 py-3', ids.length ? 'cursor-pointer hover:bg-muted/40' : 'opacity-60')}>
                        <Checkbox checked={on} disabled={!ids.length}
                          onCheckedChange={(v) => set(v === true ? [...picked, ...ids] : picked.filter((x) => !ids.includes(x)))} />
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-sm font-semibold">{c.name}</span>
                          <span className="text-xs text-muted-foreground">
                            {t('지식으로 쓸 문서 {n}개', { n: ids.length })}
                            {others > 0 && ` · ${t('{n}개는 지식으로 못 써요 (에이전트가 만든 문서 등)', { n: others })}`}
                            {some && ` · ${t('일부 골랐어요')}`}
                          </span>
                        </span>
                      </label>
                    </li>
                  )
                })}
                {!collections.data.length && <li className="px-4 py-8 text-center text-sm text-muted-foreground">{t('아직 묶음집이 없어요. 문서함에서 만들 수 있어요.')}</li>}
              </ul>
            </div>
          )}
        </>
      )}

      {tab !== 'collections' && (
        <>
          <QueryStatus query={docs} />
          {docs.data && (
            <div className="overflow-hidden rounded-xl border bg-card">
              <ul className="divide-y">
                {shown.map((d) => {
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
                        {d.scope === 'personal' && <span className="rounded-md bg-primary/10 px-2 py-0.5 text-xs text-primary">{t('내 문서')}</span>}
                        {blocked && on && <span className="text-xs text-warning">{t('외부 모델에 안 보내요')}</span>}
                        {d.scope !== 'personal' && <span className="rounded-md bg-muted px-2 py-0.5 text-xs text-muted-foreground">{t('{n}등급', { n: d.security_grade })}</span>}
                      </label>
                    </li>
                  )
                })}
                {!shown.length && <li className="px-4 py-8 text-center text-sm text-muted-foreground">
                  {q || category !== 'all' ? t('맞는 문서가 없어요.') : t(EMPTY_TAB[tab])}
                </li>}
              </ul>
            </div>
          )}
        </>
      )}
      </div>
    </div>
  )
}

// agentId 를 주면 (에이전트 빌더) 내가 볼 수 있는 게시 에이전트도 서브에이전트로 고를 수 있다. 템플릿에는 기본 서브에이전트만 넣는다
export function TeamStep({ spec, catalog, onChange, agentId }: StepProps & { agentId?: number }) {
  const t = useT()
  const toolName = (id: string) => catalog.tools.find((tool) => tool.id === id)?.display_name ?? id
  return (
    <div className="space-y-6">
    {agentId != null && <PublishedAgents spec={spec} catalog={catalog} onChange={onChange} agentId={agentId} />}
    <section className="space-y-2.5">
    {agentId != null && <h3 className="text-sm font-bold">{t('기본 서브에이전트')}</h3>}
    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
      {catalog.subagents.map((s) => (
        <Choice key={s.id} tone="success" on={spec.subagents.includes(s.id)} onClick={() => onChange({ ...spec, subagents: toggle(spec.subagents, s.id) })}>
          <div className="flex items-center gap-3 pr-7">
            <span className={cn('grid size-10 shrink-0 place-items-center rounded-[10px] bg-current/10', mateTone(catalog, s.id))}>
              <SubagentIcon sub={s} catalog={catalog} className="size-5" />
            </span>
            <span className="min-w-0 truncate text-[15px] font-bold">{s.label}</span>
          </div>
          <p className="mt-2.5 text-xs text-muted-foreground">{s.description}</p>
          <div className="mt-2 flex flex-wrap gap-1">
            {s.tools.map((id) => <span key={id} className="rounded bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">{toolName(id)}</span>)}
            {!s.tools.length && <span className="rounded bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">{t('도구 없이 글만 써요')}</span>}
          </div>
        </Choice>
      ))}
    </div>
    </section>
    </div>
  )
}

// 게시된 에이전트를 서브에이전트로 쓰기. 고를 때의 최신 버전으로 고정하고, 새 버전이 나오면 눌러서 바꾼다
function PublishedAgents({ spec, catalog, onChange, agentId }: StepProps & { agentId: number }) {
  const t = useT()
  const [query, setQuery] = useState('')
  const all = catalog.published_agents.filter((a) => a.id !== agentId)
  const refs = spec.subagents.filter((s) => typeof s !== 'string')
  const refOf = (a: PublishedAgentOption) => refs.find((r) => r.agent_id === a.id)
  const q = query.trim().toLowerCase()
  const shown = all.filter((a) => !q || [a.name, a.description, a.creator_name].some((v) => v?.toLowerCase().includes(q)))
    .sort((a, b) => Number(!!refOf(b)) - Number(!!refOf(a)) || Number(b.mine) - Number(a.mine))
  const without = (id: number) => spec.subagents.filter((s) => typeof s === 'string' || s.agent_id !== id)
  const choose = (a: PublishedAgentOption) => {
    // 이름으로 부르므로 겹치면 번호를 붙인다
    const taken = without(a.id).map((s) => (typeof s === 'string' ? s : s.name))
    onChange({ ...spec, subagents: [...without(a.id), { agent_id: a.id, version_no: a.latest_version_no, name: taken.includes(a.name) ? `${a.name} #${a.id}` : a.name }] })
  }
  const gone = refs.filter((r) => !all.some((a) => a.id === r.agent_id))
  if (!all.length && !gone.length) return null
  return (
    <section className="space-y-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-bold">{t('게시한 에이전트')}</h3>
        <p className="min-w-0 flex-1 text-xs text-muted-foreground">{t('이미 만들어 둔 에이전트에게 일을 맡겨요. 고른 버전으로 고정돼요.')}</p>
        {all.length > 6 && <Input className="h-8 w-52" value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t('에이전트 찾기')} aria-label={t('에이전트 찾기')} />}
      </div>
      {gone.map((r) => (
        <div key={r.agent_id} className="flex items-center gap-2 rounded-lg bg-warning/10 px-3 py-2 text-xs text-warning">
          <span className="min-w-0 flex-1">{t("'{name}'은(는) 지워졌거나 더는 볼 수 없는 에이전트예요. 이대로는 실행할 수 없어요.", { name: r.name ?? `#${r.agent_id}` })}</span>
          <Button size="sm" variant="outline" onClick={() => onChange({ ...spec, subagents: without(r.agent_id) })}>{t('빼기')}</Button>
        </div>
      ))}
      <div className="grid max-h-80 gap-3 overflow-y-auto p-0.5 sm:grid-cols-2 xl:grid-cols-3">
        {shown.map((a) => {
          const ref = refOf(a)
          return (
            <div key={a.id} className="grid content-start gap-1.5">
              <Choice tone="success" on={!!ref} disabled={!ref && !a.subagent_ok} onClick={() => (ref ? onChange({ ...spec, subagents: without(a.id) }) : choose(a))}>
                <div className="truncate pr-7 text-[15px] font-bold">{a.name}</div>
                <p className="mt-0.5 text-[11px] text-muted-foreground">{[a.mine ? t('내 것') : a.creator_name, t(SCOPE[a.scope]), `v${ref?.version_no ?? a.latest_version_no}`].join(' · ')}</p>
                <p className="mt-2 line-clamp-2 text-xs text-muted-foreground">{a.subagent_ok ? a.description || t('설명이 없어요.') : t('다른 에이전트를 쓰고 있어 서브에이전트로 고를 수 없어요.')}</p>
              </Choice>
              {ref && a.subagent_ok && ref.version_no < a.latest_version_no && (
                <Button size="sm" variant="ghost" className="h-7 justify-self-start text-xs" onClick={() => choose(a)}>{t('최신 v{n}로 바꾸기', { n: a.latest_version_no })}</Button>
              )}
            </div>
          )
        })}
        {!shown.length && <p className="col-span-full py-6 text-center text-sm text-muted-foreground">{t('맞는 에이전트가 없어요.')}</p>}
      </div>
    </section>
  )
}

const PARAM_LABEL: Record<string, string> = { tool_name: '어떤 도구', run_limit: '한 번 답할 때 최대 몇 번' }

export function SafetyStep({ spec, catalog, onChange }: StepProps) {
  const t = useT()
  const setParam = (choice: MiddlewareChoice, p: string, value: string) => {
    const params = { ...choice.params }
    if (value === '') delete params[p]
    else params[p] = /^\d+$/.test(value) ? Number(value) : value
    setMw(choice.key, { ...choice, params })
  }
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
              {m.description && <p className="mt-0.5 truncate text-xs text-muted-foreground" title={m.description}>{m.description}</p>}
            </Choice>
            {choice && m.params.length > 0 && (
              <div className="mt-2 grid grid-cols-2 gap-2 px-4">
                {m.params.map((p) => (
                  <div key={p} className="space-y-1">
                    <Label className="text-xs">{t(PARAM_LABEL[p] ?? p)}</Label>
                    {p === 'tool_name' ? (
                      <Select value={String(choice.params[p] ?? '*')} onValueChange={(v) => setParam(choice, p, v === '*' ? '' : v)}>
                        <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
                        <SelectContent>
                          <SelectItem value="*">{t('모든 도구 합쳐서')}</SelectItem>
                          {catalog.tools.filter((tool) => spec.tools.includes(tool.id)).map((tool) =>
                            <SelectItem key={tool.id} value={tool.id}>{tool.display_name}</SelectItem>)}
                        </SelectContent>
                      </Select>
                    ) : (
                      <Input inputMode={p.endsWith('limit') ? 'numeric' : undefined} placeholder={p.endsWith('limit') ? t('예: 5') : undefined}
                        value={String(choice.params[p] ?? '')} onChange={(e) => setParam(choice, p, e.target.value)} />
                    )}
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
