// 고른 노드의 설정 패널. 노드 종류마다 칸이 다르다. 아무 노드도 안 골랐으면 사용법을 보인다.
import { useQuery } from '@tanstack/react-query'
import { Plus, Trash2, X } from 'lucide-react'
import { api } from '@/api/client'
import type { AgentSummary, ConditionOp, FieldDef, KeyValue, RunPolicy, ToolOption, Trigger, UserRef, WorkflowSummary } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import { useT } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { kindOf, OPS, TRIGGER, type FlowNode } from './nodes'

const FIELD_TYPES: Record<FieldDef['type'], string> = { string: '글', number: '숫자', boolean: '참/거짓', file: '공유 파일' }
const SELF = 'self' // 승인자·받는 사람 = 실행한 사람
const ON_ERROR = { stop: '실행 멈춤', continue: '다음 노드로 계속' } as const
const CHANNELS = { inbox: '알림함', mail: '메일' } as const
export type Var = { path: string; label: string; type: FieldDef['type'] }

const NO_TASK = '프롬프트를 적어 주세요. 비어 있으면 워크플로를 실행할 수 없어요.'

// error 가 있으면 이름과 안내를 빨갛게 바꿔 무엇을 채워야 하는지 보인다 (서버가 비면 실행을 막는 칸)
function Field({ label, hint, error, children }: { label: string; hint?: string; error?: string; children: React.ReactNode }) {
  const t = useT()
  return (
    <div className="space-y-1">
      <Label className={cn('text-xs', error && 'text-destructive')}>{t(label)}{error && <span aria-hidden> *</span>}</Label>
      {children}
      {error ? <p role="alert" className="text-xs text-destructive">{t(error)}</p> : hint && <p className="text-xs text-muted-foreground">{t(hint)}</p>}
    </div>
  )
}

// {{변수}} 를 넣을 수 있는 글 칸. 오른쪽 위 고르개로 앞 노드 값을 끼워 넣는다
function Template({ value, onChange, vars, rows, placeholder, invalid }: { value: string; onChange: (v: string) => void; vars: Var[]; rows?: number; placeholder?: string; invalid?: boolean }) {
  const t = useT()
  return (
    <div className="space-y-1">
      {rows ? <Textarea rows={rows} value={value} aria-invalid={invalid || undefined} placeholder={placeholder && t(placeholder)} onChange={(e) => onChange(e.target.value)} />
        : <Input className="h-8" value={value} aria-invalid={invalid || undefined} placeholder={placeholder && t(placeholder)} onChange={(e) => onChange(e.target.value)} />}
      {vars.length > 0 && (
        <Select value="" onValueChange={(p) => onChange(`${value}{{${p}}}`)}>
          <SelectTrigger size="sm" className="h-6 w-auto gap-1 border-dashed px-2 text-xs text-muted-foreground"><SelectValue placeholder={t('+ 변수 넣기')} /></SelectTrigger>
          <SelectContent>{vars.map((v) => <SelectItem key={v.path} value={v.path}>{v.label}</SelectItem>)}</SelectContent>
        </Select>
      )}
    </div>
  )
}

function FieldsEditor({ fields, onChange }: { fields: FieldDef[]; onChange: (f: FieldDef[]) => void }) {
  const t = useT()
  const set = (i: number, f: Partial<FieldDef>) => onChange(fields.map((x, j) => (j === i ? { ...x, ...f } : x)))
  return (
    <div className="space-y-2">
      {fields.map((f, i) => (
        <div key={i} className="space-y-1 rounded-md border p-2">
          <div className="flex gap-1">
            <Input className="h-7" placeholder="key" value={f.key} onChange={(e) => set(i, { key: e.target.value.replace(/\W/g, '_') })} />
            <Select value={f.type} onValueChange={(v) => set(i, { type: v as FieldDef['type'] })}>
              <SelectTrigger size="sm" className="w-28"><SelectValue /></SelectTrigger>
              <SelectContent>{Object.entries(FIELD_TYPES).map(([k, v]) => <SelectItem key={k} value={k}>{t(v)}</SelectItem>)}</SelectContent>
            </Select>
            <Button size="icon-sm" variant="ghost" onClick={() => onChange(fields.filter((_, j) => j !== i))}><X /></Button>
          </div>
          <Input className="h-7" placeholder={t('설명')} value={f.description} onChange={(e) => set(i, { description: e.target.value })} />
        </div>
      ))}
      <Button size="sm" variant="outline" onClick={() => onChange([...fields, { key: '', type: 'string', description: '' }])}><Plus /> {t('추가')}</Button>
    </div>
  )
}

// 이름 = 값(템플릿) 목록. fixedKeys 가 있으면 이름은 고정 (하위 워크플로 입력)
function PairsEditor<P extends KeyValue>({ pairs, onChange, vars, make, extra, keyPlaceholder = 'key' }: {
  pairs: P[]; onChange: (p: P[]) => void; vars: Var[]; make: () => P; extra?: (p: P, set: (x: Partial<P>) => void) => React.ReactNode; keyPlaceholder?: string
}) {
  const t = useT()
  const set = (i: number, x: Partial<P>) => onChange(pairs.map((p, j) => (j === i ? { ...p, ...x } : p)))
  return (
    <div className="space-y-2">
      {pairs.map((p, i) => (
        <div key={i} className="space-y-1 rounded-md border p-2">
          <div className="flex gap-1">
            <Input className="h-7" placeholder={t(keyPlaceholder)} value={p.key} onChange={(e) => set(i, { key: e.target.value.replace(/\W/g, '_') } as Partial<P>)} />
            {extra?.(p, (x) => set(i, x))}
            <Button size="icon-sm" variant="ghost" onClick={() => onChange(pairs.filter((_, j) => j !== i))}><X /></Button>
          </div>
          <Template value={p.value} onChange={(value) => set(i, { value } as Partial<P>)} vars={vars} placeholder={t('값 또는 {{변수}}')} />
        </div>
      ))}
      <Button size="sm" variant="outline" onClick={() => onChange([...pairs, make()])}><Plus /> {t('추가')}</Button>
    </div>
  )
}

function ValuePicker({ value, vars, onChange, placeholder = '값 고르기' }: { value: string; vars: Var[]; onChange: (v: string) => void; placeholder?: string }) {
  const t = useT()
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger size="sm" className="w-full"><SelectValue placeholder={t(placeholder)} /></SelectTrigger>
      <SelectContent>{vars.map((f) => <SelectItem key={f.path} value={f.path}>{f.label}</SelectItem>)}</SelectContent>
    </Select>
  )
}

const asValue = (s: string) => (s !== '' && !Number.isNaN(Number(s)) ? Number(s) : s)

function OpValue({ op, value, onOp, onValue }: { op: ConditionOp; value: unknown; onOp: (o: ConditionOp) => void; onValue: (v: string | number) => void }) {
  const t = useT()
  return (
    <>
      <Select value={op} onValueChange={(v) => onOp(v as ConditionOp)}>
        <SelectTrigger size="sm" className="w-32"><SelectValue /></SelectTrigger>
        <SelectContent>{Object.entries(OPS).map(([k, v]) => <SelectItem key={k} value={k}>{t(v)}</SelectItem>)}</SelectContent>
      </Select>
      <Input className="h-7" value={String(value)} onChange={(e) => onValue(asValue(e.target.value))} />
    </>
  )
}

function RunPolicyFields({ data, onChange }: { data: RunPolicy; onChange: (p: RunPolicy) => void }) {
  const t = useT()
  return (
    <Field label="실패했을 때" hint="다시 해도 안 되면 정한 대로 해요.">
      <div className="flex gap-1">
        <Input type="number" min={0} className="h-8 w-24" value={data.retry ?? 0} onChange={(e) => onChange({ retry: Math.max(0, Number(e.target.value)) })} />
        <span className="self-center text-xs text-muted-foreground whitespace-nowrap">{t('번 다시')}</span>
        <Select value={data.on_error ?? 'stop'} onValueChange={(v) => onChange({ on_error: v as RunPolicy['on_error'] })}>
          <SelectTrigger size="sm" className="flex-1"><SelectValue /></SelectTrigger>
          <SelectContent>{Object.entries(ON_ERROR).map(([k, v]) => <SelectItem key={k} value={k}>{t(v)}</SelectItem>)}</SelectContent>
        </Select>
      </div>
    </Field>
  )
}

export function Inspector({ node, inputs, agents, users, tools, workflows, vars, onNode, onInputs, onDelete }: {
  node: FlowNode | null
  inputs: FieldDef[]
  agents: AgentSummary[]
  users: UserRef[]
  tools: ToolOption[]
  workflows: WorkflowSummary[] // 하위 워크플로로 부를 수 있는 것 (지금 워크플로 제외, 배포된 것)
  vars: Var[] // 이 노드 앞에서 만들어진 값 (실행 입력 + 앞 노드 출력)
  onNode: (data: FlowNode['data']) => void
  onInputs: (f: FieldDef[]) => void
  onDelete: () => void
}) {
  const t = useT()
  const agentId = node?.type === 'agent' || node?.type === 'loop' ? node.data.agent_id : null
  const versions = useQuery({ queryKey: ['agent-versions', agentId], queryFn: () => api.agents.versions(agentId!), enabled: !!agentId }).data ?? []
  const subId = node?.type === 'subworkflow' ? node.data.workflow_id : ''
  const sub = useQuery({ queryKey: ['workflow', subId], queryFn: () => api.workflows.get(subId), enabled: !!subId }).data

  if (!node) {
    return (
      <div className="space-y-3 p-4 text-sm">
        <p className="text-muted-foreground">{t('노드를 누르면 그 노드 설정이 나와요. 실행 방식과 입력 변수는')} <b className="text-foreground">{t('시작')}</b> {t('노드에서 정해요.')}</p>
        <ul className="space-y-1 text-xs text-muted-foreground">
          <li>{t('Ctrl/⌘ + Z · Shift + Z 실행 취소 · 다시 실행')}</li>
          <li>{t('Ctrl/⌘ + C · V · D 복사 · 붙여넣기 · 복제')}</li>
          <li>{t('Delete 지우기 · Shift + 끌기 여러 개 고르기')}</li>
          <li>{t('노드·빈 곳 오른쪽 클릭 메뉴')}</li>
        </ul>
      </div>
    )
  }

  const k = kindOf(node.type)
  const set = (p: Partial<FlowNode['data']>) => onNode({ ...node.data, ...p } as FlowNode['data'])
  const comparable = vars.filter((v) => v.type !== 'file')

  const agentFields = (d: { agent_id: number; version_no: number }) => (
    <>
      <Field label="에이전트">
        <Select value={String(d.agent_id)} onValueChange={(v) => {
          const a = agents.find((x) => x.id === Number(v))!
          set({ agent_id: a.id, version_no: a.latest_version_no! })
        }}>
          <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
          <SelectContent>{agents.map((a) => <SelectItem key={a.id} value={String(a.id)}>{a.name}</SelectItem>)}</SelectContent>
        </Select>
      </Field>
      <Field label="버전" hint="고정한 버전으로만 돌아요. 에이전트를 새로 배포해도 여기서 바꾸기 전까지는 그대로예요.">
        <Select value={String(d.version_no)} onValueChange={(v) => set({ version_no: Number(v) })}>
          <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
          <SelectContent>
            {(versions.length ? versions : [{ version_no: d.version_no, note: null }]).map((v) => (
              <SelectItem key={v.version_no} value={String(v.version_no)}>v{v.version_no}{v.note ? ` · ${v.note}` : ''}</SelectItem>
            ))}
          </SelectContent>
        </Select>
      </Field>
    </>
  )

  return (
    <div className="space-y-4 p-4">
      <p className="text-xs text-muted-foreground">{t(k.hint)}</p>
      <Field label="노드 이름">
        <Input value={node.data.label} onChange={(e) => set({ label: e.target.value })} />
      </Field>

      {node.type === 'start' && (
        <>
          <Field label="실행 방식" hint={node.data.trigger.type === 'chat' ? '채팅에서 이 워크플로를 불러 실행해요.' : undefined}>
            <Select value={node.data.trigger.type} onValueChange={(v) => set({ trigger: (v === 'schedule' ? { type: v, cron: '' } : { type: v }) as Trigger })}>
              <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent>{Object.entries(TRIGGER).map(([k, l]) => <SelectItem key={k} value={k}>{t(l)}</SelectItem>)}</SelectContent>
            </Select>
          </Field>
          {node.data.trigger.type === 'schedule' && (
            <Field label="예약 (cron)" hint="분 시 일 월 요일. 예: 0 9 * * 1-5 = 평일 오전 9시">
              <Input className="font-mono" value={node.data.trigger.cron} onChange={(e) => set({ trigger: { type: 'schedule', cron: e.target.value } })} />
            </Field>
          )}
          <Field label="입력 변수" hint="실행할 때 받을 값이에요. 뒤 노드에서 {{input.key}} 로 써요.">
            <FieldsEditor fields={inputs} onChange={onInputs} />
          </Field>
        </>
      )}

      {node.type === 'end' && (
        <Field label="결과 값" hint="워크플로 결과로 내보내요. 하위 워크플로로 불리면 부른 쪽이 받아요.">
          <PairsEditor pairs={node.data.outputs} vars={vars} onChange={(outputs) => set({ outputs })} make={() => ({ key: '', value: '' })} />
        </Field>
      )}

      {node.type === 'agent' && (
        <>
          {agentFields(node.data)}
          <Field label="프롬프트" hint="공유 파일은 경로가 들어가요." error={node.data.task.trim() ? undefined : NO_TASK}>
            <Template rows={4} value={node.data.task} vars={vars} onChange={(task) => set({ task })} invalid={!node.data.task.trim()}
              placeholder="이 단계에서 에이전트에게 시킬 일을 적어요. 예: {{input.question}} 에 답해 줘" />
          </Field>
          <Field label="출력 변수 (구조화 출력)" hint="짧은 값은 글·숫자로, 긴 산출물은 공유 파일로 넘겨요.">
            <FieldsEditor fields={node.data.outputs} onChange={(outputs) => set({ outputs })} />
          </Field>
          <RunPolicyFields data={node.data} onChange={set} />
        </>
      )}

      {node.type === 'approval' && (
        <>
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
          <Field label="승인자에게 보일 설명">
            <Template rows={3} value={node.data.message} vars={vars} onChange={(message) => set({ message })} />
          </Field>
          <Field label="결정 기한 (시간)" hint="비우면 기한 없음. 지나면 반려로 처리해요.">
            <Input type="number" min={1} className="h-8" value={node.data.timeout_hours ?? ''} onChange={(e) => set({ timeout_hours: e.target.value ? Number(e.target.value) : null })} />
          </Field>
        </>
      )}

      {node.type === 'condition' && (
        <>
          <Field label="맞는 기준">
            <Select value={node.data.match} onValueChange={(v) => set({ match: v as 'all' | 'any' })}>
              <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">{t('모두 충족하면 IF (AND)')}</SelectItem>
                <SelectItem value="any">{t('하나라도 충족하면 IF (OR)')}</SelectItem>
              </SelectContent>
            </Select>
          </Field>
          <Field label="규칙" hint="IF·ELSE 갈래는 노드 아래쪽 점에서 이어요.">
            <div className="space-y-2">
              {node.data.rules.map((r, i) => {
                const rules = node.data.rules
                const setRule = (p: Partial<typeof r>) => set({ rules: rules.map((x, j) => (j === i ? { ...x, ...p } : x)) })
                return (
                  <div key={i} className="space-y-1 rounded-md border p-2">
                    <ValuePicker value={r.attr} vars={comparable} onChange={(attr) => setRule({ attr })} />
                    <div className="flex gap-1">
                      <OpValue op={r.op} value={r.value} onOp={(op) => setRule({ op })} onValue={(value) => setRule({ value })} />
                      <Button size="icon-sm" variant="ghost" onClick={() => set({ rules: rules.filter((_, j) => j !== i) })}><X /></Button>
                    </div>
                  </div>
                )
              })}
              <Button size="sm" variant="outline" onClick={() => set({ rules: [...node.data.rules, { attr: comparable[0]?.path ?? '', op: 'eq', value: '' }] })}>
                <Plus /> {t('규칙 추가')}
              </Button>
            </div>
          </Field>
        </>
      )}

      {node.type === 'switch' && (
        <>
          <Field label="비교할 값">
            <ValuePicker value={node.data.attr} vars={comparable} onChange={(attr) => set({ attr })} />
          </Field>
          <Field label="갈래" hint="위에서부터 처음 맞는 갈래로 가요. 안 맞으면 '그 외'.">
            <div className="space-y-2">
              {node.data.cases.map((c, i) => {
                const cases = node.data.cases
                const setCase = (p: Partial<typeof c>) => set({ cases: cases.map((x, j) => (j === i ? { ...x, ...p } : x)) })
                return (
                  <div key={c.id} className="flex gap-1">
                    <OpValue op={c.op} value={c.value} onOp={(op) => setCase({ op })} onValue={(value) => setCase({ value })} />
                    <Button size="icon-sm" variant="ghost" onClick={() => set({ cases: cases.filter((_, j) => j !== i) })}><X /></Button>
                  </div>
                )
              })}
              <Button size="sm" variant="outline" onClick={() => {
                const ids = node.data.cases.map((c) => Number(c.id.slice(1)) || 0)
                set({ cases: [...node.data.cases, { id: `c${Math.max(0, ...ids) + 1}`, op: 'eq', value: '' }] })
              }}><Plus /> {t('갈래 추가')}</Button>
            </div>
          </Field>
        </>
      )}

      {node.type === 'merge' && (
        <Field label="기다리는 방식">
          <Select value={node.data.wait} onValueChange={(v) => set({ wait: v as 'all' | 'any' })}>
            <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">{t('모든 갈래가 끝나면')}</SelectItem>
              <SelectItem value="any">{t('먼저 끝난 갈래로 바로')}</SelectItem>
            </SelectContent>
          </Select>
        </Field>
      )}

      {node.type === 'loop' && (
        <>
          <Field label="목록" hint="이 목록의 항목마다 실행해요. 결과는 {{노드id.results}} 로 모여요.">
            <ValuePicker value={node.data.items} vars={vars} onChange={(items) => set({ items })} placeholder="목록 값 고르기" />
          </Field>
          {agentFields(node.data)}
          <Field label="항목마다 할 일 (프롬프트)" hint="{{item}} 이 지금 항목이에요." error={node.data.task.trim() ? undefined : NO_TASK}>
            <Template rows={3} value={node.data.task} vars={[{ path: 'item', label: t('지금 항목 (item)'), type: 'string' }, ...vars]} onChange={(task) => set({ task })} invalid={!node.data.task.trim()} />
          </Field>
          <Field label="동시에 실행할 개수">
            <Input type="number" min={1} className="h-8" value={node.data.concurrency} onChange={(e) => set({ concurrency: Math.max(1, Number(e.target.value)) })} />
          </Field>
          <Field label="항목 하나의 출력 변수">
            <FieldsEditor fields={node.data.outputs} onChange={(outputs) => set({ outputs })} />
          </Field>
          <RunPolicyFields data={node.data} onChange={set} />
        </>
      )}

      {node.type === 'wait' && (
        <>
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
            <Field label="시각" hint="예: 2027-01-02T09:00 또는 {{input.due}}">
              <Template value={node.data.until} vars={vars} onChange={(until) => set({ until })} />
            </Field>
          )}
        </>
      )}

      {node.type === 'tool' && (
        <>
          <Field label="도구">
            <Select value={node.data.tool_id} onValueChange={(tool_id) => set({ tool_id, label: tools.find((o) => o.id === tool_id)?.display_name ?? node.data.label })}>
              <SelectTrigger className="w-full"><SelectValue placeholder={t('도구 고르기')} /></SelectTrigger>
              <SelectContent>
                {tools.map((o) => <SelectItem key={o.id} value={o.id}>{o.display_name}{o.category ? ` · ${o.category}` : ''}{o.needs_approval ? ` · ${t('승인 필요')}` : ''}</SelectItem>)}
              </SelectContent>
            </Select>
          </Field>
          {tools.find((o) => o.id === node.data.tool_id)?.needs_approval && (
            <p className="rounded-md bg-warning/10 px-2 py-1.5 text-xs text-warning">{t('쓰기·발송 도구라 실행 전에 승인을 받아요.')}</p>
          )}
          <Field label="인자" hint="도구에 넘길 값이에요. 결과는 {{노드id.result}} 로 써요.">
            <PairsEditor pairs={node.data.args} vars={vars} onChange={(args) => set({ args })} make={() => ({ key: '', value: '' })} keyPlaceholder="인자 이름" />
          </Field>
          <RunPolicyFields data={node.data} onChange={set} />
        </>
      )}

      {node.type === 'transform' && (
        <Field label="변수" hint="뒤 노드에서 {{노드id.key}} 로 써요.">
          <PairsEditor pairs={node.data.assignments} vars={vars} onChange={(assignments) => set({ assignments })}
            make={() => ({ key: '', value: '', type: 'string' as const })}
            extra={(p, setP) => (
              <Select value={p.type} onValueChange={(v) => setP({ type: v as FieldDef['type'] })}>
                <SelectTrigger size="sm" className="w-24"><SelectValue /></SelectTrigger>
                <SelectContent>{Object.entries(FIELD_TYPES).map(([k, l]) => <SelectItem key={k} value={k}>{t(l)}</SelectItem>)}</SelectContent>
              </Select>
            )} />
        </Field>
      )}

      {node.type === 'subworkflow' && (
        <>
          <Field label="워크플로" hint="배포된 워크플로만 부를 수 있어요.">
            <Select value={node.data.workflow_id} onValueChange={(id) => {
              const w = workflows.find((x) => x.id === id)!
              set({ workflow_id: w.id, release_no: w.latest_release_no!, label: w.name, inputs: [] })
            }}>
              <SelectTrigger className="w-full"><SelectValue placeholder={t('워크플로 고르기')} /></SelectTrigger>
              <SelectContent>{workflows.map((w) => <SelectItem key={w.id} value={w.id}>{w.name}</SelectItem>)}</SelectContent>
            </Select>
          </Field>
          {node.data.workflow_id && (
            <>
              <Field label="버전" hint="고정한 버전으로만 돌아요.">
                <Select value={String(node.data.release_no)} onValueChange={(v) => set({ release_no: Number(v) })}>
                  <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {(sub?.releases.length ? sub.releases : [{ release_no: node.data.release_no, note: null }]).map((r) => (
                      <SelectItem key={r.release_no} value={String(r.release_no)}>v{r.release_no}{r.note ? ` · ${r.note}` : ''}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
              <Field label="넘길 입력" hint={sub && !sub.draft_graph.inputs.length ? '이 워크플로는 입력 변수가 없어요.' : undefined}>
                <div className="space-y-2">
                  {sub?.draft_graph.inputs.map((f) => {
                    const cur = node.data.inputs.find((p) => p.key === f.key)?.value ?? ''
                    const others = node.data.inputs.filter((p) => p.key !== f.key)
                    return (
                      <div key={f.key} className="space-y-1">
                        <div className="text-xs">{f.key} <span className="text-muted-foreground">{f.description}</span></div>
                        <Template value={cur} vars={vars} onChange={(value) => set({ inputs: [...others, { key: f.key, value }] })} />
                      </div>
                    )
                  })}
                </div>
              </Field>
            </>
          )}
          <RunPolicyFields data={node.data} onChange={set} />
        </>
      )}

      {node.type === 'notify' && (
        <>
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
                    <button type="button" onClick={() => set({ to_user_ids: node.data.to_user_ids.filter((x) => x !== id) })}><X className="size-3" /></button>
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
          <Field label="제목">
            <Template value={node.data.title} vars={vars} onChange={(title) => set({ title })} />
          </Field>
          <Field label="내용">
            <Template rows={3} value={node.data.message} vars={vars} onChange={(message) => set({ message })} />
          </Field>
        </>
      )}

      {node.type === 'note' && (
        <Field label="메모">
          <Textarea rows={5} value={node.data.text} onChange={(e) => set({ text: e.target.value })} />
        </Field>
      )}

      {node.type !== 'start' && <Button variant="destructive" size="sm" onClick={onDelete}><Trash2 /> {t('노드 삭제')}</Button>}
    </div>
  )
}
