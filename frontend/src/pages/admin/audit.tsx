// 관리자: 감사 로그 (audit_log). 추가만 되는 기록이라 보기만 한다.
import { useInfiniteQuery, useMutation, useQuery } from '@tanstack/react-query'
import type { LucideIcon } from 'lucide-react'
import { Brain, CalendarDays, CircleDot, Copy, Download, FileText, KeyRound, LayoutTemplate, Play, Plug, Rocket, Send, Share2, ShieldCheck, Trash2, Users, Wrench, X } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { useSearchParams } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCatalog } from '@/api/hooks'
import type { AuditLog, AuditLogQuery } from '@/api/types'
import { PageHeader, QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useT, type T } from '@/lib/i18n'
import { APPROVAL_STATUS, cn, DECISION, errorMessage, formatTime } from '@/lib/utils'

const PAGE_SIZE = 20
const ALL = 'all'

export default function AuditPage() {
  const t = useT()
  const tools = useCatalog().data?.tools ?? []
  const users = useQuery({ queryKey: ['users', ''], queryFn: () => api.users('') }).data ?? []
  const [link] = useSearchParams() // 대시보드의 '실패한 에이전트 실행'이 조건을 주소에 담아 연다
  const [filter, setFilter] = useState<AuditLogQuery>(() => ({
    event_type: link.get('event_type') ?? undefined, tool_ok: link.has('tool_ok') ? link.get('tool_ok') === 'true' : undefined,
    from: link.get('from') ?? undefined, to: link.get('to') ?? undefined,
  }))
  const [open, setOpen] = useState<AuditLog | null>(null)
  const set = (k: keyof AuditLogQuery, v: string) => setFilter((f) => ({ ...f, [k]: v === ALL || v === '' ? undefined : k === 'user_id' ? Number(v) : v }))

  const q = useInfiniteQuery({
    queryKey: ['audit', filter],
    queryFn: ({ pageParam }) => api.admin.auditLogs({ ...filter, cursor: pageParam, limit: PAGE_SIZE }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  })
  const rows = q.data?.pages.flatMap((p) => p.items) ?? []
  const csv = useMutation({ mutationFn: () => api.admin.auditCsv(filter), onError: (e) => toast.error(errorMessage(e)) }) // 기간·줄 수 제한은 서버가 알려 준다
  const dated = !!filter.from && !!filter.to

  const same = open?.run_id ? rows.filter((l) => l.run_id === open.run_id).sort((a, b) => a.ts.localeCompare(b.ts)) : []
  const copy = (l: AuditLog) => navigator.clipboard.writeText(JSON.stringify(l, null, 2)).then(() => toast.success(t('원본 JSON 을 복사했어요.')), () => toast.error(t('복사하지 못했어요.')))
  const trigger = 'h-9 rounded-[10px] bg-card text-[13px]'

  return (
    <div className="pb-10">
      <PageHeader title={t('감사 로그')} description={t('도구 호출마다 누가, 어떤 규칙으로, 어떻게 판정됐는지 남아요. 긴 인자와 개인정보는 가려서 저장돼요.')}>
        <Button variant="outline" disabled={!dated || csv.isPending} title={dated ? undefined : t('시작과 끝 날짜를 고르면 받을 수 있어요.')} onClick={() => csv.mutate()}><Download /> {t('CSV 내려받기')}</Button>
      </PageHeader>
      <div className="flex flex-wrap items-center gap-2 px-8 pb-4">
        <Select value={filter.user_id ? String(filter.user_id) : ALL} onValueChange={(v) => set('user_id', v)}>
          <SelectTrigger size="sm" className={cn(trigger, 'w-40')} aria-label={t('사용자')}><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>{t('사용자: 전체')}</SelectItem>
            {users.map((u) => <SelectItem key={u.id} value={String(u.id)}>{u.name}</SelectItem>)}
          </SelectContent>
        </Select>
        <Select value={filter.tool_name ?? ALL} onValueChange={(v) => set('tool_name', v)}>
          <SelectTrigger size="sm" className={cn(trigger, 'w-48')} aria-label={t('도구')}><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>{t('도구: 전체')}</SelectItem>
            {tools.map((tool) => <SelectItem key={tool.id} value={tool.id}>{tool.display_name}</SelectItem>)}
          </SelectContent>
        </Select>
        <Select value={filter.decision ?? ALL} onValueChange={(v) => set('decision', v)}>
          <SelectTrigger size="sm" className={cn(trigger, 'w-36')} aria-label={t('판정')}><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>{t('판정: 전체')}</SelectItem>
            {(['allow', 'ask', 'deny'] as const).map((d) => <SelectItem key={d} value={d}>{t(DECISION[d].label)}</SelectItem>)}
          </SelectContent>
        </Select>
        <label className={cn('flex items-center gap-1.5 border px-3', trigger)}>
          <CalendarDays aria-hidden className="size-4 text-muted-foreground" />
          <input type="date" aria-label={t('시작 날짜')} className="bg-transparent outline-none" value={filter.from ?? ''} onChange={(e) => set('from', e.target.value)} />
          <span className="text-muted-foreground">–</span>
          <input type="date" aria-label={t('끝 날짜')} className="bg-transparent outline-none" value={filter.to ?? ''} onChange={(e) => set('to', e.target.value)} />
        </label>
        {filter.event_type && (
          <Button variant="outline" className={trigger} title={t('이 조건 빼기')} onClick={() => setFilter(({ event_type: _, tool_ok: __, ...rest }) => rest)}>
            {eventOf(filter.event_type, t).label}{filter.tool_ok === false && ` · ${t('실패')}`} <X />
          </Button>
        )}
        {q.data && <span className="ml-auto text-xs text-muted-foreground">{t('불러온 기록 {n}건', { n: rows.length })}{q.hasNextPage && t(' · 더 있음')}</span>}
      </div>

      <div className="grid gap-4 px-8 xl:grid-cols-[minmax(0,1fr)_340px]">
        <div className="min-w-0">
          <QueryStatus query={q} className="mb-3" />
          <div className={cn('overflow-hidden rounded-xl border bg-card', !q.data && 'hidden')}>
            <Table>
              <TableHeader className="bg-surface-2 [&_th]:h-10 [&_th]:text-xs [&_th]:font-normal [&_th]:text-muted-foreground">
                <TableRow>
                  <TableHead className="pl-4">{t('시각')}</TableHead><TableHead>{t('사용자')}</TableHead><TableHead>{t('에이전트', undefined, '하나')}</TableHead>
                  <TableHead>{t('이벤트')}</TableHead><TableHead>{t('대상')}</TableHead><TableHead>{t('결과')}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((l) => {
                  const ev = eventOf(l.event_type, t)
                  const res = resultOf(l, t)
                  return (
                    <TableRow key={l.id} aria-selected={open?.id === l.id} className={cn('cursor-pointer [&_td]:py-2.5', open?.id === l.id && 'bg-accent/60 hover:bg-accent/60')} onClick={() => setOpen(l)}>
                      <TableCell className="pl-4 text-xs text-muted-foreground tabular-nums">{formatTime(l.ts)}</TableCell>
                      <TableCell className="text-sm">{l.user.name}</TableCell>
                      <TableCell className="max-w-44 truncate text-sm">{l.agent_name ?? '—'}</TableCell>
                      <TableCell><EventChip event={ev} /></TableCell>
                      <TableCell className="max-w-48 truncate text-xs">{l.tool_name ? <span className="font-mono">{l.tool_name}</span> : typeof l.context?.name === 'string' ? l.context.name : '—'}</TableCell>
                      <TableCell><Chip tone={res.tone}>{res.label}</Chip></TableCell>
                    </TableRow>
                  )
                })}
                {q.isSuccess && !rows.length && <TableRow><TableCell colSpan={6} className="py-10 text-center text-muted-foreground">{t('조건에 맞는 기록이 없어요.')}</TableCell></TableRow>}
              </TableBody>
            </Table>
          </div>
          {q.hasNextPage && (
            <div className="pt-4 text-center">
              <Button variant="outline" onClick={() => q.fetchNextPage()} disabled={q.isFetchingNextPage}>{t('더 보기')}</Button>
            </div>
          )}
        </div>

        <aside className="self-start rounded-xl border bg-card p-5 xl:sticky xl:top-4">
          {!open ? (
            <p className="py-8 text-center text-sm text-muted-foreground">{t('기록을 누르면 자세한 내용이 여기 보여요.')}</p>
          ) : (
            <div className="grid grid-cols-[minmax(0,1fr)] gap-4">
              <div className="flex items-start gap-3">
                <EventIcon event={eventOf(open.event_type, t)} big />
                <div className="min-w-0 flex-1">
                  <h2 className="text-base font-bold">{eventOf(open.event_type, t).label} · {resultOf(open, t).label}</h2>
                  <p className="truncate text-xs text-muted-foreground">{formatTime(open.ts)}{open.run_id && ` · ${open.run_id}`}</p>
                </div>
                <Button size="icon-sm" variant="ghost" aria-label={t('닫기')} onClick={() => setOpen(null)}><X /></Button>
              </div>
              <dl className="divide-y overflow-hidden rounded-[10px] border text-[13px]">
                {([
                  [t('사용자'), [open.user.name, open.user.dept_name].filter(Boolean).join(' · ')],
                  ...(requesterOf(open) ? [[t('요청한 사람'), requesterOf(open)]] : []),
                  [t('에이전트', undefined, '하나'), open.agent_name ?? '—'],
                  [t('도구', undefined, '하나'), open.tool_name ?? '—'],
                  [t('판정'), open.decision ? `${t(DECISION[open.decision].label)}${open.rule_id ? ` (${open.rule_id})` : t(' (기본 결정)')}` : '—'],
                  [t('승인', undefined, '항목'), open.approval ? (APPROVAL_STATUS[open.approval] ? t(APPROVAL_STATUS[open.approval], undefined, '상태') : open.approval) : '—'],
                  [t('실행'), isNote(open) ? '—' : open.executed ? (open.tool_ok === false ? t('실패') : t('됨')) : t('안 됨')],
                ] as [string, string][]).map(([k, v]) => (
                  <div key={k} className="grid grid-cols-[72px_1fr] gap-2 px-3 py-2.5">
                    <dt className="text-xs text-muted-foreground">{k}</dt><dd className="min-w-0 [overflow-wrap:anywhere]">{v}</dd>
                  </div>
                ))}
              </dl>
              {open.reason && <p className="rounded-[10px] bg-surface-2 px-3 py-2.5 text-[13px]">{open.reason}</p>}
              {typeof open.context?.failure === 'string' && (
                <div className="rounded-[10px] bg-destructive/10 px-3 py-2.5 text-[13px]"><b className="font-semibold">{t('실패한 이유')}</b><p className="[overflow-wrap:anywhere]">{open.context.failure}</p></div>
              )}
              {same.length > 1 && (
                <div>
                  <p className="mb-2 text-xs text-muted-foreground">{t('같은 실행의 기록')} <span className="text-muted-foreground/80">{t('(불러온 것 중)')}</span></p>
                  <ul className="grid gap-1.5 text-[13px]">
                    {same.map((l) => (
                      <li key={l.id}>
                        <button type="button" onClick={() => setOpen(l)} className={cn('flex w-full items-center gap-2 rounded-md px-1 text-left hover:bg-muted', l.id === open.id && 'font-semibold')}>
                          <i aria-hidden className={cn('size-2 shrink-0 rounded-full', DOT[resultOf(l, t).tone])} />
                          <span className="text-xs text-muted-foreground tabular-nums">{formatTime(l.ts)}</span>
                          <span className="min-w-0 truncate">{l.tool_name ?? eventOf(l.event_type, t).label} · {resultOf(l, t).label}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {(['arguments', 'context'] as const).map((k) => open[k] && (
                <details key={k} className="text-xs">
                  <summary className="cursor-pointer text-muted-foreground">{k === 'arguments' ? t('인자') : t('맥락')} ({k})</summary>
                  <pre className="mt-1.5 max-h-60 overflow-auto rounded-md bg-surface-2 p-2">{JSON.stringify(open[k], null, 2)}</pre>
                </details>
              ))}
              <Button variant="secondary" className="w-full" onClick={() => copy(open)}><Copy /> {t('원본 JSON 복사')}</Button>
            </div>
          )}
        </aside>
      </div>
    </div>
  )
}

// 이벤트 종류: 서버가 남기는 event_type 중 아는 것만 이름을 붙이고, 모르는 것은 그대로 보인다
type Event = { label: string; icon: LucideIcon; tile: string }
const EVENTS: Record<string, Event> = {
  tool_call: { label: '도구 호출', icon: Wrench, tile: 'bg-tile-blue' },
  agent_run_finished: { label: '실행 끝', icon: Play, tile: 'bg-tile-violet' },
  agent_test_finished: { label: '테스트 실행', icon: Play, tile: 'bg-tile-violet' },
  policy_changed: { label: '정책 변경', icon: ShieldCheck, tile: 'bg-tile-pink' },
  policy_masked: { label: '정책 판단', icon: ShieldCheck, tile: 'bg-tile-pink' },
  policy_observed: { label: '정책 판단', icon: ShieldCheck, tile: 'bg-tile-pink' },
  screen_role_assigned: { label: '화면 권한', icon: KeyRound, tile: 'bg-tile-cyan' },
  screen_role_changed: { label: '화면 권한', icon: KeyRound, tile: 'bg-tile-cyan' },
  screen_role_revoked: { label: '화면 권한', icon: KeyRound, tile: 'bg-tile-cyan' },
  delivery_sent: { label: '문서 내용 전달', icon: Send, tile: 'bg-tile-blue' },
  approval_decided: { label: '승인 결정', icon: ShieldCheck, tile: 'bg-tile-green' },
  share_decided: { label: '공유 결정', icon: Share2, tile: 'bg-tile-green' },
  agent_published: { label: '에이전트 게시', icon: Rocket, tile: 'bg-tile-violet' },
  workflow_published: { label: '워크플로 게시', icon: Rocket, tile: 'bg-tile-violet' },
  workflow_deleted: { label: '워크플로 삭제됨', icon: Trash2, tile: 'bg-tile-orange' },
  agent_deleted: { label: '에이전트 삭제됨', icon: Trash2, tile: 'bg-tile-orange' },
  agent_share_stopped: { label: '에이전트 공유 종료', icon: Share2, tile: 'bg-tile-pink' },
  memory_write: { label: '기억 저장', icon: Brain, tile: 'bg-tile-green' },
  egress_blocked: { label: '외부 전송 막음', icon: Send, tile: 'bg-tile-pink' },
  model_egress: { label: '외부 모델 사용', icon: Send, tile: 'bg-tile-violet' },
  prompt_risk: { label: '지시문 공격 의심', icon: ShieldCheck, tile: 'bg-tile-pink' },
  login_failed: { label: '로그인 실패', icon: KeyRound, tile: 'bg-tile-orange' },
  password_changed: { label: '비밀번호 변경', icon: KeyRound, tile: 'bg-tile-orange' },
  password_reset_issued: { label: '비밀번호 재설정', icon: KeyRound, tile: 'bg-tile-orange' },
  user_created: { label: '계정 추가', icon: Users, tile: 'bg-tile-green' },
  user_changed: { label: '직원 정보 변경', icon: Users, tile: 'bg-tile-green' },
  user_deactivated: { label: '퇴사 처리', icon: Users, tile: 'bg-tile-orange' },
  user_reactivated: { label: '계정 다시 켜기', icon: Users, tile: 'bg-tile-green' },
  user_departments_changed: { label: '추가 부서 변경', icon: Users, tile: 'bg-tile-green' },
  mcp_server_created: { label: 'MCP 서버 등록', icon: Plug, tile: 'bg-tile-violet' },
  mcp_server_changed: { label: 'MCP 서버 변경', icon: Plug, tile: 'bg-tile-violet' },
  mcp_server_deleted: { label: 'MCP 서버 삭제', icon: Plug, tile: 'bg-tile-violet' },
  template_created: { label: '템플릿 추가', icon: LayoutTemplate, tile: 'bg-tile-blue' },
  template_changed: { label: '템플릿 변경', icon: LayoutTemplate, tile: 'bg-tile-blue' },
  template_deleted: { label: '템플릿 삭제', icon: LayoutTemplate, tile: 'bg-tile-blue' },
  knowledge_registered: { label: '문서 등록', icon: FileText, tile: 'bg-tile-blue' },
  knowledge_file_download: { label: '문서 파일 받음', icon: FileText, tile: 'bg-tile-blue' },
  knowledge_visibility_changed: { label: '문서 검색 사용 변경', icon: FileText, tile: 'bg-tile-blue' },
  knowledge_parse_retried: { label: '문서 다시 처리', icon: FileText, tile: 'bg-tile-blue' },
  knowledge_partial_accepted: { label: '읽힌 부분만 쓰기 승인', icon: FileText, tile: 'bg-tile-blue' },
  knowledge_delete_requested: { label: '부서 문서 삭제 요청', icon: FileText, tile: 'bg-tile-orange' },
  knowledge_deleted: { label: '전사 문서 삭제', icon: FileText, tile: 'bg-tile-pink' },
  knowledge_delete_finalized: { label: '부서 문서 삭제', icon: FileText, tile: 'bg-tile-pink' },
}
const eventOf = (type: string, t: T): Event => {
  const e = EVENTS[type]
  return e ? { ...e, label: t(e.label) } : { label: type, icon: CircleDot, tile: 'bg-tile-yellow' }
}

function EventIcon({ event, big }: { event: Event; big?: boolean }) {
  const Icon = event.icon
  return <span aria-hidden className={cn('grid shrink-0 place-items-center text-white', event.tile, big ? 'size-8 rounded-lg' : 'size-6 rounded-md')}><Icon className={big ? 'size-4' : 'size-3.5'} /></span>
}
const EventChip = ({ event }: { event: Event }) => <span className="flex items-center gap-2 text-sm"><EventIcon event={event} />{event.label}</span>

// 실행이 아니라 한 일을 적은 기록 (설정 변경, 승인·거절한 일 등). '실행 안 됨'으로 보이면 안 된다
const isNote = (l: AuditLog) => l.event_type !== 'tool_call' && !l.decision && !l.executed
// 결정 기록에 같이 남긴 요청한 사람
const requesterOf = (l: AuditLog) => (l.context?.requester as { name?: string } | undefined)?.name

// 결과 칩: 승인 대기 → 거부·거절 → 실행 결과 순서로 본다
type Tone = 'success' | 'warning' | 'danger' | 'muted'
const CHIP: Record<Tone, string> = { success: 'bg-success/10 text-success', warning: 'bg-warning/10 text-warning', danger: 'bg-destructive/10 text-destructive', muted: 'border bg-surface-2 text-muted-foreground' }
const DOT: Record<Tone, string> = { success: 'bg-success', warning: 'bg-warning', danger: 'bg-destructive', muted: 'bg-muted-foreground' }
function resultOf(l: AuditLog, t: T): { label: string; tone: Tone } {
  if (l.approval === 'pending') return { label: t('승인 대기'), tone: 'warning' }
  if (l.decision === 'deny') return { label: t('거부'), tone: 'danger' }
  if (l.approval && l.approval !== 'approved') return { label: APPROVAL_STATUS[l.approval] ? t(APPROVAL_STATUS[l.approval], undefined, '상태') : l.approval, tone: 'muted' }
  if (l.executed) return l.tool_ok === false ? { label: t('실패'), tone: 'danger' } : { label: t('성공'), tone: 'success' }
  if (isNote(l)) return l.approval === 'approved' ? { label: t(APPROVAL_STATUS.approved, undefined, '상태'), tone: 'success' } : { label: t('기록됨'), tone: 'muted' }
  return { label: t('실행 안 됨'), tone: 'muted' }
}
const Chip = ({ tone, children }: { tone: Tone; children: ReactNode }) => (
  <span className={cn('inline-flex h-6 items-center gap-1.5 rounded-full px-2.5 text-xs font-medium whitespace-nowrap', CHIP[tone])}>
    <i aria-hidden className="size-1.5 rounded-full bg-current" />{children}
  </span>
)
