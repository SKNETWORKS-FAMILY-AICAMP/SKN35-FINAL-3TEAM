// 고른 노드의 설정 패널. 노드 종류마다 칸이 다르다. 아무 노드도 안 골랐으면 사용법을 보인다.
// 자주 쓰는 칸만 펼쳐 두고, 버전 고정·실패 처리·기한 같은 칸은 '고급 설정'에 접어 둔다.
// 이름 칸(출력 변수, 결과 값)은 추가할 때 기본 이름(value·result …)을 채워 둔다.
// 실행할 때 받을 값은 필요한 단계에서 바로 만들고(AskContext), 시작 단계에서는 모아서 이름을 고치거나 뺀다.
import { useQuery } from '@tanstack/react-query'
import { ChevronRight, Plus, Trash2, X } from 'lucide-react'
import { useRef, useState } from 'react'
import { api } from '@/api/client'
import type { AgentNodeData, AgentSummary, ConditionOp, FieldDef, JoinWait, KeyValue, LoopNodeData, RunPolicy, ToolOption, ToolParam, UserRef, WorkflowSummary } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { AskContext, AskForm, ValueText } from './value-text'
import { Textarea } from '@/components/ui/textarea'
import { useT } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { AgentPreview } from './agent-preview'
import { FIELD_TYPES, INPUT_TYPES, kindOf, nextKey, OPS, pathText, type FlowNode } from './nodes'
import { useAgentOrigin } from './palette'
import { ToolPicker } from './tool-picker'

const { file: _file, ...COMPARABLE } = INPUT_TYPES // 분기에서 비교할 수 있는 값
const SELF = 'self' // 승인자·받는 사람 = 실행한 사람
const ON_ERROR = { stop: '실행 멈춤', continue: '다음 단계로 계속' } as const
const MAX_RETRY = 5 // 서버(RunPolicy.retry)가 받는 가장 큰 값
const CHANNELS = { inbox: '알림함', mail: '메일' } as const
// 도구 인자 타입마다 무엇을 적으면 되는지 (글은 따로 안내하지 않는다)
const PARAM_HINT: Record<string, string> = {
  number: '숫자', integer: '정수', boolean: 'true 또는 false', array: '여러 개는 쉼표나 줄바꿈으로 나눠요', object: '묶음 · 예: {"이름": "값"}',
}
export type Var = { path: string; label: string; type: FieldDef['type'] }

const ITEM = '{{item}}' // 반복할 때 지금 항목이 들어갈 자리
const NO_TASK = '시킬 일을 적어 주세요. 비어 있으면 워크플로를 실행할 수 없어요.'

// error 가 있으면 이름을 빨갛게 하고 안내 아래에 오류를 덧붙인다 (안내는 늘 보여 무엇을 적을지 알 수 있게)
function Field({ label, hint, error, children }: { label: React.ReactNode; hint?: string; error?: string; children: React.ReactNode }) {
  const t = useT()
  return (
    <div className="space-y-1.5">
      <Label className={cn('text-xs', error && 'text-destructive')}>{typeof label === 'string' ? t(label) : label}{error && <span aria-hidden> *</span>}</Label>
      {children}
      {hint && <p className="text-xs text-muted-foreground">{t(hint)}</p>}
      {error && <p role="alert" className="text-xs text-destructive">{t(error)}</p>}
    </div>
  )
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  const t = useT()
  return (
    <section className="space-y-3 border-t px-4 py-4 first:border-t-0">
      <h3 className="text-xs font-semibold text-strong">{t(title)}</h3>
      {children}
    </section>
  )
}

// 접어 두는 고급 설정 (기본은 닫힘). summary: 펴지 않아도 지금 설정을 알 수 있는 한 줄
function Advanced({ summary, children }: { summary: string; children: React.ReactNode }) {
  const t = useT()
  return (
    <details className="group border-t">
      <summary className="flex cursor-pointer list-none items-center gap-1 px-4 py-3 text-xs font-semibold text-muted-foreground hover:text-foreground">
        <ChevronRight className="size-3.5 shrink-0 transition group-open:rotate-90" />{t('고급 설정')}
        <span className="ml-auto truncate font-normal group-open:hidden">{summary}</span>
      </summary>
      <div className="space-y-4 px-4 pb-4">{children}</div>
    </details>
  )
}

// {{변수}} 를 넣을 수 있는 글 칸. 앞 단계 값은 칩으로 보이고, '{' 나 아래 버튼으로 골라 넣는다
function Template({ value, onChange, vars, rows, placeholder, invalid }: { value: string; onChange: (v: string) => void; vars: Var[]; rows?: number; placeholder?: string; invalid?: boolean }) {
  return <ValueText value={value} onChange={onChange} options={vars} rows={rows} placeholder={placeholder} invalid={invalid} />
}

const keyOf = (s: string) => s.replace(/\W/g, '_')

function FieldsEditor({ fields, onChange, base, addLabel = '추가' }: { fields: FieldDef[]; onChange: (f: FieldDef[]) => void; base: string; addLabel?: string }) {
  const t = useT()
  const set = (i: number, f: Partial<FieldDef>) => onChange(fields.map((x, j) => (j === i ? { ...x, ...f } : x)))
  return (
    <div className="space-y-2">
      {fields.map((f, i) => (
        <div key={i} className="space-y-1 rounded-lg border bg-background p-2">
          <div className="flex gap-1">
            <Input className="h-7 font-mono text-xs" aria-label={t('이름 (영문)')} placeholder={t('이름 (영문)')} value={f.key} onChange={(e) => set(i, { key: keyOf(e.target.value) })} />
            <Select value={f.type} onValueChange={(v) => set(i, { type: v as FieldDef['type'] })}>
              <SelectTrigger size="sm" className="w-28"><SelectValue /></SelectTrigger>
              <SelectContent>{Object.entries(FIELD_TYPES).map(([k, v]) => <SelectItem key={k} value={k}>{t(v)}</SelectItem>)}</SelectContent>
            </Select>
            <Button size="icon-sm" variant="ghost" aria-label={t('빼기')} onClick={() => onChange(fields.filter((_, j) => j !== i))}><X /></Button>
          </div>
          <Input className="h-7" placeholder={t('무슨 값인지 (예: 고객 문의 내용)')} value={f.description} onChange={(e) => set(i, { description: e.target.value })} />
        </div>
      ))}
      <Button size="sm" variant="outline" onClick={() => onChange([...fields, { key: nextKey(base, fields.map((f) => f.key)), type: 'string', description: '' }])}>
        <Plus /> {t(addLabel)}
      </Button>
    </div>
  )
}

// 시작 단계: 실행할 때 받을 값을 모아 본다. 코드에서 쓰는 이름(key)은 자동으로 정하고 보이지 않는다 → 이름을 바꿔도 쓰는 단계가 끊어지지 않는다
function InputsEditor({ fields, usedBy, onChange, onAdd }: { fields: FieldDef[]; usedBy: (key: string) => string[]; onChange: (f: FieldDef[]) => void; onAdd: () => void }) {
  const t = useT()
  const set = (i: number, f: Partial<FieldDef>) => onChange(fields.map((x, j) => (j === i ? { ...x, ...f } : x)))
  return (
    <div className="space-y-2">
      {fields.map((f, i) => {
        const steps = usedBy(f.key)
        return (
          <div key={f.key} className="space-y-1 rounded-lg border bg-background p-2">
            <div className="flex gap-1">
              <Input className="h-7" aria-label={t('값 이름')} placeholder={t('이름 (예: 거래처 이름)')} value={f.description} onChange={(e) => set(i, { description: e.target.value })} />
              <Select value={f.type} onValueChange={(v) => set(i, { type: v as FieldDef['type'] })}>
                <SelectTrigger size="sm" className="w-28 shrink-0" aria-label={t('값 종류')}><SelectValue /></SelectTrigger>
                <SelectContent>{Object.entries(INPUT_TYPES).map(([k, v]) => <SelectItem key={k} value={k}>{t(v)}</SelectItem>)}</SelectContent>
              </Select>
              <Button size="icon-sm" variant="ghost" aria-label={t('빼기')} onClick={() => onChange(fields.filter((_, j) => j !== i))}><X /></Button>
            </div>
            <p className="px-0.5 text-xs text-muted-foreground">
              {!f.description.trim() && `${t("이름이 비어 있어 '{key}'로 보여요.", { key: f.key })} `}
              {steps.length ? t('쓰는 단계: {list}', { list: steps.join(', ') }) : t('아직 쓰는 단계가 없어요.')}
            </p>
          </div>
        )
      })}
      <Button size="sm" variant="outline" onClick={onAdd}><Plus /> {t('받을 값 추가')}</Button>
    </div>
  )
}

// 이름 = 값(템플릿) 목록
function PairsEditor<P extends KeyValue>({ pairs, onChange, vars, make, extra, base }: {
  pairs: P[]; onChange: (p: P[]) => void; vars: Var[]; make: (key: string) => P; extra?: (p: P, set: (x: Partial<P>) => void) => React.ReactNode; base: string
}) {
  const t = useT()
  const set = (i: number, x: Partial<P>) => onChange(pairs.map((p, j) => (j === i ? { ...p, ...x } : p)))
  return (
    <div className="space-y-2">
      {pairs.map((p, i) => (
        <div key={i} className="space-y-1 rounded-lg border bg-background p-2">
          <div className="flex gap-1">
            <Input className="h-7 font-mono text-xs" aria-label={t('이름 (영문)')} placeholder={t('이름 (영문)')} value={p.key} onChange={(e) => set(i, { key: keyOf(e.target.value) } as Partial<P>)} />
            {extra?.(p, (x) => set(i, x))}
            <Button size="icon-sm" variant="ghost" aria-label={t('빼기')} onClick={() => onChange(pairs.filter((_, j) => j !== i))}><X /></Button>
          </div>
          <Template value={p.value} onChange={(value) => set(i, { value } as Partial<P>)} vars={vars} placeholder={t('값을 적거나 앞 단계 값을 넣어요')} />
        </div>
      ))}
      <Button size="sm" variant="outline" onClick={() => onChange([...pairs, make(nextKey(base, pairs.map((p) => p.key)))])}><Plus /> {t('추가')}</Button>
    </div>
  )
}

// 도구 인자: 도구가 받는 인자마다 이름이 정해진 칸을 보인다 (필수 먼저). 값만 채우면 되고, 비운 선택 인자는 넘기지 않는다.
function ToolArgs({ tool, args, vars, onChange }: { tool: ToolOption; args: KeyValue[]; vars: Var[]; onChange: (a: KeyValue[]) => void }) {
  const t = useT()
  const params = [...(tool.params ?? [])].sort((a, b) => Number(b.required) - Number(a.required))
  const known = new Set(params.map((p) => p.name))
  const others = args.filter((a) => !known.has(a.key)) // 도구가 모르는 인자 (예전에 적은 것)
  const valueOf = (name: string) => args.find((a) => a.key === name)?.value ?? ''
  const setValue = (name: string, value: string) => onChange([
    ...params.map((p) => ({ key: p.name, value: p.name === name ? value : valueOf(p.name) })).filter((a) => a.value !== ''),
    ...others,
  ])
  if (!tool.params) return <PairsEditor pairs={args} vars={vars} onChange={onChange} make={(key) => ({ key, value: '' })} base="arg" />
  if (!params.length && !others.length) return <p className="text-xs text-muted-foreground">{t('이 도구는 넘길 값이 없어요.')}</p>
  const label = (p: ToolParam) => (
    <span className="flex items-baseline gap-1.5">
      <span className="font-mono">{p.name}</span>
      <span className="font-normal text-muted-foreground">{p.required ? t('필수') : t('선택')}</span>
    </span>
  )
  const hint = (p: ToolParam) => [p.description, PARAM_HINT[p.type] && t(PARAM_HINT[p.type])].filter(Boolean).join(' · ')
  return (
    <div className="space-y-3">
      {params.map((p) => (
        <Field key={p.name} label={label(p)} hint={hint(p)} error={p.required && !valueOf(p.name).trim() ? '꼭 채워야 해요.' : undefined}>
          {p.enum?.length ? (
            <Select value={valueOf(p.name)} onValueChange={(v) => setValue(p.name, v)}>
              <SelectTrigger size="sm" className="w-full"><SelectValue placeholder={t('고르기')} /></SelectTrigger>
              <SelectContent>{p.enum.map((v) => <SelectItem key={String(v)} value={String(v)}>{String(v)}</SelectItem>)}</SelectContent>
            </Select>
          ) : (
            <Template value={valueOf(p.name)} vars={vars} onChange={(v) => setValue(p.name, v)} rows={p.type === 'array' || p.type === 'object' ? 2 : undefined}
              invalid={p.required && !valueOf(p.name).trim()} />
          )}
        </Field>
      ))}
      {others.length > 0 && (
        <Field label="도구가 모르는 인자" hint="이 도구에 없는 이름이라 실행할 때 오류가 날 수 있어요. 필요 없으면 빼 주세요.">
          <PairsEditor pairs={others} vars={vars} base="arg" make={(key) => ({ key, value: '' })}
            onChange={(next) => onChange([...params.map((p) => ({ key: p.name, value: valueOf(p.name) })).filter((a) => a.value !== ''), ...next])} />
        </Field>
      )}
    </div>
  )
}

const ASK = 'ask' // 목록 끝의 '실행할 때 물어보기'

// ask: 실행할 때 물어볼 값도 여기서 만들 수 있다 (목록이 필요한 반복에는 쓰지 않는다)
function ValuePicker({ value, vars, onChange, placeholder = '값 고르기', ask }: { value: string; vars: Var[]; onChange: (v: string) => void; placeholder?: string; ask?: boolean }) {
  const t = useT()
  const [asking, setAsking] = useState(false)
  const toForm = useRef(false) // 목록이 닫히며 커서를 도로 가져가지 않게
  // 목록에 없는 값(예: 툴 결과 안쪽 경로)도 고른 값이 비어 보이지 않게 그대로 보여 준다
  const shown = value && !vars.some((f) => f.path === value) ? [...vars, { path: value, label: pathText(value, t), type: 'string' as const }] : vars
  if (asking) return <AskForm types={COMPARABLE} onDone={(path) => { setAsking(false); onChange(path) }} onCancel={() => setAsking(false)} />
  return (
    <Select value={value} onValueChange={(v) => { toForm.current = v === ASK; if (v === ASK) setAsking(true); else onChange(v) }}>
      <SelectTrigger size="sm" className="w-full"><SelectValue placeholder={t(placeholder)} /></SelectTrigger>
      <SelectContent onCloseAutoFocus={(e) => { if (toForm.current) e.preventDefault() }}>
        {shown.map((f) => <SelectItem key={f.path} value={f.path}>{f.label}</SelectItem>)}
        {ask && <SelectItem value={ASK} className="text-primary">{t('+ 실행할 때 물어보기')}</SelectItem>}
      </SelectContent>
    </Select>
  )
}

const asValue = (s: string) => (s.trim() !== '' && Number.isFinite(Number(s)) ? Number(s) : s)

// type: 비교할 값의 종류. 참/거짓은 글로 적지 않고 고른다
function OpValue({ op, value, type, onOp, onValue }: {
  op: ConditionOp; value: unknown; type?: FieldDef['type']; onOp: (o: ConditionOp) => void; onValue: (v: string | number | boolean) => void
}) {
  const t = useT()
  // 숫자로 저장하되 칸에는 적은 그대로 보인다 ('3.' 을 곧바로 3 으로 바꾸면 소수점을 적을 수 없다)
  const [typed, setTyped] = useState(String(value))
  const ops = Object.entries(OPS).filter(([k]) => type !== 'boolean' || ['eq', 'ne', op].includes(k))
  return (
    <>
      <Select value={op} onValueChange={(v) => onOp(v as ConditionOp)}>
        <SelectTrigger size="sm" className="w-32"><SelectValue /></SelectTrigger>
        <SelectContent>{ops.map(([k, v]) => <SelectItem key={k} value={k}>{t(v)}</SelectItem>)}</SelectContent>
      </Select>
      {type === 'boolean' ? (
        <Select value={String(value)} onValueChange={(v) => onValue(v === 'true')}>
          <SelectTrigger size="sm" className="flex-1" aria-label={t('비교할 값')}><SelectValue placeholder={t('고르기')} /></SelectTrigger>
          <SelectContent>
            <SelectItem value="true">{t('참')}</SelectItem>
            <SelectItem value="false">{t('거짓')}</SelectItem>
          </SelectContent>
        </Select>
      ) : (
        <Input className="h-7" placeholder={t(op === 'in' || op === 'not_in' ? '쉼표로 나눠요 (예: A, B)' : '비교할 값')} value={asValue(typed) === value ? typed : String(value)}
          onChange={(e) => { setTyped(e.target.value); onValue(asValue(e.target.value)) }} />
      )}
    </>
  )
}

function RunPolicyFields({ data, onChange }: { data: RunPolicy; onChange: (p: RunPolicy) => void }) {
  const t = useT()
  return (
    <Field label="실패했을 때" hint="정한 횟수만큼 다시 해 보고, 그래도 안 되면 고른 대로 해요.">
      <div className="flex gap-1">
        <Input type="number" min={0} max={MAX_RETRY} className="h-8 w-20" value={data.retry ?? 0} onChange={(e) => onChange({ retry: Math.min(MAX_RETRY, Math.max(0, Math.trunc(Number(e.target.value)))) })} />
        <span className="self-center text-xs whitespace-nowrap text-muted-foreground">{t('번 다시')}</span>
        <Select value={data.on_error ?? 'stop'} onValueChange={(v) => onChange({ on_error: v as RunPolicy['on_error'] })}>
          <SelectTrigger size="sm" className="flex-1"><SelectValue /></SelectTrigger>
          <SelectContent>{Object.entries(ON_ERROR).map(([k, v]) => <SelectItem key={k} value={k}>{t(v)}</SelectItem>)}</SelectContent>
        </Select>
      </div>
    </Field>
  )
}

// 정한 시각까지 기다리기: 달력에서 고르거나, 앞 단계가 낸 시각을 쓴다
function UntilField({ value, vars, onChange }: { value: string; vars: Var[]; onChange: (v: string) => void }) {
  const t = useT()
  const [byStep, setByStep] = useState(value.includes('{{'))
  return (
    <Field label="시각" hint={byStep ? '앞 단계가 낸 시각이에요 (예: 2027-01-02T09:00, 한국 시간).' : '한국 시간이에요.'}>
      {byStep ? <Template value={value} vars={vars} onChange={onChange} />
        : <Input type="datetime-local" className="h-8" value={value.slice(0, 16)} onChange={(e) => onChange(e.target.value)} />}
      <button type="button" className="text-xs text-primary hover:underline" onClick={() => { setByStep(!byStep); onChange('') }}>{t(byStep ? '달력에서 고르기' : '앞 단계 값으로 정하기')}</button>
    </Field>
  )
}

export function Inspector({ node, before, inputs, usedBy, newInput, agents, users, tools, workflows, vars, triggers, onNode, onConvert, onInputs, onDelete }: {
  node: FlowNode
  before?: string[] // 선이 둘 이상 모이는 단계일 때 앞 단계 이름들
  inputs: FieldDef[]
  usedBy: (key: string) => string[] // 그 실행 입력을 쓰는 단계 이름
  newInput: (name: string, type: FieldDef['type']) => FieldDef // 겹치지 않는 key 를 정해 준다
  agents: AgentSummary[]
  users: UserRef[]
  tools: ToolOption[]
  workflows: WorkflowSummary[] // 하위 워크플로로 부를 수 있는 것 (지금 워크플로 제외, 게시된 것)
  vars: Var[] // 이 노드 앞에서 만들어진 값 (실행 입력 + 앞 노드 출력)
  triggers: React.ReactNode // 시작 노드에 보일 트리거 설정
  onNode: (data: FlowNode['data']) => void
  onConvert: (type: 'agent' | 'loop', data: AgentNodeData | LoopNodeData) => void // 에이전트 단계 ↔ 반복 (같은 칸, 반복 스위치)
  onInputs: (f: FieldDef[]) => void
  onDelete: () => void
}) {
  const t = useT()
  const originOf = useAgentOrigin()
  const agentId = node?.type === 'agent' || node?.type === 'loop' ? node.data.agent_id : null
  const versions = useQuery({ queryKey: ['agent-versions', agentId], queryFn: () => api.agents.versions(agentId!), enabled: !!agentId }).data ?? []
  const subId = node?.type === 'subworkflow' ? node.data.workflow_id : ''
  const sub = useQuery({ queryKey: ['workflow', subId], queryFn: () => api.workflows.get(subId), enabled: !!subId }).data
  // 넘길 값은 지금 초안이 아니라 고정한 버전이 받는 값이다
  const subInputs = node.type === 'subworkflow' ? sub?.releases.find((x) => x.release_no === node.data.release_no)?.inputs : undefined

  const k = kindOf(node.type)
  const set = (p: Partial<FlowNode['data']>) => onNode({ ...node.data, ...p } as FlowNode['data'])
  const comparable = vars.filter((v) => v.type !== 'file')
  const typeOf = (path: string) => vars.find((v) => v.path === path)?.type
  // 고른 것의 이름을 단계 이름으로 쓴다. 직접 적은 이름은 그대로 둔다
  const labelFor = (before: string | undefined, next: string) => ([before, k.label, ''].includes(node.data.label.trim()) ? next : node.data.label)
  const policyText = (d: RunPolicy) => t(d.on_error === 'continue' ? '다시 시도 {n}번 · 실패해도 계속' : '다시 시도 {n}번 · 실패하면 멈춤', { n: d.retry ?? 0 })

  const agentPicker = (d: { agent_id: number }) => (
    <Field label="에이전트" hint="게시된 에이전트만 고를 수 있어요.">
      <Select value={String(d.agent_id)} onValueChange={(v) => {
        const a = agents.find((x) => x.id === Number(v))!
        set({ agent_id: a.id, version_no: a.latest_version_no!, label: labelFor(agents.find((x) => x.id === d.agent_id)?.name, a.name) })
      }}>
        <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
        <SelectContent>{agents.map((a) => <SelectItem key={a.id} value={String(a.id)}>{a.name} <span className="text-xs text-muted-foreground">{originOf(a)}</span></SelectItem>)}</SelectContent>
      </Select>
    </Field>
  )
  const versionPicker = (d: { version_no: number }) => (
    <Field label="에이전트 버전" hint="고른 버전으로만 돌아요. 에이전트를 새로 게시해도 여기서 바꾸기 전까지는 그대로예요.">
      <Select value={String(d.version_no)} onValueChange={(v) => set({ version_no: Number(v) })}>
        <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
        <SelectContent>
          {(versions.length ? versions : [{ version_no: d.version_no, note: null }]).map((v) => (
            <SelectItem key={v.version_no} value={String(v.version_no)}>v{v.version_no}{v.note ? ` · ${v.note}` : ''}</SelectItem>
          ))}
        </SelectContent>
      </Select>
    </Field>
  )
  const tool = node.type === 'tool' ? tools.find((o) => o.id === node.data.tool_id) : undefined
  const addInput = (name: string, type: FieldDef['type']) => {
    const field = newInput(name, type)
    onInputs([...inputs, field])
    return `input.${field.key}`
  }

  return (
    <AskContext value={{ inputs, add: addInput }}>
    <div className="pb-4">
      <Section title="기본">
        <p className="text-xs text-muted-foreground">{t(k.hint)}</p>
        <Field label="단계 이름" hint="캔버스와 실행 결과에 보이는 이름이에요. 직접 적은 이름은 에이전트나 도구를 바꿔도 그대로 남아요.">
          <Input value={node.data.label} onChange={(e) => set({ label: e.target.value })} />
        </Field>
        {before && (
          <Field label="앞 단계 기다리기" hint={node.data.wait === 'any' ? '늦게 끝난 쪽에서는 다시 실행하지 않아요.' : '분기에서 고르지 않은 쪽은 기다리지 않아요.'}>
            <Select value={node.data.wait ?? 'all'} onValueChange={(v) => set({ wait: v as JoinWait })}>
              <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">{t('모두 끝나면 시작')}</SelectItem>
                <SelectItem value="any">{t('먼저 끝난 갈래로 바로')}</SelectItem>
              </SelectContent>
            </Select>
            <p className="text-xs text-muted-foreground">{t('앞 단계: {list}', { list: before.join(', ') })}</p>
          </Field>
        )}
      </Section>

      {node.type === 'start' && (
        <>
          <Section title="실행할 때 받을 값">
            <p className="text-xs text-muted-foreground">{t("실행할 때마다 달라지는 값만 있으면 돼요. 값을 쓸 단계에서 '실행할 때 물어보기'로 만들면 여기에 모여요.")}</p>
            <InputsEditor fields={inputs} usedBy={usedBy} onChange={onInputs} onAdd={() => addInput('', 'string')} />
          </Section>
          <Section title="언제 실행할까요">
            <p className="text-xs text-muted-foreground">{t('켜 둔 트리거가 없으면 실행 버튼으로만 돌아요.')}</p>
            {triggers}
          </Section>
        </>
      )}

      {node.type === 'end' && (
        <Section title="결과로 내보낼 값">
          <p className="text-xs text-muted-foreground">{t('워크플로 결과예요. 하위 워크플로로 불리면 부른 쪽이 이 값을 받아요.')}</p>
          <PairsEditor pairs={node.data.outputs} vars={vars} onChange={(outputs) => set({ outputs })} make={(key) => ({ key, value: '' })} base="result" />
        </Section>
      )}

      {(node.type === 'agent' || node.type === 'loop') && (() => {
        // 반복은 에이전트 단계의 스위치 하나다. 켜면 반복 칸(loop)으로, 끄면 에이전트 칸으로 바꾼다
        const looping = node.type === 'loop'
        const base = { label: node.data.label, agent_id: node.data.agent_id, version_no: node.data.version_no, outputs: node.data.outputs,
          retry: node.data.retry, on_error: node.data.on_error, wait: node.data.wait }
        const toggle = (on: boolean) => on
          ? onConvert('loop', { ...base, items: '', concurrency: 1, task: node.data.task.includes(ITEM) ? node.data.task : `${node.data.task}${node.data.task ? '\n\n' : ''}${t('항목')}: ${ITEM}` })
          : onConvert('agent', { ...base, task: node.data.task })
        return (
          <>
            <Section title="에이전트에게 시킬 일">
              {agentPicker(node.data)}
              <AgentPreview agentId={node.data.agent_id} versionNo={node.data.version_no} name={agents.find((a) => a.id === node.data.agent_id)?.name}
                latestNo={agents.find((a) => a.id === node.data.agent_id)?.latest_version_no} onLatest={(version_no) => set({ version_no })} />
              <div className="flex items-start gap-3 rounded-lg border bg-background p-3">
                <div className="grid flex-1 gap-0.5">
                  <Label htmlFor={`loop-${node.id}`} className="text-xs">{t('목록 항목마다 반복')}</Label>
                  <p className="text-xs text-muted-foreground">{t('앞 단계의 목록을 받아 항목마다 이 에이전트를 실행하고 결과를 목록(results)으로 모아요.')}</p>
                </div>
                <Switch id={`loop-${node.id}`} checked={looping} onCheckedChange={toggle} />
              </div>
              {node.type === 'loop' && (
                <Field label="반복할 목록" error={node.data.items ? undefined : '반복할 목록을 골라 주세요.'}
                  hint="에이전트가 만든 목록은 그 단계의 '넘길 값'에 목록 종류로 더하면 고를 수 있어요.">
                  <ValuePicker value={node.data.items} vars={vars} onChange={(items) => set({ items })} placeholder="목록 값 고르기" />
                </Field>
              )}
              <Field label={looping ? '항목마다 시킬 일' : '시킬 일'} error={node.data.task.trim() ? undefined : NO_TASK}
                hint={looping ? '{{item}} 자리에 지금 항목이 들어가요.' : '받은 파일을 넣으면 에이전트가 그 파일을 읽을 수 있어요.'}>
                <Template rows={5} value={node.data.task} invalid={!node.data.task.trim()} onChange={(task) => set({ task })}
                  vars={looping ? [{ path: 'item', label: t('지금 항목 (item)'), type: 'string' }, ...vars] : vars}
                  placeholder="예: 아래 문의에 내규를 근거로 답해 줘. 문의: (앞 단계 값 넣기로 고르기)" />
              </Field>
            </Section>
            <Section title={looping ? '항목 하나에서 넘길 값' : '다음 단계로 넘길 값'}>
              <p className="text-xs text-muted-foreground">{looping
                ? t('항목마다 에이전트 답에서 뽑을 값이에요. 뒤 단계는 results(항목별 결과 목록)와 count 를 써요.')
                : t('에이전트 답에서 따로 뽑아 뒤 단계가 쓸 값이에요. 답 전체는 늘 reply 로 넘어가요.')}</p>
              <FieldsEditor fields={node.data.outputs} onChange={(outputs) => set({ outputs })} base="result" addLabel="넘길 값 추가" />
            </Section>
            <Advanced summary={`v${node.data.version_no} · ${policyText(node.data)}`}>
              {versionPicker(node.data)}
              {node.type === 'loop' && (
                <Field label="동시에 실행할 개수">
                  <Input type="number" min={1} max={10} className="h-8" value={node.data.concurrency} onChange={(e) => set({ concurrency: Math.min(10, Math.max(1, Number(e.target.value))) })} />
                </Field>
              )}
              <RunPolicyFields data={node.data} onChange={set} />
            </Advanced>
          </>
        )
      })()}

      {node.type === 'approval' && (
        <>
          <Section title="누가 승인할까요">
            <Field label="승인자">
              <Select value={node.data.approver_user_id == null ? SELF : String(node.data.approver_user_id)}
                onValueChange={(v) => set({ approver_user_id: v === SELF ? null : Number(v) })}>
                <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={SELF}>{t('실행한 사람')}</SelectItem>
                  {users.map((u) => <SelectItem key={u.id} value={String(u.id)}>{u.name} · {u.dept_name}</SelectItem>)}
                </SelectContent>
              </Select>
            </Field>
            <Field label="승인자에게 보일 설명" hint="무엇을 보고 결정하면 되는지 적어요.">
              <Template rows={3} value={node.data.message} vars={vars} onChange={(message) => set({ message })} />
            </Field>
          </Section>
          <Advanced summary={node.data.timeout_hours ? t('기한 {n}시간', { n: node.data.timeout_hours }) : t('기한 없음')}>
            <Field label="결정 기한 (시간)" hint="비우면 기한 없음. 지나면 반려로 처리해요.">
              <Input type="number" min={1} className="h-8" value={node.data.timeout_hours ?? ''} onChange={(e) => set({ timeout_hours: e.target.value ? Number(e.target.value) : null })} />
            </Field>
          </Advanced>
        </>
      )}

      {node.type === 'condition' && (
        <Section title="어떤 조건으로 나눌까요">
          <p className="text-xs text-muted-foreground">{t("예전 조건 분기예요. 새로 넣을 때는 '분기'를 써요.")}</p>
          <Field label="맞는 기준">
            <Select value={node.data.match} onValueChange={(v) => set({ match: v as 'all' | 'any' })}>
              <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">{t('모두 충족하면 IF (AND)')}</SelectItem>
                <SelectItem value="any">{t('하나라도 충족하면 IF (OR)')}</SelectItem>
              </SelectContent>
            </Select>
          </Field>
          <Field label="규칙" hint="IF·ELSE 갈래는 단계 오른쪽 점에서 이어요.">
            <div className="space-y-2">
              {node.data.rules.map((r, i) => {
                const rules = node.data.rules
                const setRule = (p: Partial<typeof r>) => set({ rules: rules.map((x, j) => (j === i ? { ...x, ...p } : x)) })
                return (
                  <div key={i} className="space-y-1 rounded-lg border bg-background p-2">
                    <ValuePicker ask value={r.attr} vars={comparable} onChange={(attr) => setRule({ attr })} />
                    <div className="flex gap-1">
                      <OpValue op={r.op} value={r.value} type={typeOf(r.attr)} onOp={(op) => setRule({ op })} onValue={(value) => setRule({ value })} />
                      <Button size="icon-sm" variant="ghost" aria-label={t('빼기')} onClick={() => set({ rules: rules.filter((_, j) => j !== i) })}><X /></Button>
                    </div>
                  </div>
                )
              })}
              <Button size="sm" variant="outline" onClick={() => set({ rules: [...node.data.rules, { attr: comparable[0]?.path ?? '', op: 'eq', value: '' }] })}>
                <Plus /> {t('규칙 추가')}
              </Button>
            </div>
          </Field>
        </Section>
      )}

      {node.type === 'switch' && (() => {
        // 분기 하나로 조건(맞으면/아니면)과 여러 갈래를 다 한다. 갈래마다 비교할 값을 따로 고를 수 있다
        const cases = node.data.cases
        const one = cases.length === 1
        const setCase = (i: number, p: Partial<(typeof cases)[number]>) => set({ cases: cases.map((x, j) => (j === i ? { ...x, ...p } : x)) })
        return (
          <Section title="어떻게 나눌까요">
            <p className="text-xs text-muted-foreground">{one
              ? t("맞으면 '맞으면' 선으로, 아니면 '아니면' 선으로 가요. 갈래를 더하면 여러 갈래로 나눠요.")
              : t("위에서부터 처음 맞는 갈래로 가요. 하나도 안 맞으면 '그 외' 선으로 가요.")}</p>
            {cases.map((c, i) => (
              <div key={c.id} className="space-y-1.5 rounded-lg border bg-background p-2">
                <div className="flex items-center justify-between text-xs font-medium">
                  {one ? t('맞으면') : t('갈래 {n}', { n: i + 1 })}
                  {!one && <Button size="icon-sm" variant="ghost" aria-label={t('빼기')} onClick={() => set({ cases: cases.filter((_, j) => j !== i) })}><X /></Button>}
                </div>
                <ValuePicker ask value={c.attr || node.data.attr} vars={comparable} onChange={(attr) => setCase(i, { attr })} placeholder="비교할 값 고르기" />
                {!(c.attr || node.data.attr) && <p role="alert" className="text-xs text-destructive">{t('비교할 값을 골라 주세요.')}</p>}
                <div className="flex gap-1"><OpValue op={c.op} value={c.value} type={typeOf(c.attr || node.data.attr)} onOp={(op) => setCase(i, { op })} onValue={(value) => setCase(i, { value })} /></div>
              </div>
            ))}
            <Button size="sm" variant="outline" onClick={() => {
              const ids = cases.map((c) => Number(c.id.slice(1)) || 0)
              const last = cases[cases.length - 1]
              set({ cases: [...cases, { id: `c${Math.max(0, ...ids) + 1}`, attr: last?.attr || node.data.attr, op: 'eq', value: '' }] })
            }}><Plus /> {t('갈래 추가')}</Button>
            <p className="text-xs text-muted-foreground">{one ? t('아니면: 위 조건에 안 맞을 때') : t('그 외: 위 갈래에 하나도 안 맞을 때')}</p>
          </Section>
        )
      })()}

      {node.type === 'wait' && (
        <Section title="얼마나 기다릴까요">
          <Field label="기다리는 방식">
            <Select value={node.data.mode} onValueChange={(v) => set((v === 'duration' ? { mode: v, minutes: 60 } : { mode: v, until: '' }) as Partial<FlowNode['data']>)}>
              <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="duration">{t('정한 시간만큼')}</SelectItem>
                <SelectItem value="until">{t('정한 시각까지')}</SelectItem>
              </SelectContent>
            </Select>
          </Field>
          {node.data.mode === 'duration' ? (
            <Field label="분">
              <Input type="number" min={1} className="h-8" value={node.data.minutes} onChange={(e) => set({ minutes: Math.max(1, Number(e.target.value)) })} />
            </Field>
          ) : (
            <UntilField value={node.data.until ?? ''} vars={vars} onChange={(until) => set({ until })} />
          )}
        </Section>
      )}

      {node.type === 'tool' && (
        <>
          <Section title="어떤 도구를 쓸까요">
            <ToolPicker tools={tools} value={node.data.tool_id} onChange={(o) => set({
              tool_id: o.id, label: labelFor(tool?.display_name, o.display_name), args: node.data.args.filter((a) => o.params?.some((p) => p.name === a.key)), // 이름이 같은 값은 남긴다
            })} />
            {tool?.needs_approval && <p className="rounded-md bg-warning/10 px-2 py-1.5 text-xs text-warning">{t('이 도구는 실행 전에 승인을 받아요.')}</p>}
          </Section>
          {tool && (
            <Section title="도구에 넘길 값">
              <p className="text-xs text-muted-foreground">{t('값을 직접 적거나 앞 단계 값을 넣어요. 도구 결과는 뒤 단계에서 이 단계의 result 로 써요.')}</p>
              <ToolArgs tool={tool} args={node.data.args} vars={vars} onChange={(args) => set({ args })} />
            </Section>
          )}
          <Advanced summary={policyText(node.data)}><RunPolicyFields data={node.data} onChange={set} /></Advanced>
        </>
      )}

      {node.type === 'transform' && (
        <Section title="만들 값">
          <p className="text-xs text-muted-foreground">{t('앞 단계 값으로 새 값을 만들어요. 뒤 단계에서 앞 단계 값 넣기로 골라 써요.')}</p>
          <PairsEditor pairs={node.data.assignments} vars={vars} onChange={(assignments) => set({ assignments })} base="value"
            make={(key) => ({ key, value: '', type: 'string' as const })}
            extra={(p, setP) => (
              <Select value={p.type} onValueChange={(v) => setP({ type: v as FieldDef['type'] })}>
                <SelectTrigger size="sm" className="w-24"><SelectValue /></SelectTrigger>
                <SelectContent>{Object.entries(FIELD_TYPES).map(([k2, l]) => <SelectItem key={k2} value={k2}>{t(l)}</SelectItem>)}</SelectContent>
              </Select>
            )} />
        </Section>
      )}

      {node.type === 'subworkflow' && (
        <>
          <Section title="어떤 워크플로를 부를까요">
            <Field label="워크플로" hint="게시된 워크플로만 부를 수 있어요.">
              <Select value={node.data.workflow_id} onValueChange={(id) => {
                const w = workflows.find((x) => x.id === id)!
                set({ workflow_id: w.id, release_no: w.latest_release_no!, label: labelFor(workflows.find((x) => x.id === node.data.workflow_id)?.name, w.name), inputs: [] })
              }}>
                <SelectTrigger className="w-full"><SelectValue placeholder={t('워크플로 고르기')} /></SelectTrigger>
                <SelectContent>{workflows.map((w) => <SelectItem key={w.id} value={w.id}>{w.name}</SelectItem>)}</SelectContent>
              </Select>
            </Field>
            {node.data.workflow_id && (
              <Field label="넘길 값" hint={subInputs && !subInputs.length ? '이 워크플로는 받는 값이 없어요.' : undefined}>
                <div className="space-y-2">
                  {subInputs?.map((f) => {
                    const cur = node.data.inputs.find((p) => p.key === f.key)?.value ?? ''
                    const others = node.data.inputs.filter((p) => p.key !== f.key)
                    return (
                      <div key={f.key} className="space-y-1">
                        <div className="text-xs">{f.description || f.key}</div>
                        <Template value={cur} vars={vars} onChange={(value) => set({ inputs: [...others, { key: f.key, value }] })} />
                      </div>
                    )
                  })}
                </div>
              </Field>
            )}
          </Section>
          <Advanced summary={node.data.workflow_id ? `v${node.data.release_no} · ${policyText(node.data)}` : policyText(node.data)}>
            {node.data.workflow_id && (
              <Field label="워크플로 버전" hint="고른 버전으로만 돌아요.">
                <Select value={String(node.data.release_no)} onValueChange={(v) => set({ release_no: Number(v) })}>
                  <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {(sub?.releases.length ? sub.releases : [{ release_no: node.data.release_no, note: null }]).map((r) => (
                      <SelectItem key={r.release_no} value={String(r.release_no)}>v{r.release_no}{r.note ? ` · ${r.note}` : ''}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
            )}
            <RunPolicyFields data={node.data} onChange={set} />
          </Advanced>
        </>
      )}

      {node.type === 'notify' && (
        <Section title="누구에게 어떻게 알릴까요">
          <Field label="채널" hint={node.data.channel === 'mail' ? '메일은 발송이라 정책에 따라 승인을 받아요.' : undefined}>
            <Select value={node.data.channel} onValueChange={(v) => set({ channel: v as keyof typeof CHANNELS })}>
              <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent>{Object.entries(CHANNELS).map(([c, l]) => <SelectItem key={c} value={c}>{t(l)}</SelectItem>)}</SelectContent>
            </Select>
          </Field>
          <Field label="받는 사람" hint="아무도 안 고르면 실행한 사람에게 보내요.">
            <div className="space-y-1.5">
              <div className="flex flex-wrap gap-1">
                {node.data.to_user_ids.map((id) => (
                  <span key={id} className="inline-flex items-center gap-1 rounded-md bg-muted px-2 py-0.5 text-xs">
                    {users.find((u) => u.id === id)?.name ?? id}
                    <button type="button" aria-label={t('빼기')} onClick={() => set({ to_user_ids: node.data.to_user_ids.filter((x) => x !== id) })}><X className="size-3" /></button>
                  </span>
                ))}
              </div>
              <Select value="" onValueChange={(v) => set({ to_user_ids: [...node.data.to_user_ids, Number(v)] })}>
                <SelectTrigger size="sm" className="w-full"><SelectValue placeholder={t('+ 받는 사람 추가')} /></SelectTrigger>
                <SelectContent>
                  {users.filter((u) => !node.data.to_user_ids.includes(u.id)).map((u) => <SelectItem key={u.id} value={String(u.id)}>{u.name} · {u.dept_name}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
          </Field>
          <Field label="제목" error={node.data.title.trim() ? undefined : '제목을 적어 주세요.'}>
            <Template value={node.data.title} invalid={!node.data.title.trim()} vars={vars} onChange={(title) => set({ title })} />
          </Field>
          <Field label="내용">
            <Template rows={3} value={node.data.message} vars={vars} onChange={(message) => set({ message })} />
          </Field>
        </Section>
      )}

      {node.type === 'note' && (
        <Section title="메모">
          <Textarea rows={5} value={node.data.text} onChange={(e) => set({ text: e.target.value })} />
        </Section>
      )}

      {node.type !== 'start' && (
        <div className="border-t px-4 pt-4">
          <Button variant="ghost" size="sm" className="text-destructive hover:bg-destructive/10 hover:text-destructive" onClick={onDelete}><Trash2 /> {t('이 단계 삭제')}</Button>
        </div>
      )}
    </div>
    </AskContext>
  )
}
