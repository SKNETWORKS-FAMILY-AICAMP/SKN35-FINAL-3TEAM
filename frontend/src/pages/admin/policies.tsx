// 관리자: 정책 규칙 (policy_rule). priority 가 작은 것부터 보고 처음 맞는 규칙이 이긴다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { LayoutGrid, Pencil, Plus, Trash2, X } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { adminApi, type PolicyMode, type PolicyRuleWithMode } from '@/api/admin'
import { api } from '@/api/client'
import { useCatalog, useMe } from '@/api/hooks'
import type { Catalog, ConditionOp, PolicyCondition } from '@/api/types'
import { PageHeader, QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Textarea } from '@/components/ui/textarea'
import { conditionText, usesDepartments, type DepartmentNames } from '@/features/admin/policy-text'
import { ToolTile } from '@/features/templates/template-icon'
import { useT } from '@/lib/i18n'
import { cn, DECISION, errorMessage, FILL_ROWS, FILL_TABLE, ROLE_LABEL } from '@/lib/utils'
import { useConfirm } from '@/components/confirm-dialog'

const OPS: ConditionOp[] = ['eq', 'ne', 'gt', 'gte', 'lt', 'lte', 'in', 'not_in', 'contains']
const ANY_TOOL = '*'
const TONE = { allow: 'bg-success/10 text-success', ask: 'bg-warning/10 text-warning', deny: 'bg-destructive/10 text-destructive' } as const
const MEANING = { ask: '실행 전에 승인함으로 보내 승인을 받아요', deny: '실행하지 않고 사유를 알려요', allow: '그대로 실행해요' } as const
// 적용 방식 (policy_rule.mode). 관찰·가림 규칙은 결정을 바꾸지 않고, 맞으면 감사 로그에 남긴다 (core/middleware/permission.py)
// 올리기 규칙은 적용 규칙으로 정한 결정을 더 엄하게만 바꾼다 (permission/store.py)
const MODES: { value: PolicyMode; label: string; meaning: string; tone: string }[] = [
  { value: 'enforce', label: '적용', meaning: '결정대로 실제로 허용·거부·승인 요청을 해요', tone: 'bg-accent text-accent-foreground' },
  { value: 'observe', label: '관찰', meaning: '막지 않고, 맞으면 감사 로그에만 남겨요', tone: 'bg-tile-cyan/15 text-tile-cyan' },
  { value: 'mask', label: '가림', meaning: '실행은 하되 도구 응답을 가리고 감사 로그에 남겨요', tone: 'bg-tile-violet/15 text-tile-violet' },
  { value: 'escalate', label: '올리기', meaning: '다른 규칙의 결정을 더 엄하게만 바꿔요 (허용 → 상급자 승인, 거부는 그대로)', tone: 'bg-warning/10 text-warning' },
]
const modeOf = (r: PolicyRuleWithMode) => MODES.find((m) => m.value === (r.mode ?? 'enforce')) ?? MODES[0]

const blank = (): PolicyRuleWithMode => ({ policy_rule_id: '', priority: 100, tool: ANY_TOOL, decision: 'ask', mode: 'enforce', roles: [], conditions: [], reason: '', enabled: true })

// 값 칸에 적은 글을 JSON 으로 읽어 본다 (숫자·true·["a","b"]). 안 되면 글 그대로.
const parseValue = (s: string): unknown => { try { return JSON.parse(s) } catch { return s } }
const showValue = (v: unknown) => (typeof v === 'string' ? v : JSON.stringify(v))

function RuleDialog({ rule, isNew, onClose }: { rule: PolicyRuleWithMode; isNew: boolean; onClose: () => void }) {
  const t = useT()
  const qc = useQueryClient()
  const tools = useCatalog().data?.tools ?? []
  const [r, setR] = useState(rule)
  const set = <K extends keyof PolicyRuleWithMode>(k: K, v: PolicyRuleWithMode[K]) => setR((x) => ({ ...x, [k]: v }))
  const conds = r.conditions ?? []
  const setCond = (i: number, c: Partial<PolicyCondition>) => set('conditions', conds.map((x, j) => (j === i ? { ...x, ...c } : x)))

  const save = useMutation({
    mutationFn: () => (isNew ? api.admin.createRule(r) : api.admin.updateRule(rule.policy_rule_id, r)),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['policy-rules'] }); toast.success(t('저장했어요.')); onClose() },
    onError: (e) => toast.error(errorMessage(e)),
  })

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{isNew ? t('새 규칙') : r.policy_rule_id}</DialogTitle>
          <DialogDescription>{t('조건은 모두 맞아야 이 규칙이 맞아요. 경로는 principal.…, args.…, tool.effect, envelope.label, recipient.external 같은 것을 써요.')}</DialogDescription>
        </DialogHeader>
        <div className="grid grid-cols-2 gap-3">
          <div className="space-y-1"><Label>{t('규칙 ID')}</Label><Input disabled={!isNew} value={r.policy_rule_id} onChange={(e) => set('policy_rule_id', e.target.value)} /></div>
          <div className="space-y-1"><Label>{t('우선순위 (작을수록 먼저)')}</Label><Input type="number" value={r.priority} onChange={(e) => set('priority', Number(e.target.value))} /></div>
          <div className="space-y-1">
            <Label>{t('도구', undefined, '하나')}</Label>
            <Select value={r.tool} onValueChange={(v) => set('tool', v)}>
              <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value={ANY_TOOL}>{t('모든 도구 (*)')}</SelectItem>
                {tools.map((tool) => <SelectItem key={tool.id} value={tool.id}>{tool.display_name} ({tool.id})</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1">
            <Label>{t('결정')}</Label>
            <Select value={r.decision} onValueChange={(v) => set('decision', v as PolicyRuleWithMode['decision'])}>
              <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent>{Object.entries(DECISION).map(([k, d]) => <SelectItem key={k} value={k}>{t(d.label)}</SelectItem>)}</SelectContent>
            </Select>
          </div>
          <div className="col-span-2 space-y-1">
            <Label>{t('적용 방식')}</Label>
            <Select value={r.mode ?? 'enforce'} onValueChange={(v) => set('mode', v as PolicyMode)}>
              <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent>{MODES.map((m) => <SelectItem key={m.value} value={m.value}>{t(m.label, undefined, '정책')} · {t(m.meaning)}</SelectItem>)}</SelectContent>
            </Select>
          </div>
          <div className="col-span-2 space-y-1">
            <Label>{t('역할 (고르지 않으면 모든 사용자)')}</Label>
            <div className="flex flex-wrap gap-x-5 gap-y-2 rounded-md border px-3 py-2.5">
              {[...new Set([...Object.keys(ROLE_LABEL), ...rule.roles])].map((role) => (
                <label key={role} className="flex items-center gap-2 text-sm">
                  <Checkbox checked={r.roles.includes(role)} onCheckedChange={(on) => set('roles', on === true ? [...r.roles, role] : r.roles.filter((x) => x !== role))} />
                  {ROLE_LABEL[role] ? t(ROLE_LABEL[role]) : role}
                </label>
              ))}
            </div>
          </div>
        </div>
        <div className="space-y-2">
          <Label>{t('조건')}</Label>
          {conds.map((c, i) => (
            <div key={i} className="flex gap-1">
              <Input placeholder={t('경로 (예: args.amount)')} value={c.attr} onChange={(e) => setCond(i, { attr: e.target.value })} />
              <Select value={c.op} onValueChange={(v) => setCond(i, { op: v as ConditionOp })}>
                <SelectTrigger className="w-28"><SelectValue /></SelectTrigger>
                <SelectContent>{OPS.map((o) => <SelectItem key={o} value={o}>{o}</SelectItem>)}</SelectContent>
              </Select>
              <Input placeholder={c.value_from ? '' : t('값')} disabled={!!c.value_from} value={c.value_from ? '' : showValue(c.value ?? '')} onChange={(e) => setCond(i, { value: parseValue(e.target.value) })} />
              <Input placeholder={t('또는 비교할 경로')} value={c.value_from ?? ''} onChange={(e) => setCond(i, { value_from: e.target.value || null })} />
              <Button size="icon" variant="ghost" onClick={() => set('conditions', conds.filter((_, j) => j !== i))}><X /></Button>
            </div>
          ))}
          <Button size="sm" variant="outline" onClick={() => set('conditions', [...conds, { attr: '', op: 'eq', value: '' }])}><Plus /> {t('조건 추가')}</Button>
        </div>
        <div className="space-y-1">
          <Label>{t('사유')} {r.decision !== 'allow' && <span className="text-destructive">{t('(거부·승인 필요는 필수)')}</span>}</Label>
          <Textarea value={r.reason ?? ''} onChange={(e) => set('reason', e.target.value || null)} placeholder={t('사용자·승인자에게 보일 설명')} />
        </div>
        <DialogFooter>
          <Button disabled={!r.policy_rule_id || save.isPending} onClick={() => save.mutate()}>{t('저장')}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

// 대상 칸: 도구 이름과 조건을 읽을 수 있는 말로. 줄인 값과 원래 값(도구 id, 조건 경로)은 마우스를 올리면 보인다
function Target({ rule, catalog, deptNames }: { rule: PolicyRuleWithMode; catalog?: Catalog; deptNames?: DepartmentNames }) {
  const t = useT()
  const tool = catalog?.tools.find((x) => x.id === rule.tool)
  const conditions = rule.conditions ?? []
  return (
    <div className="flex items-center gap-2.5">
      {rule.tool === ANY_TOOL || !catalog
        ? <span aria-hidden className="grid size-8 shrink-0 place-items-center rounded-lg bg-primary/10 text-primary"><LayoutGrid className="size-4" /></span>
        : <ToolTile tool={tool ?? { id: rule.tool }} catalog={catalog} />}
      <div className="min-w-0">
        <div className="line-clamp-1 text-sm font-medium break-all" title={rule.tool}>{rule.tool === ANY_TOOL ? t('모든 도구') : tool?.display_name ?? rule.tool}</div>
        {conditions.length > 0 && (
          <div title={conditions.map((c) => `${conditionText(t, c, deptNames, true)}\n(${c.attr} ${c.op} ${c.value_from ?? showValue(c.value)})`).join('\n')} className="line-clamp-2 text-xs break-keep text-muted-foreground [overflow-wrap:anywhere]">
            {conditions.map((c) => conditionText(t, c, deptNames)).join(' · ')}
          </div>
        )}
      </div>
    </div>
  )
}

export default function PoliciesPage() {
  const [ask, askDialog] = useConfirm()
  const t = useT()
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['policy-rules'], queryFn: api.admin.rules })
  const data: PolicyRuleWithMode[] = q.data ?? []
  const [editing, setEditing] = useState<{ rule: PolicyRuleWithMode; isNew: boolean } | null>(null)
  const [tab, setTab] = useState<'all' | 'on' | 'off'>('all')
  const canEdit = !!useMe().data?.is_admin // 보기 권한만 받은 사람은 읽기만 한다
  const catalog = useCatalog().data
  // 조건에 부서 번호가 들어 있을 때만 이름을 찾는다. 직원 관리 권한이 없으면 못 받아 오고, 그때는 '부서: 3곳' 처럼 보인다
  const depts = useQuery({ queryKey: ['admin-departments'], queryFn: adminApi.departments, enabled: data.some((r) => usesDepartments(r.conditions)), retry: false })
  const deptNames = depts.data && new Map(depts.data.map((d) => [d.id, d.name]))
  const roleLabel = (name: string) => (ROLE_LABEL[name] ? t(ROLE_LABEL[name]) : name)
  const ruleTitle = (r: PolicyRuleWithMode) => (r.tool === 'schedule_notification' ? t('알림 예약 승인') : r.policy_rule_id.startsWith('system-') ? t('기본 도구 권한') : r.policy_rule_id.startsWith('org-') ? t('부서 권한 규칙') : r.policy_rule_id)

  const update = useMutation({
    mutationFn: ({ id, on }: { id: string; on: boolean }) => adminApi.setRuleEnabled(id, on), // PATCH: 켜짐만 바꾼다
    onSuccess: () => qc.invalidateQueries({ queryKey: ['policy-rules'] }),
    onError: (e) => toast.error(errorMessage(e)),
  })
  const remove = useMutation({
    mutationFn: (id: string) => api.admin.deleteRule(id),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['policy-rules'] }); toast.success(t('지웠어요.')) },
    onError: (e) => toast.error(errorMessage(e)),
  })

  const rows = data.filter((r) => (tab === 'all' ? true : tab === 'on' ? r.enabled : !r.enabled))

  return (
    <div className="pb-10">
      <PageHeader title={t('정책 규칙')} description={t('도구를 부를 때마다 순위가 앞선 규칙부터 보고 처음 맞는 규칙으로 허용·거부·승인 필요를 정해요. 맞는 규칙이 없으면 기본 결정을 따라요.')}>
        {canEdit && <Button onClick={() => setEditing({ rule: blank(), isNew: true })}><Plus /> {t('규칙 추가')}</Button>}
      </PageHeader>
      <nav role="tablist" aria-label={t('규칙 상태')} className="mx-8 flex gap-6 border-b">
        {([['all', '전체', data.length], ['on', '켜짐'], ['off', '꺼짐']] as [typeof tab, string, number?][]).map(([key, label, n]) => (
          <button key={key} type="button" role="tab" aria-selected={tab === key} onClick={() => setTab(key)}
            className={cn('-mb-px flex h-10 items-center border-b-2 text-sm', tab === key ? 'border-primary font-semibold text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground')}>
            {t(label)}{n ? <span className="ml-1.5 rounded-full bg-accent px-1.5 text-[11px] text-accent-foreground tabular-nums">{n}</span> : null}
          </button>
        ))}
      </nav>
      <div className="grid gap-4 px-8 pt-5 xl:grid-cols-[minmax(0,1fr)_300px]">
        <div className="flex min-w-0 flex-col">
          <QueryStatus query={q} className="mb-3" />
          <div className={cn('flex-1 overflow-hidden rounded-xl border bg-card', rows.length >= FILL_ROWS && FILL_TABLE, !q.data && 'hidden')}>
            <Table>
              <TableHeader className="bg-surface-2 [&_th]:h-10 [&_th]:px-2.5 [&_th]:text-xs [&_th]:font-normal [&_th]:text-muted-foreground">
                <TableRow>
                  <TableHead className="w-14 pl-4!">{t('순위')}</TableHead><TableHead>{t('규칙')}</TableHead><TableHead>{t('대상')}</TableHead><TableHead>{t('동작')}</TableHead>
                  <TableHead>{t('적용 범위')}</TableHead><TableHead>{t('켜짐')}</TableHead><TableHead />
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((r) => (
                  // 줄 높이는 내용과 상관없이 모두 같다: 칸마다 줄 수를 제한하고(line-clamp) 넘치는 글은 마우스를 올리면 보인다
                  <TableRow key={r.policy_rule_id} className={cn('h-[73px] [&_td]:px-2.5 [&_td]:py-2.5', !r.enabled && 'opacity-55')}>
                    <TableCell className="pl-4! text-muted-foreground tabular-nums">{r.priority}</TableCell>
                    <TableCell className="min-w-44">
                      <div title={r.policy_rule_id} className="line-clamp-1 max-w-72 text-sm font-semibold break-all whitespace-normal">{ruleTitle(r)}</div>
                      {ruleTitle(r) !== r.policy_rule_id && <div title={r.policy_rule_id} className="line-clamp-1 max-w-72 text-xs break-all whitespace-normal text-muted-foreground">{r.policy_rule_id}</div>}
                      {r.reason && <div title={r.reason} className={cn('max-w-72 text-xs whitespace-normal text-muted-foreground [overflow-wrap:anywhere]', ruleTitle(r) === r.policy_rule_id ? 'line-clamp-2 break-keep' : 'line-clamp-1 break-all')}>{r.reason}</div>}
                    </TableCell>
                    <TableCell className="min-w-52 whitespace-normal"><Target rule={r} catalog={catalog} deptNames={deptNames} /></TableCell>
                    <TableCell>
                      <span className={cn('inline-flex h-6 items-center gap-1.5 rounded-full px-2.5 text-xs font-medium whitespace-nowrap', TONE[r.decision])}>
                        <i aria-hidden className="size-1.5 rounded-full bg-current" />{t(DECISION[r.decision].label)}
                      </span>
                      {modeOf(r).value !== 'enforce' && (
                        <span title={t(modeOf(r).meaning)} className={cn('mt-1 flex h-5 w-fit items-center rounded-full px-2 text-[11px] font-medium whitespace-nowrap', modeOf(r).tone)}>{t(modeOf(r).label, undefined, '정책')}</span>
                      )}
                    </TableCell>
                    <TableCell className="min-w-24 text-sm break-keep whitespace-normal [overflow-wrap:anywhere]">{r.roles.length ? <span title={r.roles.map(roleLabel).join(', ')} className="line-clamp-2">{r.roles.map(roleLabel).join(', ')}</span> : <span className="whitespace-nowrap">{t('모든 사용자')}</span>}</TableCell>
                    <TableCell><Switch aria-label={t('{id} 켜기', { id: r.policy_rule_id })} checked={r.enabled} disabled={!canEdit} onCheckedChange={async (on) => {
                      if (await ask({
                        title: on ? t('{id} 규칙을 켤까요?', { id: r.policy_rule_id }) : t('{id} 규칙을 끌까요?', { id: r.policy_rule_id }),
                        description: t('모든 직원의 에이전트와 워크플로에 바로 적용돼요.'), action: on ? t('켜기') : t('끄기'), destructive: !on,
                      })) update.mutate({ id: r.policy_rule_id, on })
                    }} /></TableCell>
                    <TableCell className="pr-3! text-right whitespace-nowrap">
                      {canEdit && <><Button size="icon" variant="ghost" className="size-8 text-muted-foreground" aria-label={t('편집')} title={t('편집')} onClick={() => setEditing({ rule: r, isNew: false })}><Pencil /></Button>
                      <Button size="icon" variant="ghost" className="size-8 text-muted-foreground hover:text-destructive" aria-label={t('지우기')} title={t('지우기')} onClick={async () => { if (await ask({ title: t('{id} 규칙을 지울까요?', { id: r.policy_rule_id }) })) remove.mutate(r.policy_rule_id) }}><Trash2 /></Button></>}
                    </TableCell>
                  </TableRow>
                ))}
                {q.isSuccess && !rows.length && (
                  <TableRow><TableCell colSpan={7} className="py-10 text-center text-muted-foreground">
                    {data.length ? t('이 상태의 규칙이 없어요.') : t('규칙이 없어요. 모든 도구 호출이 기본 결정을 따라요.')}
                  </TableCell></TableRow>
                )}
              </TableBody>
            </Table>
          </div>
        </div>

        {/* 카드 길이는 왼쪽 표와 같게 늘어나고, 표가 길면 설명이 스크롤을 따라온다 */}
        <aside className="rounded-xl border bg-card p-5">
          <div className="grid grid-cols-[auto_minmax(0,1fr)] items-center gap-x-4 gap-y-3 text-[13px] break-keep xl:sticky xl:top-4 xl:h-full xl:max-h-[36rem] xl:content-between">
            <h2 className="col-span-2 text-base font-bold">{t('동작 종류')}</h2>
            <dl className="contents">
              {(['ask', 'deny', 'allow'] as const).map((d) => (
                <div key={d} className="contents">
                  <dt className={cn('flex h-6 items-center justify-center gap-1.5 rounded-full px-2.5 text-xs font-medium whitespace-nowrap', TONE[d])}><i aria-hidden className="size-1.5 rounded-full bg-current" />{t(DECISION[d].label)}</dt>
                  <dd className="text-muted-foreground">{t(MEANING[d])}</dd>
                </div>
              ))}
            </dl>
            <h2 className="col-span-2 mt-2 border-t pt-4 text-base font-bold">{t('적용 방식')}</h2>
            <dl className="contents">
              {MODES.map((m) => (
                <div key={m.value} className="contents">
                  <dt className={cn('flex h-6 items-center justify-center rounded-full px-2.5 text-xs font-medium whitespace-nowrap', m.tone)}>{t(m.label, undefined, '정책')}</dt>
                  <dd className="text-muted-foreground">{t(m.meaning)}</dd>
                </div>
              ))}
            </dl>
            <p className="col-span-2 mt-1 border-t pt-3 text-xs leading-relaxed text-muted-foreground">{t('조건이 여러 개면 모두 맞아야 그 규칙이 맞아요. 거부·승인 필요 규칙의 사유는 사용자와 승인자에게 보여요.')}</p>
          </div>
        </aside>
      </div>
      {askDialog}
      {editing && <RuleDialog rule={editing.rule} isNew={editing.isNew} onClose={() => setEditing(null)} />}
    </div>
  )
}
