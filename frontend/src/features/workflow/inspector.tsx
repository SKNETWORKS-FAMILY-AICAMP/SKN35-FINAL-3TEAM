// 고른 칸의 설정 패널. 아무 칸도 안 골랐으면 워크플로 실행 입력을 고친다.
import { useQuery } from '@tanstack/react-query'
import { Plus, Trash2, X } from 'lucide-react'
import { api } from '@/api/client'
import type { AgentSummary, ConditionOp, ConditionRule, FieldDef, UserRef } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import type { FlowNode } from './nodes'

const FIELD_TYPES: Record<FieldDef['type'], string> = { string: '글', number: '숫자', boolean: '예/아니오', file: '공유 파일' }
export const OPS: Record<ConditionOp, string> = { eq: '=', ne: '≠', gt: '>', gte: '≥', lt: '<', lte: '≤', in: '목록에 있음', not_in: '목록에 없음', contains: '포함' }
const SELF = 'self' // 승인자 = 실행한 사람

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="space-y-1">
      <Label className="text-xs">{label}</Label>
      {children}
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </div>
  )
}

function FieldsEditor({ fields, onChange }: { fields: FieldDef[]; onChange: (f: FieldDef[]) => void }) {
  const set = (i: number, f: Partial<FieldDef>) => onChange(fields.map((x, j) => (j === i ? { ...x, ...f } : x)))
  return (
    <div className="space-y-2">
      {fields.map((f, i) => (
        <div key={i} className="space-y-1 rounded-md border p-2">
          <div className="flex gap-1">
            <Input className="h-7" placeholder="key" value={f.key} onChange={(e) => set(i, { key: e.target.value.replace(/\W/g, '_') })} />
            <Select value={f.type} onValueChange={(v) => set(i, { type: v as FieldDef['type'] })}>
              <SelectTrigger size="sm" className="w-28"><SelectValue /></SelectTrigger>
              <SelectContent>{Object.entries(FIELD_TYPES).map(([k, v]) => <SelectItem key={k} value={k}>{v}</SelectItem>)}</SelectContent>
            </Select>
            <Button size="icon-sm" variant="ghost" onClick={() => onChange(fields.filter((_, j) => j !== i))}><X /></Button>
          </div>
          <Input className="h-7" placeholder="설명" value={f.description} onChange={(e) => set(i, { description: e.target.value })} />
        </div>
      ))}
      <Button size="sm" variant="outline" onClick={() => onChange([...fields, { key: '', type: 'string', description: '' }])}><Plus /> 추가</Button>
    </div>
  )
}

export function Inspector({ node, inputs, agents, users, fields, onNode, onInputs, onDelete }: {
  node: FlowNode | null
  inputs: FieldDef[]
  agents: AgentSummary[]
  users: UserRef[]
  fields: { path: string; label: string }[]
  onNode: (data: FlowNode['data']) => void
  onInputs: (f: FieldDef[]) => void
  onDelete: () => void
}) {
  const agentId = node?.type === 'agent' ? node.data.agent_id : null
  const versions = useQuery({ queryKey: ['agent-versions', agentId], queryFn: () => api.agents.versions(agentId!), enabled: !!agentId }).data ?? []

  if (!node) {
    return (
      <div className="space-y-3 p-4">
        <h3 className="text-sm font-medium">실행 입력</h3>
        <p className="text-xs text-muted-foreground">실행할 때 받을 값이에요. 칸에서 {'{{input.key}}'} 로 써요. 칸을 누르면 그 칸 설정이 나와요.</p>
        <FieldsEditor fields={inputs} onChange={onInputs} />
      </div>
    )
  }

  const label = (
    <Field label="칸 이름">
      <Input value={node.data.label} onChange={(e) => onNode({ ...node.data, label: e.target.value })} />
    </Field>
  )

  return (
    <div className="space-y-4 p-4">
      {node.type === 'agent' && (
        <>
          {label}
          <Field label="딥에이전트">
            <Select value={String(node.data.agent_id)} onValueChange={(v) => {
              const a = agents.find((x) => x.id === Number(v))!
              onNode({ ...node.data, agent_id: a.id, version_no: a.latest_version_no! })
            }}>
              <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent>{agents.map((a) => <SelectItem key={a.id} value={String(a.id)}>{a.name}</SelectItem>)}</SelectContent>
            </Select>
          </Field>
          <Field label="버전" hint="고정한 버전으로만 돌아요. 에이전트를 새로 게시해도 여기서 바꾸기 전까지는 그대로예요.">
            <Select value={String(node.data.version_no)} onValueChange={(v) => onNode({ ...node.data, version_no: Number(v) })}>
              <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent>
                {(versions.length ? versions : [{ version_no: node.data.version_no, note: null }]).map((v) => (
                  <SelectItem key={v.version_no} value={String(v.version_no)}>v{v.version_no}{v.note ? ` · ${v.note}` : ''}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </Field>
          <Field label="할 일" hint="{{input.key}} 나 {{칸id.key}} 로 앞에서 받은 값을 넣어요. 공유 파일은 경로가 들어가요.">
            <Textarea rows={4} value={node.data.task} onChange={(e) => onNode({ ...node.data, task: e.target.value })} />
          </Field>
          <Field label="넘길 값 (구조화 출력)" hint="짧은 값은 글·숫자로, 긴 산출물은 공유 파일로 넘겨요.">
            <FieldsEditor fields={node.data.outputs} onChange={(outputs) => onNode({ ...node.data, outputs })} />
          </Field>
        </>
      )}

      {node.type === 'approval' && (
        <>
          {label}
          <Field label="승인자">
            <Select value={node.data.approver_user_id == null ? SELF : String(node.data.approver_user_id)}
              onValueChange={(v) => onNode({ ...node.data, approver_user_id: v === SELF ? null : Number(v) })}>
              <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value={SELF}>실행한 사람</SelectItem>
                {users.map((u) => <SelectItem key={u.id} value={String(u.id)}>{u.name} · {u.dept_name}</SelectItem>)}
              </SelectContent>
            </Select>
          </Field>
          <Field label="승인자에게 보일 설명" hint="{{…}} 로 앞 칸 값을 넣을 수 있어요.">
            <Textarea rows={3} value={node.data.message} onChange={(e) => onNode({ ...node.data, message: e.target.value })} />
          </Field>
        </>
      )}

      {node.type === 'condition' && (
        <>
          {label}
          <Field label="맞는 기준">
            <Select value={node.data.match} onValueChange={(v) => onNode({ ...node.data, match: v as 'all' | 'any' })}>
              <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">규칙이 모두 맞으면 예</SelectItem>
                <SelectItem value="any">하나라도 맞으면 예</SelectItem>
              </SelectContent>
            </Select>
          </Field>
          <Field label="규칙" hint="예·아니오 갈래는 칸 오른쪽 위·아래 점에서 이어요.">
            <div className="space-y-2">
              {node.data.rules.map((r, i) => {
                const setRule = (p: Partial<ConditionRule>) => onNode({ ...node.data, rules: node.data.rules.map((x, j) => (j === i ? { ...x, ...p } : x)) })
                return (
                  <div key={i} className="space-y-1 rounded-md border p-2">
                    <Select value={r.attr} onValueChange={(v) => setRule({ attr: v })}>
                      <SelectTrigger size="sm" className="w-full"><SelectValue placeholder="값 고르기" /></SelectTrigger>
                      <SelectContent>{fields.map((f) => <SelectItem key={f.path} value={f.path}>{f.label}</SelectItem>)}</SelectContent>
                    </Select>
                    <div className="flex gap-1">
                      <Select value={r.op} onValueChange={(v) => setRule({ op: v as ConditionOp })}>
                        <SelectTrigger size="sm" className="w-32"><SelectValue /></SelectTrigger>
                        <SelectContent>{Object.entries(OPS).map(([k, v]) => <SelectItem key={k} value={k}>{v}</SelectItem>)}</SelectContent>
                      </Select>
                      <Input className="h-7" value={String(r.value)} onChange={(e) => setRule({ value: e.target.value !== '' && !Number.isNaN(Number(e.target.value)) ? Number(e.target.value) : e.target.value })} />
                      <Button size="icon-sm" variant="ghost" onClick={() => onNode({ ...node.data, rules: node.data.rules.filter((_, j) => j !== i) })}><X /></Button>
                    </div>
                  </div>
                )
              })}
              <Button size="sm" variant="outline" onClick={() => onNode({ ...node.data, rules: [...node.data.rules, { attr: fields[0]?.path ?? '', op: 'eq', value: '' }] })}>
                <Plus /> 규칙 추가
              </Button>
            </div>
          </Field>
        </>
      )}

      <Button variant="destructive" size="sm" onClick={onDelete}><Trash2 /> 칸 지우기</Button>
    </div>
  )
}
