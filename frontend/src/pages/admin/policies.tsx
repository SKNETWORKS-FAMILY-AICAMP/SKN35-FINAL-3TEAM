// 관리자: 정책 규칙 (policy_rule). priority 가 작은 것부터 보고 처음 맞는 규칙이 이긴다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus, X } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCatalog } from '@/api/hooks'
import type { ConditionOp, PolicyCondition, PolicyRule } from '@/api/types'
import { PageHeader, QueryStatus } from '@/components/layout'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Textarea } from '@/components/ui/textarea'
import { cn, DECISION, errorMessage } from '@/lib/utils'
import { config } from '@/config'

const OPS: ConditionOp[] = ['eq', 'ne', 'gt', 'gte', 'lt', 'lte', 'in', 'not_in', 'contains']
const ANY_TOOL = '*'

const blank = (): PolicyRule => ({ policy_rule_id: '', priority: 100, tool: ANY_TOOL, decision: 'ask', roles: [], conditions: [], reason: '', enabled: true })

// 값 칸에 적은 글을 JSON 으로 읽어 본다 (숫자·true·["a","b"]). 안 되면 글 그대로.
const parseValue = (s: string): unknown => { try { return JSON.parse(s) } catch { return s } }
const showValue = (v: unknown) => (typeof v === 'string' ? v : JSON.stringify(v))

function RuleDialog({ rule, isNew, onClose }: { rule: PolicyRule; isNew: boolean; onClose: () => void }) {
  const qc = useQueryClient()
  const tools = useCatalog().data?.tools ?? []
  const [r, setR] = useState(rule)
  const set = <K extends keyof PolicyRule>(k: K, v: PolicyRule[K]) => setR((x) => ({ ...x, [k]: v }))
  const conds = r.conditions ?? []
  const setCond = (i: number, c: Partial<PolicyCondition>) => set('conditions', conds.map((x, j) => (j === i ? { ...x, ...c } : x)))

  const save = useMutation({
    mutationFn: () => (isNew ? api.admin.createRule(r) : api.admin.updateRule(rule.policy_rule_id, r)),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['policy-rules'] }); toast.success('저장했어요.'); onClose() },
    onError: (e) => toast.error(errorMessage(e)),
  })

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{isNew ? '새 규칙' : r.policy_rule_id}</DialogTitle>
          <DialogDescription>조건은 모두 맞아야 이 규칙이 맞아요. 경로는 principal.…, args.…, tool.effect, envelope.label, recipient.external 같은 것을 써요.</DialogDescription>
        </DialogHeader>
        <div className="grid grid-cols-2 gap-3">
          <div className="space-y-1"><Label>규칙 ID</Label><Input disabled={!isNew} value={r.policy_rule_id} onChange={(e) => set('policy_rule_id', e.target.value)} /></div>
          <div className="space-y-1"><Label>우선순위 (작을수록 먼저)</Label><Input type="number" value={r.priority} onChange={(e) => set('priority', Number(e.target.value))} /></div>
          <div className="space-y-1">
            <Label>도구</Label>
            <Select value={r.tool} onValueChange={(v) => set('tool', v)}>
              <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value={ANY_TOOL}>모든 도구 (*)</SelectItem>
                {tools.map((t) => <SelectItem key={t.id} value={t.id}>{t.display_name} ({t.id})</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1">
            <Label>결정</Label>
            <Select value={r.decision} onValueChange={(v) => set('decision', v as PolicyRule['decision'])}>
              <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent>{Object.entries(DECISION).map(([k, d]) => <SelectItem key={k} value={k}>{d.label}</SelectItem>)}</SelectContent>
            </Select>
          </div>
          <div className="col-span-2 space-y-1">
            <Label>역할 (쉼표로 나눔, 비우면 모든 사용자)</Label>
            <Input value={r.roles.join(', ')} onChange={(e) => set('roles', e.target.value.split(',').map((s) => s.trim()).filter(Boolean))} />
          </div>
        </div>
        <div className="space-y-2">
          <Label>조건</Label>
          {conds.map((c, i) => (
            <div key={i} className="flex gap-1">
              <Input placeholder="경로 (예: args.amount)" value={c.attr} onChange={(e) => setCond(i, { attr: e.target.value })} />
              <Select value={c.op} onValueChange={(v) => setCond(i, { op: v as ConditionOp })}>
                <SelectTrigger className="w-28"><SelectValue /></SelectTrigger>
                <SelectContent>{OPS.map((o) => <SelectItem key={o} value={o}>{o}</SelectItem>)}</SelectContent>
              </Select>
              <Input placeholder={c.value_from ? '' : '값'} disabled={!!c.value_from} value={c.value_from ? '' : showValue(c.value ?? '')} onChange={(e) => setCond(i, { value: parseValue(e.target.value) })} />
              <Input placeholder="또는 비교할 경로" value={c.value_from ?? ''} onChange={(e) => setCond(i, { value_from: e.target.value || null })} />
              <Button size="icon" variant="ghost" onClick={() => set('conditions', conds.filter((_, j) => j !== i))}><X /></Button>
            </div>
          ))}
          <Button size="sm" variant="outline" onClick={() => set('conditions', [...conds, { attr: '', op: 'eq', value: '' }])}><Plus /> 조건 추가</Button>
        </div>
        <div className="space-y-1">
          <Label>사유 {r.decision !== 'allow' && <span className="text-destructive">(거부·승인 필요는 필수)</span>}</Label>
          <Textarea value={r.reason ?? ''} onChange={(e) => set('reason', e.target.value || null)} placeholder="사용자·승인자에게 보일 설명" />
        </div>
        <DialogFooter>
          <Button disabled={!r.policy_rule_id || save.isPending} onClick={() => save.mutate()}>저장</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export default function PoliciesPage() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['policy-rules'], queryFn: api.admin.rules })
  const data = q.data ?? []
  const [editing, setEditing] = useState<{ rule: PolicyRule; isNew: boolean } | null>(null)

  const update = useMutation({
    mutationFn: (r: PolicyRule) => api.admin.updateRule(r.policy_rule_id, r),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['policy-rules'] }),
    onError: (e) => toast.error(errorMessage(e)),
  })
  const remove = useMutation({
    mutationFn: (id: string) => api.admin.deleteRule(id),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['policy-rules'] }); toast.success('지웠어요.') },
    onError: (e) => toast.error(errorMessage(e)),
  })

  return (
    <div>
      <PageHeader title="정책 규칙" description="도구를 부를 때마다 위에서부터 보고 처음 맞는 규칙으로 허용·거부·승인 필요를 정해요. 맞는 규칙이 없으면 기본 결정을 따라요.">
        {config.useMock && <Button onClick={() => setEditing({ rule: blank(), isNew: true })}><Plus /> 새 규칙</Button>}
      </PageHeader>
      <div className="px-8 pb-8">
        <QueryStatus query={q} className="mb-3" />
        <div className={cn('overflow-hidden rounded-xl border bg-card', !q.data && 'hidden')}>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>순위</TableHead><TableHead>규칙</TableHead><TableHead>도구</TableHead><TableHead>결정</TableHead>
              <TableHead>조건</TableHead><TableHead>사용</TableHead><TableHead />
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.map((r) => (
              <TableRow key={r.policy_rule_id} className={r.enabled ? undefined : 'opacity-50'}>
                <TableCell>{r.priority}</TableCell>
                <TableCell>
                  <div className="max-w-56 font-medium whitespace-normal [overflow-wrap:anywhere]">{r.policy_rule_id}</div>
                  <div className="max-w-56 text-xs whitespace-normal text-muted-foreground">{r.reason}</div>
                </TableCell>
                <TableCell className="max-w-40 whitespace-normal [overflow-wrap:anywhere]"><code>{r.tool}</code>{r.roles.length > 0 && <div className="text-xs text-muted-foreground">역할: {r.roles.join(', ')}</div>}</TableCell>
                <TableCell><Badge variant={DECISION[r.decision].variant}>{DECISION[r.decision].label}</Badge></TableCell>
                <TableCell className="min-w-44 font-mono text-xs whitespace-normal [overflow-wrap:anywhere]">
                  {(r.conditions ?? []).map((c, i) => <div key={i}>{c.attr} {c.op} {c.value_from ?? showValue(c.value)}</div>)}
                </TableCell>
                <TableCell><Switch checked={r.enabled} disabled={!config.useMock} onCheckedChange={(on) => update.mutate({ ...r, enabled: on })} /></TableCell>
                <TableCell className="text-right whitespace-nowrap">
                  {config.useMock && <>
                    <Button size="sm" variant="outline" onClick={() => setEditing({ rule: r, isNew: false })}>편집</Button>{' '}
                    <Button size="sm" variant="ghost" onClick={() => confirm(`${r.policy_rule_id} 규칙을 지울까요?`) && remove.mutate(r.policy_rule_id)}>지우기</Button>
                  </>}
                </TableCell>
              </TableRow>
            ))}
            {q.isSuccess && !data.length && <TableRow><TableCell colSpan={7} className="py-8 text-center text-muted-foreground">규칙이 없어요. 모든 도구 호출이 기본 결정을 따라요.</TableCell></TableRow>}
          </TableBody>
        </Table>
        </div>
      </div>
      {editing && <RuleDialog rule={editing.rule} isNew={editing.isNew} onClose={() => setEditing(null)} />}
    </div>
  )
}
