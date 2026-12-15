// 관리자: 정책 규칙 (policy_rule). priority 가 작은 것부터 보고 처음 맞는 규칙이 이긴다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus, X } from 'lucide-react'
import { Fragment, useState } from 'react'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCatalog } from '@/api/hooks'
import type { ConditionOp, PolicyCondition, PolicyRule } from '@/api/types'
import { PageHeader, QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Textarea } from '@/components/ui/textarea'
import { cn, DECISION, errorMessage } from '@/lib/utils'

const OPS: ConditionOp[] = ['eq', 'ne', 'gt', 'gte', 'lt', 'lte', 'in', 'not_in', 'contains']
const ANY_TOOL = '*'
const TONE = { allow: 'bg-success/10 text-success', ask: 'bg-warning/10 text-warning', deny: 'bg-destructive/10 text-destructive' } as const
const MEANING = { ask: '실행 전에 승인함으로 보내 승인을 받아요', deny: '실행하지 않고 사유를 알려요', allow: '그대로 실행해요' } as const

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
  const [tab, setTab] = useState<'all' | 'on' | 'off'>('all')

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

  const rows = data.filter((r) => (tab === 'all' ? true : tab === 'on' ? r.enabled : !r.enabled))

  return (
    <div className="pb-10">
      <PageHeader title="정책 규칙" description="도구를 부를 때마다 순위가 앞선 규칙부터 보고 처음 맞는 규칙으로 허용·거부·승인 필요를 정해요. 맞는 규칙이 없으면 기본 결정을 따라요.">
        <Button onClick={() => setEditing({ rule: blank(), isNew: true })}><Plus /> 규칙 추가</Button>
      </PageHeader>
      <nav role="tablist" aria-label="규칙 상태" className="mx-8 flex gap-6 border-b">
        {([['all', '전체', data.length], ['on', '켜짐'], ['off', '꺼짐']] as [typeof tab, string, number?][]).map(([key, label, n]) => (
          <button key={key} type="button" role="tab" aria-selected={tab === key} onClick={() => setTab(key)}
            className={cn('-mb-px flex h-10 items-center border-b-2 text-sm', tab === key ? 'border-primary font-semibold text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground')}>
            {label}{n ? <span className="ml-1.5 rounded-full bg-accent px-1.5 text-[11px] text-accent-foreground tabular-nums">{n}</span> : null}
          </button>
        ))}
      </nav>
      <div className="grid gap-4 px-8 pt-5 xl:grid-cols-[minmax(0,1fr)_320px]">
        <div className="min-w-0">
          <QueryStatus query={q} className="mb-3" />
          <div className={cn('overflow-hidden rounded-xl border bg-card', !q.data && 'hidden')}>
            <Table>
              <TableHeader className="bg-surface-2 [&_th]:h-10 [&_th]:text-xs [&_th]:font-normal [&_th]:text-muted-foreground">
                <TableRow>
                  <TableHead className="w-14 pl-4">순위</TableHead><TableHead>규칙</TableHead><TableHead>대상</TableHead><TableHead>동작</TableHead>
                  <TableHead>적용 범위</TableHead><TableHead>켜짐</TableHead><TableHead />
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((r) => (
                  <TableRow key={r.policy_rule_id} className={cn('[&_td]:py-3', !r.enabled && 'opacity-55')}>
                    <TableCell className="pl-4 text-muted-foreground tabular-nums">{r.priority}</TableCell>
                    <TableCell>
                      <div className="max-w-60 text-sm font-semibold whitespace-normal [overflow-wrap:anywhere]">{r.policy_rule_id}</div>
                      {r.reason && <div className="max-w-60 text-xs whitespace-normal text-muted-foreground">{r.reason}</div>}
                    </TableCell>
                    <TableCell className="max-w-56 whitespace-normal">
                      <span className="inline-block rounded-full border bg-surface-2 px-2.5 py-0.5 font-mono text-xs [overflow-wrap:anywhere]">{r.tool === ANY_TOOL ? '모든 도구' : r.tool}</span>
                      {(r.conditions ?? []).map((c, i) => <div key={i} className="mt-1 font-mono text-[11px] text-muted-foreground [overflow-wrap:anywhere]">{c.attr} {c.op} {c.value_from ?? showValue(c.value)}</div>)}
                    </TableCell>
                    <TableCell>
                      <span className={cn('inline-flex h-6 items-center gap-1.5 rounded-full px-2.5 text-xs font-medium whitespace-nowrap', TONE[r.decision])}>
                        <i aria-hidden className="size-1.5 rounded-full bg-current" />{DECISION[r.decision].label}
                      </span>
                    </TableCell>
                    <TableCell className="text-sm whitespace-normal">{r.roles.length ? r.roles.join(', ') : '모든 사용자'}</TableCell>
                    <TableCell><Switch aria-label={`${r.policy_rule_id} 켜기`} checked={r.enabled} onCheckedChange={(on) => update.mutate({ ...r, enabled: on })} /></TableCell>
                    <TableCell className="pr-4 text-right whitespace-nowrap">
                      <Button size="sm" variant="outline" onClick={() => setEditing({ rule: r, isNew: false })}>편집</Button>{' '}
                      <Button size="sm" variant="ghost" onClick={() => confirm(`${r.policy_rule_id} 규칙을 지울까요?`) && remove.mutate(r.policy_rule_id)}>지우기</Button>
                    </TableCell>
                  </TableRow>
                ))}
                {q.isSuccess && !rows.length && (
                  <TableRow><TableCell colSpan={7} className="py-10 text-center text-muted-foreground">
                    {data.length ? '이 상태의 규칙이 없어요.' : '규칙이 없어요. 모든 도구 호출이 기본 결정을 따라요.'}
                  </TableCell></TableRow>
                )}
              </TableBody>
            </Table>
          </div>
        </div>

        <aside className="self-start rounded-xl border bg-card p-5">
          <h2 className="text-base font-bold">동작 종류</h2>
          <dl className="mt-3 grid grid-cols-[auto_1fr] items-center gap-x-4 gap-y-3 text-[13px]">
            {(['ask', 'deny', 'allow'] as const).map((d) => (
              <Fragment key={d}>
                <dt><span className={cn('inline-flex h-6 items-center gap-1.5 rounded-full px-2.5 text-xs font-medium whitespace-nowrap', TONE[d])}><i aria-hidden className="size-1.5 rounded-full bg-current" />{DECISION[d].label}</span></dt>
                <dd className="text-muted-foreground">{MEANING[d]}</dd>
              </Fragment>
            ))}
          </dl>
          <p className="mt-4 border-t pt-3 text-xs leading-relaxed text-muted-foreground">조건이 여러 개면 모두 맞아야 그 규칙이 맞아요. 거부·승인 필요 규칙의 사유는 사용자와 승인자에게 보여요.</p>
        </aside>
      </div>
      {editing && <RuleDialog rule={editing.rule} isNew={editing.isNew} onClose={() => setEditing(null)} />}
    </div>
  )
}
