// 관리자: 대시보드 (관리자 콘솔 첫 화면). GET /api/admin/dashboard?days= 를 그대로 그린다.
// 질문: "우리 회사가 AI를 잘 쓰고 있나?" (도입·활용). 넓은 화면(lg)에서는 창 높이에 꼭 맞춰 페이지를 내리지 않아도 다 보이고,
// 넘치는 목록은 카드 안에서만 내린다. 좁은 화면에서는 위에서 아래로 쌓는다.
// 2×2 네 칸:
//   실행 횟수 및 사용자 — 날마다 사용자 수/실행 횟수 꺾은선(+추세선), 아래 줄에 합계·실패·성공률·지난 기간 대비
//   부서별 사용 현황 — 실행 수 비중 도넛 + 범례(몇 명 중 몇 명이 썼는지·실행 수·비율), 안 쓴 부서는 한 줄로
//   서브에이전트 활용 — 맡긴 실행·쓰는 에이전트 수 + 서브에이전트별 가로 막대 [맡긴 횟수 | 넣은 에이전트]
//   확인이 필요한 일 — 공유 요청·실패한 실행·MCP 연결 문제 3가지 (0건이면 '없음')
// '확인이 필요한 일'의 MCP 줄은 MCP 서버 목록 API를 같이 쓴다.
import { useQuery } from '@tanstack/react-query'
import type { LucideIcon } from 'lucide-react'
import { ChevronRight, CircleAlert, CircleCheck, Download, Plug, Share2, TriangleAlert } from 'lucide-react'
import { Fragment, useEffect, useRef, useState, type ReactNode } from 'react'
import { Link } from 'react-router'
import { api } from '@/api/client'
import { canOpenConsole, useMe } from '@/api/hooks'
import { documentsApi, type AdminDashboard } from '@/api/documents'
import { PageHeader, Panel, QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useT } from '@/lib/i18n'
import { cn, formatTime } from '@/lib/utils'

const RANGES = [7, 14, 30]

export default function DashboardPage() {
  const t = useT()
  const [days, setDays] = useState(7)
  const q = useQuery({ queryKey: ['admin-dashboard', days], queryFn: () => documentsApi.dashboard(days) })
  const d = q.data

  return (
    <div className="flex flex-col lg:h-full lg:min-h-[620px]">
      <PageHeader
        title={t('대시보드')}
        description={d ? t('전체 사용 현황 · {from} – {to} (최근 {days}일)', { from: d.from, to: d.to, days }) : t('전체 사용 현황')}>
        <Select value={String(days)} onValueChange={(v) => setDays(Number(v))}>
          <SelectTrigger className="w-28"><SelectValue /></SelectTrigger>
          <SelectContent>{RANGES.map((n) => <SelectItem key={n} value={String(n)}>{t('최근 {n}일', { n })}</SelectItem>)}</SelectContent>
        </Select>
        <Button variant="outline" asChild>
          <a href={documentsApi.dashboardCsvUrl(days)} download><Download />{t('CSV 내려받기')}</a>
        </Button>
      </PageHeader>
      <div className="grid gap-3 px-8 pb-6 lg:min-h-0 lg:flex-1 lg:grid-rows-[auto_minmax(0,1fr)_auto_minmax(0,1fr)]">
        {!d && <QueryStatus query={q} kind="cards" />}
        {d && <Body d={d} />}
      </div>
    </div>
  )
}

function Body({ d }: { d: AdminDashboard }) {
  const t = useT()
  const sections: [string, ReactNode][] = [
    [t('실행 횟수 및 사용자'), <Panel key="daily" className="h-full p-4"><DailyLine d={d} /></Panel>],
    [t('부서별 사용 현황'), <DeptAdoption key="dept" d={d} />],
    [t('서브에이전트 활용'), <SubagentUsage key="subagents" d={d} />],
    [t('확인이 필요한 일'), <Attention key="attention" d={d} />],
  ]
  // 두 칸씩 한 줄: 넓은 화면에서는 제목 띠 줄 + 카드 줄, 좁은 화면에서는 칸마다 제목 띠를 카드 위에 붙인다
  return [sections.slice(0, 2), sections.slice(2)].map((pair) => (
    <Fragment key={pair[0][0]}>
      <div className={cn(SPLIT, 'max-lg:hidden')}>
        {pair.map(([title]) => <SectionBar key={title}>{title}</SectionBar>)}
      </div>
      <div className={cn(ROW, SPLIT)}>
        {pair.map(([title, card]) => (
          <div key={title} className="grid gap-3 lg:min-h-0 lg:grid-rows-1">
            <div className="lg:hidden"><SectionBar>{title}</SectionBar></div>
            {card}
          </div>
        ))}
      </div>
    </Fragment>
  ))
}

// 줄: 넓은 화면에서는 칸 높이를 줄 높이에 맞춘다 (카드는 h-full)
const ROW = 'grid gap-3 lg:min-h-0 [&>*]:min-h-[240px] lg:[&>*]:min-h-0'
const SPLIT = 'grid gap-3 lg:grid-cols-2'

// 묶음 제목 띠: 카드와 같은 바탕에 제목만 가운데
const SectionBar = ({ children, note }: { children: ReactNode; note?: string }) => (
  <Panel className="px-5 py-2 text-center">
    <h2 className="text-[15px] font-bold">{children}{note && <span className="ml-2 text-xs font-normal text-muted-foreground">{note}</span>}</h2>
  </Panel>
)

// 그래프를 실제 화면 크기로 그린다 (글씨·점이 늘어나지 않게). 그래프는 칸 안에 띄워 두어 칸 크기를 바꾸지 않는다
function useSize<T extends HTMLElement>() {
  const ref = useRef<T>(null)
  const [size, setSize] = useState({ width: 0, height: 0 })
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const ro = new ResizeObserver(([entry]) => setSize({ width: entry.contentRect.width, height: entry.contentRect.height }))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  return [ref, size] as const
}

// ── 일별 사용: 꺾은선 + 점선 추세선. '사용자 수 / 실행 횟수'를 바꿔 본다 (한 축에 한 가지만). 올리면 그날 나눠 보기, '표로 보기'로 같은 숫자를 표로 ──
function DailyLine({ d }: { d: AdminDashboard }) {
  const t = useT()
  const [box, { width, height }] = useSize<HTMLDivElement>()
  const [hover, setHover] = useState<number | null>(null)
  const [asTable, setAsTable] = useState(false)
  const [mode, setMode] = useState<'users' | 'runs'>('users')
  const rows = d.daily_agent_runs.map((a, i) => {
    const w = d.daily_workflow_runs[i]?.by_status ?? {}
    const r = { date: a.date, agent: a.by_status.completed, agentFailed: a.by_status.failed, wf: w.completed ?? 0, wfFailed: w.failed ?? 0, users: d.daily_users[i]?.users ?? 0 }
    return { ...r, total: r.agent + r.agentFailed + r.wf + r.wfFailed }
  })
  const vals = rows.map((r) => (mode === 'users' ? r.users : r.total))
  const series = mode === 'users' ? t('사용자 수') : t('실행 횟수')
  const sum = rows.reduce((n, r) => n + r.total, 0)
  const sumFailed = rows.reduce((n, r) => n + r.agentFailed + r.wfFailed, 0)
  const { success_rate: rate, previous_total } = d.executions
  const currentTotal = rows.reduce((n, r) => n + r.total, 0)
  const previousDifference = previous_total == null ? null : currentTotal - previous_total
  const label = (date: string) => { const [, m, dd] = date.split('-'); return `${Number(m)}/${Number(dd)}` }

  // 축: 0부터, 눈금 4칸이 모두 정수가 되게
  const H = Math.max(140, height), top = 24, bottom = 26, left = 40, right = 28
  const max = Math.max(1, ...vals)
  const step = niceStep(max / 4)
  const yMax = step * Math.ceil(max / step)
  const ticks = Array.from({ length: Math.round(yMax / step) + 1 }, (_, i) => i * step)
  const plotW = Math.max(0, width - left - right)
  const x = (i: number) => left + (rows.length > 1 ? (i / (rows.length - 1)) * plotW : plotW / 2)
  const y = (v: number) => top + (1 - v / yMax) * (H - top - bottom)
  const points = vals.map((v, i) => [x(i), y(v)] as const)

  // 추세선: 날짜 순서에 대한 최소제곱 직선
  const n = rows.length
  const meanX = (n - 1) / 2
  const meanY = vals.reduce((a, v) => a + v, 0) / Math.max(1, n)
  const slope = n > 1 ? vals.reduce((acc, v, i) => acc + (i - meanX) * (v - meanY), 0) / vals.reduce((acc, _, i) => acc + (i - meanX) ** 2, 0) : 0
  const trend = (i: number) => Math.max(0, meanY + slope * (i - meanX))

  // 점마다 숫자는 10일 이하일 때만, 그보다 길면 가장 큰 날과 마지막 날만
  const peak = vals.reduce((best, v, i) => (v > vals[best] ? i : best), 0)
  const showValue = (i: number) => n <= 10 || i === peak || i === n - 1
  const every = n > 14 ? Math.ceil(n / 10) : 1
  const hovered = hover === null ? null : rows[hover]

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <div role="group" aria-label={t('일별 사용')} className="inline-flex rounded-lg bg-surface-2 p-0.5 text-xs">
          {(['users', 'runs'] as const).map((m) => (
            <button key={m} type="button" aria-pressed={mode === m} onClick={() => setMode(m)}
              className={cn('rounded-md px-2.5 py-1 font-medium transition-colors', mode === m ? 'bg-card text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground')}>
              {m === 'users' ? t('사용자 수') : t('실행 횟수')}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-3 text-xs text-strong">
          <span className="flex items-center gap-1.5">
            <svg width="22" height="10" aria-hidden><line x1="1" y1="5" x2="21" y2="5" className="stroke-primary" strokeWidth={2} /><circle cx="11" cy="5" r="3.5" className="fill-card stroke-primary" strokeWidth={2} /></svg>
            {series}
          </span>
          {n > 1 && (
            <span className="flex items-center gap-1.5">
              <svg width="22" height="10" aria-hidden><line x1="1" y1="5" x2="21" y2="5" className="stroke-primary/60" strokeWidth={2} strokeDasharray="2 3" /></svg>
              {t('추세')}
            </span>
          )}
        </div>
        <Button size="sm" variant="ghost" className="ml-auto" onClick={() => setAsTable((v) => !v)}>{asTable ? t('그래프로 보기') : t('표로 보기')}</Button>
      </div>
      {asTable ? (
        <div className="mt-3 min-h-0 flex-1 overflow-auto rounded-lg border">
          <Table>
            <TableHeader><TableRow><TableHead>{t('날짜')}</TableHead><TableHead className="text-right">{t('사용자 수')}</TableHead><TableHead className="text-right">{t('에이전트 완료')}</TableHead><TableHead className="text-right">{t('에이전트 실패')}</TableHead>
              <TableHead className="text-right">{t('워크플로 완료')}</TableHead><TableHead className="text-right">{t('워크플로 실패')}</TableHead></TableRow></TableHeader>
            <TableBody>
              {rows.map((r) => (
                <TableRow key={r.date}><TableCell>{r.date}</TableCell><TableCell className="text-right tabular-nums">{r.users}</TableCell><TableCell className="text-right tabular-nums">{r.agent}</TableCell>
                  <TableCell className="text-right tabular-nums">{r.agentFailed}</TableCell><TableCell className="text-right tabular-nums">{r.wf}</TableCell>
                  <TableCell className="text-right tabular-nums">{r.wfFailed}</TableCell></TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      ) : (
        <div ref={box} className="relative mt-1 min-h-[200px] flex-1 lg:min-h-0" onMouseLeave={() => setHover(null)}>
          {width > 0 && (
            <svg width={width} height={H} className="absolute inset-0 block" role="img" aria-label={`${t('일별 사용')} · ${series}`}>
              {ticks.map((v) => (
                <g key={v}>
                  <line x1={left} x2={left + plotW} y1={y(v)} y2={y(v)} className="stroke-border" strokeDasharray={v === 0 ? undefined : '2 4'} />
                  <text x={left - 8} y={y(v) + 4} textAnchor="end" className="fill-muted-foreground text-[11px] tabular-nums">{v}</text>
                </g>
              ))}
              {rows.map((r, i) => i % every === 0 && (
                <text key={r.date} x={x(i)} y={H - 8} textAnchor="middle" className="fill-muted-foreground text-[11px] tabular-nums">{label(r.date)}</text>
              ))}
              {hover !== null && <line x1={x(hover)} x2={x(hover)} y1={top} y2={H - bottom} className="stroke-muted-foreground/50" />}
              {n > 1 && <line x1={x(0)} y1={y(trend(0))} x2={x(n - 1)} y2={y(trend(n - 1))} className="stroke-primary/60" strokeWidth={2} strokeDasharray="2 4" />}
              <polyline points={points.map((p) => p.join(',')).join(' ')} fill="none" className="stroke-primary" strokeWidth={2} strokeLinejoin="round" />
              {points.map(([px, py], i) => (
                <g key={rows[i].date}>
                  <circle cx={px} cy={py} r={hover === i ? 5 : 4} className="fill-card stroke-primary" strokeWidth={2} />
                  {showValue(i) && <text x={px} y={py - 10} textAnchor="middle" className="fill-foreground text-[11px] font-medium tabular-nums">{vals[i]}</text>}
                </g>
              ))}
              {/* 올리기 영역: 날짜마다 세로 띠 전체 */}
              {rows.map((r, i) => {
                const half = n > 1 ? plotW / (n - 1) / 2 : plotW / 2
                return <rect key={r.date} x={x(i) - half} y={top} width={half * 2} height={H - top - bottom} fill="transparent" onMouseEnter={() => setHover(i)} />
              })}
            </svg>
          )}
          {hovered && hover !== null && (
            <div className="pointer-events-none absolute z-10 w-44 rounded-lg border bg-popover p-2.5 text-xs shadow-md"
              style={{ top: 8, ...(x(hover) > width / 2 ? { right: width - x(hover) + 10 } : { left: x(hover) + 10 }) }}>
              <div className="mb-1 font-semibold">{hovered.date}</div>
              <TipRow name={t('사용자 수')} value={hovered.users} strong={mode === 'users'} />
              <TipRow name={t('실행 횟수')} value={hovered.total} strong={mode === 'runs'} />
              <TipRow name={t('에이전트', undefined, '하나')} value={hovered.agent + hovered.agentFailed} failed={hovered.agentFailed} />
              <TipRow name={t('워크플로', undefined, '하나')} value={hovered.wf + hovered.wfFailed} failed={hovered.wfFailed} />
            </div>
          )}
        </div>
      )}
      <p className="mt-1 text-xs text-muted-foreground">
        {[
          t('합계 {sum}회 · 실패 {failed}회', { sum: sum.toLocaleString(), failed: sumFailed.toLocaleString() }),
          rate !== null && `${t('실행 성공률')} ${(rate * 100).toFixed(1)}%`,
          previousDifference === null ? t('지난 기간 기록 없음') : t('지난 기간 대비 실행 수 {diff}회', { diff: `${previousDifference >= 0 ? '+' : ''}${previousDifference.toLocaleString()}` }),
        ].filter(Boolean).join(' · ')}
      </p>
    </div>
  )
}

function TipRow({ name, value, failed, strong }: { name: string; value: number; failed?: number; strong?: boolean }) {
  const t = useT()
  return (
    <div className="flex items-center gap-1.5 py-0.5">
      <span className={cn('flex-1', strong && 'font-semibold')}>{name}</span>
      <span className="font-semibold tabular-nums">{value}</span>
      {!!failed && <span className="text-destructive">{t('실패 {n}', { n: failed })}</span>}
    </div>
  )
}

// 1·2·5 단위로 올림한 눈금 간격 (최소 1)
function niceStep(raw: number) {
  if (raw <= 1) return 1
  const mag = 10 ** Math.floor(Math.log10(raw))
  const f = raw / mag
  return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * mag
}

// ── 확인이 필요한 일: 관리자가 바로 처리할 수 있는 3가지만, 카드 높이에 나눠 크게 ──
// 공유 요청(승인 화면) · 실패한 에이전트 실행(감사 로그) · MCP 서버 연결 문제(MCP 서버 화면). 0건이면 흐리게 '없음'.
function Attention({ d }: { d: AdminDashboard }) {
  const t = useT()
  const me = useMe().data // 보기 권한만 받은 사람에게는 열 수 있는 화면의 일만 보인다
  const servers = useQuery({ queryKey: ['admin-mcp-servers'], queryFn: api.admin.mcpServers, enabled: !!me?.is_admin })
  const mcpDown = servers.data?.filter((s) => s.enabled && s.status !== 'connected') // MCP 서버 화면과 같은 기준
  const { share, share_oldest_at } = d.pending_approvals
  // 누르면 감사 로그가 같은 조건으로 열린다. 감사 로그에는 에이전트 실행만 남으므로 워크플로 실패는 따로 적는다
  const failed = (days: { by_status: Record<string, number> }[]) => days.reduce((sum, day) => sum + (day.by_status.failed ?? 0), 0)
  const workflowFailed = failed(d.daily_workflow_runs)
  const todos = ([
    { icon: Share2, tone: 'text-tile-blue', n: share, title: t('공유 요청'),
      sub: share && share_oldest_at ? t('가장 오래된 것 {time}', { time: formatTime(share_oldest_at) }) : t('부서·전사 공개를 결정해요'), to: '/admin/shares' },
    { icon: TriangleAlert, tone: 'text-destructive', n: failed(d.daily_agent_runs), title: t('실패한 에이전트 실행'),
      sub: workflowFailed ? t('워크플로 실패 {n}건은 빼고 셌어요', { n: workflowFailed }) : t('이 기간에 답을 끝내지 못한 실행'),
      to: `/admin/audit?event_type=agent_run_finished&tool_ok=false&from=${d.from}&to=${d.to}`, view: 'audit' },
    { icon: Plug, tone: 'text-tile-orange', n: mcpDown ? mcpDown.length : null, title: t('MCP 서버 연결 문제'),
      sub: mcpDown?.length ? mcpDown.map((s) => s.label).join(', ') : t('켜 두었지만 연결이 안 되는 서버'), to: '/admin/mcp' },
  ] as { icon: LucideIcon; tone: string; n: number | null; title: string; sub: string; to: string; view?: 'audit' }[]).filter((x) => canOpenConsole(me, x.view))

  if (!todos.length) return <Panel className="grid h-full place-items-center p-3 text-sm text-muted-foreground">{t('이 칸은 관리자에게만 보여요.')}</Panel>
  return (
    <Panel className="grid h-full grid-cols-[minmax(0,1fr)] auto-rows-[minmax(56px,1fr)] gap-2.5 overflow-y-auto p-3">
      {todos.map(({ icon: Icon, tone, n, title, sub, to }) => {
        const on = !!n
        return (
          <Link key={title} to={to} className={cn('group flex min-w-0 items-center gap-3 rounded-xl border px-3.5 transition-colors hover:bg-surface-2/60', !on && 'bg-surface-2/30')}>
            <span aria-hidden className={cn('grid size-10 shrink-0 place-items-center rounded-xl', on ? cn(tone, 'bg-current/10') : 'bg-surface-2 text-muted-foreground')}>
              <Icon className="size-5" />
            </span>
            <span className="min-w-0 flex-1">
              <span className={cn('block truncate text-sm font-semibold', !on && 'text-muted-foreground')}>{title}</span>
              <span className="block truncate text-xs text-muted-foreground" title={sub}>{sub}</span>
            </span>
            {n === null ? <span className="text-sm text-muted-foreground">—</span>
              : on ? <span className="shrink-0 text-2xl font-bold tracking-tight tabular-nums">{t('{n}건', { n: n.toLocaleString() })}</span>
                : <span className="inline-flex shrink-0 items-center gap-1 text-xs text-muted-foreground"><CircleCheck className="size-3.5 text-success" aria-hidden />{t('없음')}</span>}
            <ChevronRight className="size-4 shrink-0 text-muted-foreground transition-transform group-hover:translate-x-0.5" aria-hidden />
          </Link>
        )
      })}
    </Panel>
  )
}

// ── 서브에이전트 활용: 맡긴 실행·쓰는 에이전트 수 + 서브에이전트별 가로 막대 ──
// 막대는 [맡긴 횟수 | 넣은 에이전트] 중 하나만 (단위가 달라 한 축에 섞지 않는다). 맡긴 기록이 없으면 넣은 에이전트부터 보인다.
function SubagentUsage({ d }: { d: AdminDashboard }) {
  const t = useT()
  const s = d.subagent_usage
  const [picked, setPicked] = useState<'uses' | 'agents' | null>(null)
  const metric = picked ?? (s.items.some((r) => r.uses > 0) ? 'uses' : 'agents')
  const rows = [...s.items].sort((a, b) => b[metric] - a[metric] || a.label.localeCompare(b.label))
  const max = Math.max(1, ...rows.map((r) => r[metric]))
  const unit = (r: AdminDashboard['subagent_usage']['items'][number]) =>
    metric === 'uses' ? t('{n}회', { n: r.uses.toLocaleString() }) : t('{n}개', { n: r.agents.toLocaleString() })
  const stats = [
    { label: t('맡긴 실행'), value: `${s.runs_with_subagents.toLocaleString()} / ${s.agent_runs.toLocaleString()}` },
    { label: t('쓰는 에이전트'), value: `${s.agents_with_subagents.toLocaleString()} / ${s.published_agents.toLocaleString()}` },
  ]
  return (
    <Panel className="flex h-full flex-col gap-3 p-4">
      <div className="grid grid-cols-2 gap-2">
        {stats.map(({ label, value }) => (
          <div key={label} className="min-w-0 rounded-lg bg-surface-2 px-3 py-2">
            <div className="truncate text-xs text-muted-foreground" title={label}>{label}</div>
            <div className="truncate text-lg font-bold tabular-nums">{value}</div>
          </div>
        ))}
      </div>
      {!rows.length
        ? <p className="py-6 text-center text-[13px] text-muted-foreground">{t('아직 서브에이전트를 넣은 에이전트가 없어요.')}</p>
        : (
          <>
            <div role="group" aria-label={t('서브에이전트 활용')} className="inline-flex self-start rounded-lg bg-surface-2 p-0.5 text-xs">
              {(['uses', 'agents'] as const).map((m) => (
                <button key={m} type="button" aria-pressed={metric === m} onClick={() => setPicked(m)}
                  className={cn('rounded-md px-2.5 py-1 font-medium transition-colors', metric === m ? 'bg-card text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground')}>
                  {m === 'uses' ? t('맡긴 횟수') : t('넣은 에이전트')}
                </button>
              ))}
            </div>
            <div className="grid min-h-0 flex-1 gap-y-0.5 overflow-y-auto" style={{ gridTemplateRows: `repeat(${rows.length}, minmax(20px, 1fr))` }}>
              {rows.map((r) => (
                <div key={r.name} className="grid grid-cols-[minmax(0,32%)_minmax(0,1fr)] items-center gap-3"
                  title={`${r.label} · ${t('맡긴 횟수')} ${t('{n}회', { n: r.uses })} · ${t('넣은 에이전트')} ${t('{n}개', { n: r.agents })}`}>
                  <span className="truncate text-right text-xs text-strong">{r.label}</span>
                  <span className="flex min-w-0 items-center gap-2">
                    {r[metric] > 0 && <span className="h-3.5 rounded-r-[4px] bg-primary" style={{ width: `${(r[metric] / max) * 70}%`, minWidth: 2 }} />}
                    <span className={cn('shrink-0 text-xs tabular-nums', r[metric] ? 'text-strong' : 'text-muted-foreground')}>{unit(r)}</span>
                  </span>
                </div>
              ))}
            </div>
          </>
        )}
    </Panel>
  )
}

// 원 그래프 색: 정해진 순서로 (부서 수가 달라도 같은 순서). 색약 구분·밝기를 검사한 조합, 어두운 화면은 따로 고른 색
const SLICE = [
  'text-[#4f46e5] dark:text-[#6366f1]', 'text-[#f97316] dark:text-[#ea580c]', 'text-[#0d9488] dark:text-[#0d9488]',
  'text-[#8b5cf6] dark:text-[#8b5cf6]', 'text-[#06b6d4] dark:text-[#0891b2]', 'text-[#ec4899] dark:text-[#ec4899]',
]

// ── 부서별 사용 현황: 실행 수 비중 도넛 + 옆 범례(사용자/구성원 · 실행 · 비율). 많아야 6조각 (넘치면 '그 외'), 안 쓴 부서는 한 줄로 ──
function DeptAdoption({ d }: { d: AdminDashboard }) {
  const t = useT()
  const [hover, setHover] = useState<number | null>(null)
  const name = (r: AdminDashboard['dept_usage'][number]) => r.dept_name ?? t('부서 없음')
  const using = d.dept_usage.filter((r) => r.runs > 0)
  const idle = d.dept_usage.filter((r) => r.runs === 0)
  const idleMembers = idle.reduce((n, r) => n + r.members, 0)
  const head = using.length > SLICE.length ? using.slice(0, SLICE.length - 1) : using
  const rest = using.slice(head.length)
  const slices = [
    ...head.map((r) => ({ key: name(r), label: name(r), users: r.users, members: r.members, runs: r.runs })),
    ...(rest.length ? [{ key: '__rest', label: t('그 외 {n}곳', { n: rest.length }),
      users: rest.reduce((n, r) => n + r.users, 0), members: rest.reduce((n, r) => n + r.members, 0), runs: rest.reduce((n, r) => n + r.runs, 0) }] : []),
  ]
  const total = slices.reduce((n, r) => n + r.runs, 0)
  const R = 46, C = 2 * Math.PI * R, GAP = slices.length > 1 ? 1.5 : 0
  let offset = 0
  const arcs = slices.map((r) => {
    const len = (r.runs / Math.max(1, total)) * C
    const arc = { dash: Math.max(0.5, len - GAP), offset }
    offset += len
    return arc
  })
  const pct = (n: number) => `${total ? Math.round((n / total) * 100) : 0}%`
  return (
    <Panel className="flex h-full flex-col p-4">
      {!total
        ? <p className="py-8 text-center text-[13px] text-muted-foreground">{t('이 기간에 실행 기록이 없어요.')}</p>
        : (
          <div className="flex min-h-0 flex-1 items-center gap-5">
            <svg viewBox="0 0 120 120" className="block h-full max-h-[200px] min-h-[120px] w-auto shrink-0" role="img"
              aria-label={`${t('부서별 사용 현황')} · ${slices.map((r) => `${r.label} ${pct(r.runs)}`).join(', ')}`}
              onMouseLeave={() => setHover(null)}>
              <g transform="rotate(-90 60 60)">
                {slices.map((r, i) => (
                  <circle key={r.key} cx={60} cy={60} r={R} fill="none" stroke="currentColor" className={cn(SLICE[i], 'transition-[stroke-width]')}
                    strokeWidth={hover === i ? 19 : 15} strokeDasharray={`${arcs[i].dash} ${C}`} strokeDashoffset={-arcs[i].offset}
                    opacity={hover === null || hover === i ? 1 : 0.35} onMouseEnter={() => setHover(i)}>
                    <title>{`${r.label} · ${t('{n}회', { n: r.runs.toLocaleString() })} (${pct(r.runs)})`}</title>
                  </circle>
                ))}
              </g>
              <text x={60} y={60} textAnchor="middle" className="fill-foreground text-[17px] font-bold tabular-nums">
                {hover === null ? total.toLocaleString() : pct(slices[hover].runs)}
              </text>
              <text x={60} y={74} textAnchor="middle" className="fill-muted-foreground text-[9px]">
                {hover === null ? t('전체 실행') : t('{n}회', { n: slices[hover].runs.toLocaleString() })}
              </text>
            </svg>
            <div className="grid min-h-0 min-w-0 flex-1 content-center gap-1 overflow-y-auto">
              {slices.map((r, i) => (
                <div key={r.key} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}
                  className={cn('grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-2 rounded-md px-1.5 py-0.5 text-xs', hover === i && 'bg-surface-2')}
                  title={rest.length && r.key === '__rest' ? rest.map(name).join(', ') : r.label}>
                  <span aria-hidden className={cn('size-2.5 rounded-[3px] bg-current', SLICE[i])} />
                  <span className="truncate text-strong">{r.label}</span>
                  <span className="tabular-nums text-strong">
                    {t('{used}/{members}명', { used: r.users, members: r.members })}
                    <span className="text-muted-foreground"> · {t('{n}회', { n: r.runs.toLocaleString() })} · {pct(r.runs)}</span>
                  </span>
                </div>
              ))}
              {idle.length > 0 && (
                <div className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-2 px-1.5 py-0.5 text-xs" title={idle.map(name).join(', ')}>
                  <CircleAlert className="size-3 text-warning" aria-hidden />
                  <span className="truncate text-muted-foreground">
                    {idle.length === 1 ? name(idle[0]) : t('{name} 외 {n}곳', { name: name(idle[0]), n: idle.length - 1 })}
                  </span>
                  <span className="tabular-nums text-warning">{t('아직 안 씀')} <span className="text-muted-foreground">· {t('{used}/{members}명', { used: 0, members: idleMembers })}</span></span>
                </div>
              )}
            </div>
          </div>
        )}
    </Panel>
  )
}
