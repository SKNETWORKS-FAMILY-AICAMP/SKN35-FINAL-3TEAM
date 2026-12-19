// 관리자: 대시보드 (관리자 콘솔 첫 화면). GET /api/admin/dashboard?days= 를 그대로 그린다.
// 배치는 피그마 A01. '확인이 필요한 일'의 전사 문서 줄은 관리자 문서 API(scope=company)를 같이 쓴다.
// 시안의 '부서별 사용' 표와 'MCP 서버 정상' 칸은 대시보드 API에 값이 없어 넣지 않았다.
import { useQuery } from '@tanstack/react-query'
import type { LucideIcon } from 'lucide-react'
import { ChevronRight, CircleCheck, Download, FileText, Play, Share2, Shield, TriangleAlert, Users } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import { documentsApi, type AdminDashboard } from '@/api/documents'
import { PageHeader, Panel, QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useT } from '@/lib/i18n'
import { cn, formatTime } from '@/lib/utils'

// 성공·실패 두 계열: 성공은 브랜드색, 실패는 상태색(빨강). 실패는 범례·툴팁·표에 글로도 나온다
const SERIES = 'bg-primary'
const SERIES_2 = 'bg-destructive'
const RANGES = [7, 14, 30]

export default function DashboardPage() {
  const t = useT()
  const [days, setDays] = useState(7)
  const q = useQuery({ queryKey: ['admin-dashboard', days], queryFn: () => documentsApi.dashboard(days) })
  const d = q.data

  return (
    <div>
      <PageHeader title={t('대시보드')} description={d ? t('전체 사용 현황 · {from} – {to} (최근 {days}일)', { from: d.from, to: d.to, days }) : t('전체 사용 현황')}>
        <Select value={String(days)} onValueChange={(v) => setDays(Number(v))}>
          <SelectTrigger className="w-28"><SelectValue /></SelectTrigger>
          <SelectContent>{RANGES.map((n) => <SelectItem key={n} value={String(n)}>{t('최근 {n}일', { n })}</SelectItem>)}</SelectContent>
        </Select>
        <Button variant="outline" asChild>
          <a href={documentsApi.dashboardCsvUrl(days)} download><Download />{t('CSV 내려받기')}</a>
        </Button>
      </PageHeader>
      <div className="grid gap-4 px-8 pb-8">
        <QueryStatus query={q} kind="cards" />
        {d && <Body d={d} />}
      </div>
    </div>
  )
}

function Body({ d }: { d: AdminDashboard }) {
  const t = useT()
  const total = d.executions.completed + d.executions.failed
  const change = d.executions.previous_total ? (total - d.executions.previous_total) / d.executions.previous_total : null
  const pending = d.pending_approvals.execution + d.pending_approvals.share
  const ask = d.policy_decisions.ask ?? 0
  const deny = d.policy_decisions.deny ?? 0
  const rate = d.executions.success_rate === null ? null : t('성공률 {rate}%', { rate: (d.executions.success_rate * 100).toFixed(1) })
  return (
    <>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Kpi icon={Users} tile="bg-tile-blue" label={t('활성 사용자')} value={t('{n}명', { n: d.enabled_users.toLocaleString() })} sub={t('이 기간에 로그인 {n}명', { n: d.users_signed_in_during_period.toLocaleString() })} />
        <Kpi icon={Play} tile="bg-tile-violet" label={t('에이전트·워크플로 실행')} value={t('{n}회', { n: total.toLocaleString() })}
          sub={[change === null ? t('지난 기간 기록 없음') : t('지난 기간보다 {pct}%', { pct: `${change >= 0 ? '+' : ''}${Math.round(change * 100)}` }), rate].filter(Boolean).join(' · ')} />
        <Kpi icon={CircleCheck} tile="bg-tile-yellow" label={t('승인 대기')} value={t('{n}건', { n: pending.toLocaleString() })}
          sub={d.pending_approvals.oldest_at ? t('가장 오래된 것 {time}', { time: formatTime(d.pending_approvals.oldest_at) }) : t('기다리는 요청 없음')} dot={pending ? 'bg-warning' : undefined} />
        <Kpi icon={Shield} tile="bg-tile-pink" label={t('정책 개입')} value={t('{n}건', { n: (ask + deny).toLocaleString() })} sub={t('막기 {deny} · 승인 요청 {ask}', { deny: deny.toLocaleString(), ask: ask.toLocaleString() })} />
      </div>
      <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1fr)_400px]">
        <RunsChart d={d} />
        <div className="grid content-start gap-4">
          <DecisionCard decisions={d.policy_decisions} />
          <TodoCard d={d} />
        </div>
      </div>
    </>
  )
}

function Kpi({ icon: Icon, tile, label, value, sub, dot }: { icon: LucideIcon; tile: string; label: string; value: string; sub: string; dot?: string }) {
  return (
    <Panel className="grid gap-2 p-4">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[13px] text-strong">{label}</span>
        <span aria-hidden className={cn('grid size-7 place-items-center rounded-lg text-white', tile)}><Icon className="size-4" /></span>
      </div>
      <div className="text-[28px] leading-none font-bold tracking-tight tabular-nums">{value}</div>
      <div className="flex items-center gap-1.5 text-xs text-muted-foreground">{dot && <i aria-hidden className={cn('size-1.5 rounded-full', dot)} />}{sub}</div>
    </Panel>
  )
}

// 일별 실행: 에이전트+워크플로를 합친 성공(아래)·실패(위) 쌓은 막대, 막대 위에 합계. 올리면 그날 에이전트·워크플로 나눠 보기. '표로 보기'로 같은 숫자를 표로.
function RunsChart({ d }: { d: AdminDashboard }) {
  const t = useT()
  const [hover, setHover] = useState<number | null>(null)
  const [asTable, setAsTable] = useState(false)
  const rows = d.daily_agent_runs.map((a, i) => {
    const w = d.daily_workflow_runs[i]?.by_status ?? {}
    return { date: a.date, agent: a.by_status.completed, agentFailed: a.by_status.failed, wf: w.completed ?? 0, wfFailed: w.failed ?? 0 }
  })
  const ok = (r: (typeof rows)[number]) => r.agent + r.wf
  const bad = (r: (typeof rows)[number]) => r.agentFailed + r.wfFailed
  const max = Math.max(1, ...rows.map((r) => ok(r) + bad(r)))
  const sum = rows.reduce((n, r) => n + ok(r) + bad(r), 0)
  const sumFailed = rows.reduce((n, r) => n + bad(r), 0)
  const top = 2 * Math.ceil(niceCeil(max) / 2) // 눈금 0·절반·맨 위가 모두 정수가 되게
  const label = (date: string) => { const [, m, dd] = date.split('-'); return `${Number(m)}/${Number(dd)}` }
  const every = rows.length > 14 ? Math.ceil(rows.length / 10) : 1

  return (
    <Panel>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <h2 className="text-base font-bold">{t('일별 실행')}</h2>
        <span className="text-xs text-muted-foreground">{label(d.from)} – {label(d.to)}</span>
        <div className="ml-auto flex items-center gap-3 text-xs text-strong">
          <span className="flex items-center gap-1.5"><i className={cn('size-2.5 rounded-sm', SERIES)} />{t('성공')}</span>
          <span className="flex items-center gap-1.5"><i className={cn('size-2.5 rounded-sm', SERIES_2)} />{t('실패')}</span>
        </div>
        <Button size="sm" variant="ghost" onClick={() => setAsTable((v) => !v)}>{asTable ? t('그래프로 보기') : t('표로 보기')}</Button>
      </div>
      {asTable ? (
        <div className="mt-3 max-h-[320px] overflow-auto rounded-lg border">
          <Table>
            <TableHeader><TableRow><TableHead>{t('날짜')}</TableHead><TableHead className="text-right">{t('에이전트 완료')}</TableHead><TableHead className="text-right">{t('에이전트 실패')}</TableHead>
              <TableHead className="text-right">{t('워크플로 완료')}</TableHead><TableHead className="text-right">{t('워크플로 실패')}</TableHead></TableRow></TableHeader>
            <TableBody>
              {rows.map((r) => (
                <TableRow key={r.date}><TableCell>{r.date}</TableCell><TableCell className="text-right tabular-nums">{r.agent}</TableCell>
                  <TableCell className="text-right tabular-nums">{r.agentFailed}</TableCell><TableCell className="text-right tabular-nums">{r.wf}</TableCell>
                  <TableCell className="text-right tabular-nums">{r.wfFailed}</TableCell></TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      ) : (
        <div className="mt-4 grid grid-cols-[auto_1fr] gap-x-2">
          <div className="relative mt-6 h-[220px] w-8 text-right text-[11px] text-muted-foreground tabular-nums">
            {[1, 0.5, 0].map((f) => <span key={f} className="absolute right-0 -translate-y-1/2" style={{ top: `${(1 - f) * 100}%` }}>{Math.round(top * f)}</span>)}
          </div>
          <div className="relative mt-6 h-[220px]">
            {[1, 0.5].map((f) => <div key={f} className="absolute inset-x-0 border-t border-dashed border-border" style={{ top: `${(1 - f) * 100}%` }} />)}
            <div className="absolute inset-x-0 bottom-0 border-t border-border" />
            <div className="absolute inset-0 flex items-end">
              {rows.map((r, i) => (
                <div key={r.date} className="relative flex h-full flex-1 cursor-default items-end justify-center"
                  onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
                  <div className={cn('relative flex w-[min(32px,60%)] flex-col justify-end gap-[2px]', hover !== null && hover !== i && 'opacity-50')}
                    style={{ height: `${((ok(r) + bad(r)) / top) * 100}%` }}>
                    {ok(r) + bad(r) > 0 && <span className="absolute -top-5 left-1/2 -translate-x-1/2 text-[11px] whitespace-nowrap text-strong tabular-nums">{ok(r) + bad(r)}</span>}
                    {bad(r) > 0 && <div className={cn('min-h-[3px] rounded-t-[4px]', SERIES_2)} style={{ flexGrow: bad(r) }} />}
                    {ok(r) > 0 && <div className={cn(SERIES, bad(r) === 0 && 'rounded-t-[4px]')} style={{ flexGrow: ok(r) }} />}
                  </div>
                  {hover === i && (
                    <div className={cn('pointer-events-none absolute bottom-full z-10 mb-1 w-40 rounded-lg border bg-popover p-2.5 text-xs shadow-md',
                      i > rows.length / 2 ? 'right-1/2' : 'left-1/2')}>
                      <div className="mb-1 font-semibold">{r.date}</div>
                      <Tip name={t('에이전트', undefined, '하나')} value={r.agent} failed={r.agentFailed} />
                      <Tip name={t('워크플로', undefined, '하나')} value={r.wf} failed={r.wfFailed} />
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>
          <div />
          <div className="mt-1.5 flex text-[11px] text-muted-foreground">
            {rows.map((r, i) => <span key={r.date} className="flex-1 text-center">{i % every === 0 ? label(r.date) : ''}</span>)}
          </div>
        </div>
      )}
      <p className="mt-3 text-xs text-muted-foreground">{t('합계 {sum}회 · 실패 {failed}회', { sum: sum.toLocaleString(), failed: sumFailed.toLocaleString() })}</p>
    </Panel>
  )
}

const Tip = ({ name, value, failed }: { name: string; value: number; failed: number }) => {
  const t = useT()
  return (
  <div className="flex items-center gap-1.5 py-0.5">
    <span className="flex-1">{name}</span>
    <span className="font-semibold tabular-nums">{value}</span>{failed > 0 && <span className="text-destructive">{t('실패 {n}', { n: failed })}</span>}
  </div>
  )
}

function niceCeil(n: number) {
  const step = 10 ** Math.floor(Math.log10(n))
  return Math.ceil(n / step) * step
}

// 정책 판정: 판정마다 줄 하나 (이름표 · 건수 · 막대). 키 이름은 서버가 준 그대로 세고, 아는 것만 우리말 이름을 붙인다
const DECISION_LABEL: Record<string, [string, string]> = { allow: ['허용', 'bg-success'], ask: ['승인 필요', 'bg-warning'], deny: ['막기', 'bg-destructive'] }

function DecisionCard({ decisions }: { decisions: Record<string, number> }) {
  const t = useT()
  const entries = Object.entries(decisions).sort((a, b) => b[1] - a[1])
  const total = entries.reduce((n, [, v]) => n + v, 0)
  const max = Math.max(1, ...entries.map(([, v]) => v))
  return (
    <Panel className="grid gap-3 p-5">
      <div className="flex items-baseline gap-2">
        <h2 className="text-base font-bold">{t('정책 판정')}</h2>
        <span className="text-xs text-muted-foreground">{t('도구 호출 {n}건', { n: total.toLocaleString() })}</span>
        <Link to="/admin/audit" className="ml-auto text-xs text-accent-foreground hover:underline">{t('감사 로그')}</Link>
      </div>
      {!entries.length && <p className="text-[13px] text-muted-foreground">{t('이 기간에 정책 판정 기록이 없어요.')}</p>}
      {entries.map(([k, v]) => {
        const [name, dot] = DECISION_LABEL[k] ?? [k, 'bg-muted-foreground']
        return (
          <div key={k} className="grid gap-1.5">
            <div className="flex items-center justify-between text-[13px]">
              <span className="inline-flex items-center gap-1.5 rounded-full bg-surface-2 px-2.5 py-0.5 text-xs font-medium"><i aria-hidden className={cn('size-1.5 rounded-full', dot)} />{DECISION_LABEL[k] ? t(name) : name}</span>
              <span className="tabular-nums">{t('{n}건', { n: v.toLocaleString() })}</span>
            </div>
            <div className="h-2 overflow-hidden rounded-full bg-surface-2"><div className="h-full rounded-full bg-primary" style={{ width: `${(v / max) * 100}%` }} /></div>
          </div>
        )
      })}
    </Panel>
  )
}

// 확인이 필요한 일: 숫자가 있는 것만 줄로 (공유 요청 · 실행 승인 · 실패한 실행 · 전사 문서 처리 문제)
function TodoCard({ d }: { d: AdminDashboard }) {
  const t = useT()
  const docs = useQuery({ queryKey: ['company-docs', 'summary'], queryFn: () => documentsApi.companyDocs.list({ limit: 100 }) })
  const items = docs.data?.items ?? []
  const docTrouble = items.filter((x) => x.status === 'failed' || x.status === 'partial').length
  const docBusy = items.filter((x) => x.status === 'processing').length
  const rows = [
    { icon: Share2, tile: 'text-tile-blue', n: d.pending_approvals.share, title: t('공유 요청 {n}건', { n: d.pending_approvals.share }), sub: t('부서·전사 공개를 결정해요'), to: '/admin/shares', link: t('공유 요청 승인') },
    { icon: CircleCheck, tile: 'text-tile-yellow', n: d.pending_approvals.execution, title: t('실행 승인 대기 {n}건', { n: d.pending_approvals.execution }),
      sub: d.pending_approvals.oldest_at ? t('가장 오래된 것 {time}', { time: formatTime(d.pending_approvals.oldest_at) }) : t('도구 실행 전 승인을 기다려요'), to: null, link: '' },
    { icon: TriangleAlert, tile: 'text-destructive', n: d.executions.failed, title: t('실패한 실행 {n}건', { n: d.executions.failed }), sub: t('이 기간 에이전트·워크플로 실행'), to: '/admin/audit', link: t('감사 로그') },
    { icon: FileText, tile: 'text-tile-orange', n: docTrouble, title: t('전사 문서 확인 필요 {n}건', { n: docTrouble }), sub: t('처리 실패·일부만 읽힌 문서'), to: '/admin/documents', link: t('전사 문서') },
    { icon: FileText, tile: 'text-tile-cyan', n: docBusy, title: t('전사 문서 처리 중 {n}건', { n: docBusy }), sub: t('검색에 반영되기 전이에요'), to: '/admin/documents', link: t('전사 문서') },
  ].filter((r) => r.n > 0)
  return (
    <Panel className="grid gap-1 p-5">
      <div className="mb-1 flex items-center gap-2">
        <h2 className="text-base font-bold">{t('확인이 필요한 일')}</h2>
        {rows.length > 0 && <span className="ml-auto inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs"><i aria-hidden className="size-1.5 rounded-full bg-warning" />{t('{n}가지', { n: rows.length })}</span>}
      </div>
      {!rows.length && <p className="text-[13px] text-muted-foreground">{t('지금 확인할 일이 없어요.')}</p>}
      {rows.map(({ icon: Icon, tile, title, sub, to, link }) => {
        const inner = (
          <>
            <span aria-hidden className={cn('grid size-8 shrink-0 place-items-center rounded-lg bg-surface-2', tile)}><Icon className="size-4" /></span>
            <span className="min-w-0 flex-1"><span className="block truncate text-sm font-medium">{title}</span><span className="block truncate text-xs text-muted-foreground">{sub}</span></span>
            {to && <span className="inline-flex shrink-0 items-center gap-0.5 text-xs text-accent-foreground">{link}<ChevronRight className="size-3.5" /></span>}
          </>
        )
        return to
          ? <Link key={title} to={to} className="flex items-center gap-3 rounded-lg px-1 py-2 hover:bg-surface-2/60">{inner}</Link>
          : <div key={title} className="flex items-center gap-3 px-1 py-2">{inner}</div>
      })}
    </Panel>
  )
}
