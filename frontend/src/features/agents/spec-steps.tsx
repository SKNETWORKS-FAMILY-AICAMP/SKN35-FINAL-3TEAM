// 딥에이전트 설정(AgentSpec)을 한 단계씩 고르는 조각들과, 지금 구성을 보여 주는 미리보기 카드.
// 고를 수 있는 값은 모두 카탈로그(GET /api/catalog)에서 온다.
import { Check, Search } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import type { AgentSpec, Catalog, MiddlewareChoice, ToolEffect } from '@/api/types'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { cn } from '@/lib/utils'

export type StepKey = 'role' | 'model' | 'tools' | 'team' | 'safety' | 'test'

export const STEPS: { key: StepKey; title: string; sub?: string; question: string; hint: string; filled?: (s: AgentSpec) => boolean }[] = [
  { key: 'role', title: '역할', sub: '지시문', question: '어떤 일을 맡길까요?', hint: '에이전트가 할 일과 꼭 지킬 규칙을 적어요.', filled: (s) => !!s.system_prompt.trim() },
  { key: 'model', title: '두뇌', sub: '모델', question: '어떤 모델로 생각할까요?', hint: '다루는 문서 등급에 따라 골라요. 나중에 바꿀 수 있어요.', filled: (s) => !!s.model_id },
  { key: 'tools', title: '도구', sub: '툴', question: '어떤 도구를 직접 쓸까요?', hint: '쓰기·발송 도구는 실행 전에 승인을 받아요.', filled: (s) => s.tools.length > 0 },
  { key: 'team', title: '팀원', sub: '서브에이전트', question: '누구에게 일을 나눠 맡길까요?', hint: '서브에이전트는 메인 에이전트의 팀원이에요. 맡길 일이 있는 팀원만 고르세요.', filled: (s) => s.subagents.length > 0 },
  { key: 'safety', title: '안전장치', sub: '미들웨어', question: '안전장치를 더할까요?', hint: '권한 검사·문서 등급·개인정보 가리기·쓰기 전 승인은 늘 켜져 있어요. 여기서는 더할 것만 골라요.', filled: (s) => s.middleware.length > 0 },
  { key: 'test', title: '시험·게시', question: '시험해 보고 게시해요', hint: '저장한 초안으로 대화해 봐요. 게시하면 채팅과 워크플로에서 쓸 수 있어요.' },
]

const EFFECT: Record<ToolEffect, string> = { read: '읽기', write: '쓰기', send: '발송' }
const MATE_COLORS = ['bg-chart-1', 'bg-chart-2', 'bg-chart-3', 'bg-chart-4', 'bg-chart-5']
export const mateColor = (catalog: Catalog, id: string) => MATE_COLORS[Math.max(0, catalog.subagents.findIndex((s) => s.id === id)) % MATE_COLORS.length]

const toggle = (list: string[], id: string) => (list.includes(id) ? list.filter((x) => x !== id) : [...list, id])

type StepProps = { spec: AgentSpec; catalog: Catalog; onChange: (s: AgentSpec) => void }

function Choice({ on, tone = 'primary', className, onClick, children }: {
  on: boolean; tone?: 'primary' | 'success'; className?: string; onClick: () => void; children: ReactNode
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        'relative rounded-xl border bg-card p-4 text-left transition hover:border-input hover:shadow-md',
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
        <Label>지시문</Label>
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
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      {catalog.models.map((m) => (
        <Choice key={m.id} on={m.id === modelId} onClick={() => onChange({ ...spec, model_id: m.id })}>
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
  )
}

const NO_CATEGORY = '기타'

// 도구: 검색 + 업무 분류별 묶음. 쓰기·발송 도구는 '승인' 표시 (실행 전에 승인을 받는다)
export function ToolsStep({ spec, catalog, onChange }: StepProps) {
  const [query, setQuery] = useState('')
  const q = query.trim().toLowerCase()
  const shown = catalog.tools.filter((t) => !q || [t.display_name, t.id, t.description, t.category].some((v) => v?.toLowerCase().includes(q)))
  const groups = [...new Set(shown.map((t) => t.category ?? NO_CATEGORY))]
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <div className="relative w-72">
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input className="pl-9" placeholder="도구 이름·설명으로 검색" value={query} onChange={(e) => setQuery(e.target.value)} />
        </div>
        <span className="text-[13px] text-muted-foreground">고른 도구 <b className="text-foreground">{spec.tools.length}</b>개 · 쓰기·발송 도구는 실행 전에 승인을 받아요</span>
      </div>
      {!shown.length && <p className="py-6 text-center text-sm text-muted-foreground">'{query}' 에 맞는 도구가 없어요.</p>}
      {groups.map((group) => (
        <div key={group} className="space-y-2">
          <div className="text-sm font-semibold">{group}</div>
          <div className="grid grid-cols-2 gap-2 lg:grid-cols-3">
            {shown.filter((t) => (t.category ?? NO_CATEGORY) === group).map((t) => (
              <Choice key={t.id} on={spec.tools.includes(t.id)} className="rounded-lg px-3 py-2.5 pr-9 text-sm" onClick={() => onChange({ ...spec, tools: toggle(spec.tools, t.id) })}>
                <span className="flex items-center gap-1.5 font-semibold">
                  {t.display_name}
                  {t.effect !== 'read' && <span className="rounded bg-warning/10 px-1.5 text-[11px] font-semibold text-warning">{EFFECT[t.effect]} · 승인</span>}
                </span>
                {t.description && <span className="mt-0.5 block text-xs text-muted-foreground">{t.description}</span>}
              </Choice>
            ))}
          </div>
        </div>
      ))}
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
  const guarded = tools.filter((t) => t.needs_approval).length
  const mw = catalog.middleware.filter((m) => spec.middleware.some((x) => x.key === m.key))
  return (
    <div>
      <SummaryRow onClick={() => onStep('model')} label="두뇌">{model?.label ?? '-'}</SummaryRow>
      <SummaryRow onClick={() => onStep('team')} label="팀원">
        {mates.length ? (
          <span className="flex items-center justify-end gap-1.5">
            <span className="flex">{mates.map((s) => <i key={s.id} className={cn('-ml-1 size-5 rounded-md border-2 border-card', mateColor(catalog, s.id))} />)}</span>
            {mates.map((s) => s.label).join(', ')}
          </span>
        ) : <span className="font-normal text-muted-foreground">없음</span>}
      </SummaryRow>
      <SummaryRow onClick={() => onStep('tools')} label="도구">{tools.length}개{guarded > 0 && ` · 승인 ${guarded}`}</SummaryRow>
      <SummaryRow onClick={() => onStep('safety')} label="안전장치">{mw.length ? mw.map((m) => m.label).join(', ') : <span className="font-normal text-muted-foreground">기본만</span>}</SummaryRow>
    </div>
  )
}
