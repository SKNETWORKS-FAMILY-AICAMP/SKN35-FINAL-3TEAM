// 앱 틀 (피그마 시안 '에이전트 빌더 페이지 레이아웃' 기준).
// 사용자: 왼쪽 메뉴(로고·새 에이전트·메뉴·최근·계정) + 위쪽 줄(경로·검색·승인 알림). 접으면 아이콘만 있는 64px 레일.
// 관리자 콘솔: 왼쪽 메뉴(관리자 모드 표시·묶음 제목 있는 메뉴·계정)만 있고 위쪽 줄은 없다.
// 메뉴 묶음은 app.tsx 가 정해서 넘긴다.
import { useQuery } from '@tanstack/react-query'
import type { LucideIcon } from 'lucide-react'
import { ArrowLeftRight, Bell, Bot, ChevronRight, CircleCheck, LogOut, MessageSquare, Moon, PanelLeft, Plus, Search, ShieldCheck, Sun } from 'lucide-react'
import { createContext, Fragment, useContext, useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { Link, NavLink, useNavigate } from 'react-router'
import { api } from '@/api/client'
import type { Me } from '@/api/types'
import { LangButton } from '@/components/lang-toggle'
import { Button } from '@/components/ui/button'
import { useT } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { setTheme, useTheme } from '@/lib/theme'

export type NavGroup = { title: string; pages: { path: string; name: string; icon: LucideIcon }[] }

const NAV_KEY = 'agent-builder.nav-collapsed'
const BRAND = 'Agent Argus'

// 상세 화면이 경로 줄 끝에 붙일 이름 (에이전트 이름·워크플로 이름·대화 제목)
const CrumbContext = createContext<(name: string | undefined) => void>(() => {})

export function useCrumb(name: string | null | undefined) {
  const set = useContext(CrumbContext)
  useEffect(() => {
    set(name ?? undefined)
    return () => set(undefined)
  }, [name, set])
}

const NARROW = '(max-width: 1100px)' // 이보다 좁으면 메뉴를 저절로 접는다

function readCollapsed() {
  try { return localStorage.getItem(NAV_KEY) === '1' } catch { return false }
}

function useNarrow() {
  return useSyncExternalStore(
    (listener) => { const m = matchMedia(NARROW); m.addEventListener('change', listener); return () => m.removeEventListener('change', listener) },
    () => matchMedia(NARROW).matches,
  )
}

function Logo({ size = 28 }: { size?: number }) {
  return (
    <span aria-hidden className="grid shrink-0 place-items-center rounded-lg bg-gradient-to-br from-primary to-tile-violet font-bold text-white" style={{ width: size, height: size, fontSize: size * 0.5 }}>
      A
    </span>
  )
}

function Avatar({ name }: { name: string }) {
  return (
    <span aria-hidden className="grid size-8 shrink-0 place-items-center rounded-full bg-tile-orange text-[13px] font-bold text-white">
      {name.charAt(0)}
    </span>
  )
}

const Count = ({ n, rail }: { n: number; rail?: boolean }) => (n > 0 ? (
  <span className={cn('grid place-items-center rounded-full bg-primary font-semibold text-primary-foreground tabular-nums',
    rail ? 'absolute top-1 right-1 size-2 text-[0px]' : 'h-5 min-w-5 px-1.5 text-[11px]')}>
    {n > 99 ? '99+' : n}
  </span>
) : null)

export function Shell({ admin, home, groups, counts, switchTo, crumbs, me, onLogout, children }: {
  admin?: boolean // 관리자 콘솔 모양 (위쪽 줄 없음, 묶음 제목 보임)
  home: string
  groups: NavGroup[]
  counts: Record<string, number> // 메뉴 옆 숫자 (주소별)
  switchTo?: { to: string; label: string } // 관리자만: 업무 화면 ↔ 관리자 콘솔
  crumbs: string[]
  me?: Me
  onLogout?: () => void
  children: ReactNode
}) {
  const [folded, setCollapsed] = useState(readCollapsed)
  const [detail, setDetail] = useState<string>()
  const trail = detail ? [...crumbs, detail] : crumbs
  const narrow = useNarrow()
  const collapsed = folded || narrow
  const dark = useTheme() === 'dark'
  const t = useT()
  const approvals = counts['/approvals'] ?? 0
  const unread = counts['/inbox'] ?? 0

  function toggle() {
    setCollapsed((previous) => {
      try { localStorage.setItem(NAV_KEY, previous ? '0' : '1') } catch { /* 저장 못 해도 화면은 바뀜 */ }
      return !previous
    })
  }
  const themeButton = (
    <Button variant="ghost" size="icon-sm" onClick={() => setTheme(dark ? 'light' : 'dark')} title={dark ? t('라이트 모드로') : t('다크 모드로')} aria-label={dark ? t('라이트 모드로') : t('다크 모드로')}>
      {dark ? <Sun /> : <Moon />}
    </Button>
  )

  return (
    <div className={cn('grid h-screen overflow-hidden', collapsed ? 'grid-cols-[64px_minmax(0,1fr)]' : 'grid-cols-[240px_minmax(0,1fr)]')}>
      <aside className="flex min-h-0 flex-col border-r border-sidebar-border bg-sidebar">
        {/* 로고 */}
        <div className={cn('flex shrink-0 items-center gap-2.5', collapsed ? 'flex-col justify-center gap-2 pt-4 pb-2' : 'h-[69px] pr-3 pl-4')}>
          <Link to={home} className="flex min-w-0 flex-1 items-center gap-2.5" title={collapsed ? BRAND : undefined}>
            <Logo size={collapsed ? 32 : 28} />
            {!collapsed && (
              <span className="grid min-w-0 leading-tight">
                <strong className="truncate text-[15px] font-bold tracking-tight">{BRAND}</strong>
                <small className="truncate text-xs text-muted-foreground">{admin ? t('관리자 콘솔') : 'Deep Agent Platform'}</small>
              </span>
            )}
          </Link>
          {!narrow && (
            <Button variant="ghost" size="icon-sm" onClick={toggle} aria-expanded={!collapsed} title={collapsed ? t('메뉴 펼치기') : t('메뉴 접기')} aria-label={collapsed ? t('메뉴 펼치기') : t('메뉴 접기')}>
              <PanelLeft />
            </Button>
          )}
        </div>

        {/* 사용자: 새 에이전트 / 관리자: 관리자 모드 표시 */}
        <div className={cn('shrink-0', collapsed ? 'flex justify-center pb-2' : 'px-3 pb-2')}>
          {admin ? (
            !collapsed ? (
              <div className="flex h-[42px] items-center gap-2 rounded-[10px] border border-tile-orange/30 bg-tile-orange/10 px-3 text-[13px]">
                <ShieldCheck className="size-4 text-tile-orange" aria-hidden />
                <strong className="flex-1 font-semibold">{t('관리자 모드')}</strong>
                <small className="text-xs text-muted-foreground">{t('운영 서버')}</small>
              </div>
            ) : <span title={t('관리자 모드')} className="grid size-10 place-items-center rounded-[10px] bg-tile-orange/10 text-tile-orange"><ShieldCheck className="size-[18px]" /></span>
          ) : (
            <Link to="/new" title={collapsed ? t('새 에이전트') : undefined}
              className={cn('flex items-center gap-2.5 rounded-[10px] border border-input bg-card text-sm font-medium hover:bg-muted',
                collapsed ? 'size-10 justify-center' : 'h-10 px-3')}>
              <span className="grid size-5 place-items-center rounded-md bg-primary text-primary-foreground"><Plus className="size-3.5" /></span>
              {!collapsed && <span className="flex-1">{t('새 에이전트')}</span>}
            </Link>
          )}
        </div>

        <nav className={cn("grid min-h-0 flex-1 content-start gap-3 overflow-x-hidden overflow-y-auto pt-1 pb-3", collapsed ? "px-2" : "px-3")}>
          {groups.map((group, i) => (
            <div key={group.title} className={cn('grid gap-0.5', collapsed && i > 0 && 'border-t border-sidebar-border pt-2')}>
              {admin && !collapsed && <p className="px-2.5 pt-1.5 pb-1 text-xs text-muted-foreground">{group.title}</p>}
              {group.pages.map(({ path, name, icon: Icon }) => (
                <NavLink
                  key={path}
                  to={path}
                  title={collapsed ? name : undefined}
                  className={({ isActive }) => cn(
                    'relative flex h-9 items-center gap-2.5 rounded-lg px-2.5 text-sm text-sidebar-foreground hover:bg-sidebar-accent/60 hover:text-foreground',
                    collapsed && 'mx-auto size-10 justify-center px-0',
                    isActive && 'bg-sidebar-accent font-medium text-sidebar-accent-foreground',
                  )}
                >
                  <Icon className="size-[18px] shrink-0" aria-hidden />
                  {!collapsed && <span className="min-w-0 flex-1 truncate">{name}</span>}
                  <Count n={counts[path] ?? 0} rail={collapsed} />
                </NavLink>
              ))}
            </div>
          ))}
          {!admin && !collapsed && <Recents />}
        </nav>

        <div className="grid shrink-0 gap-1 border-t border-sidebar-border p-3">
          {switchTo && (
            <Link to={switchTo.to} title={collapsed ? switchTo.label : undefined}
              className={cn('flex h-8 items-center gap-2.5 rounded-lg px-2.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground', collapsed && 'justify-center px-0')}>
              <ArrowLeftRight className="size-3.5 shrink-0" aria-hidden />
              {!collapsed && switchTo.label}
            </Link>
          )}
          {me && (
            <div className={cn('flex min-w-0 items-center gap-2.5', collapsed && 'flex-col')}>
              <Link to={admin ? home : '/memories'} title={admin ? me.name : t('내 기억')} className="flex min-w-0 flex-1 items-center gap-2.5">
                <Avatar name={me.name} />
                {!collapsed && (
                  <span className="grid min-w-0 leading-tight">
                    <strong className="truncate text-sm font-medium">{me.name}</strong>
                    <small className="truncate text-xs text-muted-foreground">
                      {admin ? [me.dept_name, t('시스템 관리자')].filter(Boolean).join(' · ') : [me.dept_name, me.job].filter(Boolean).join(' · ')}
                    </small>
                  </span>
                )}
              </Link>
              {!collapsed && <LangButton />}
              {!collapsed && themeButton}
              {onLogout && <Button variant="ghost" size="icon-sm" onClick={onLogout} title={t('로그아웃')} aria-label={t('로그아웃')}><LogOut /></Button>}
            </div>
          )}
          {collapsed && <div className="grid justify-center gap-1"><LangButton />{themeButton}</div>}
        </div>
      </aside>

      <div className="flex min-h-0 min-w-0 flex-col">
        {!admin && (
          <header className="flex h-14 shrink-0 items-center justify-between gap-3 border-b pr-5 pl-7">
            <nav className="flex min-w-0 items-center gap-1.5 text-sm text-muted-foreground" aria-label={t('현재 위치')}>
              {trail.map((crumb, i) => (
                <Fragment key={i}>
                  {i > 0 && <ChevronRight className="size-3.5 opacity-70" aria-hidden />}
                  {i === trail.length - 1 ? <strong className="truncate font-medium text-foreground">{crumb}</strong> : <span className="truncate">{crumb}</span>}
                </Fragment>
              ))}
            </nav>
            <div className="flex items-center gap-2">
              <GlobalSearch />
              {'/approvals' in counts && (
                <Button asChild variant="ghost" size="icon" className="relative" title={t('승인함')}>
                  <Link to="/approvals" aria-label={approvals ? t('승인함, 기다리는 승인 {n}개', { n: approvals }) : t('승인함')}>
                    <CircleCheck className="size-[18px]" />
                    {approvals > 0 && <span aria-hidden className="absolute top-2 right-2 size-[7px] rounded-full bg-destructive ring-2 ring-background" />}
                  </Link>
                </Button>
              )}
              {'/inbox' in counts && (
                <Button asChild variant="ghost" size="icon" className="relative" title={t('알림함')}>
                  <Link to="/inbox" aria-label={unread ? t('알림함, 읽지 않은 알림 {n}개', { n: unread }) : t('알림함')}>
                    <Bell className="size-[18px]" />
                    {unread > 0 && <span aria-hidden className="absolute top-2 right-2 size-[7px] rounded-full bg-destructive ring-2 ring-background" />}
                  </Link>
                </Button>
              )}
            </div>
          </header>
        )}
        <main className="min-h-0 flex-1 overflow-y-auto"><CrumbContext.Provider value={setDetail}>{children}</CrumbContext.Provider></main>
      </div>
    </div>
  )
}

// 왼쪽 메뉴 '최근': 최근 대화 3개 (GET /api/chat/sessions)
function Recents() {
  const sessions = useQuery({ queryKey: ['chat-sessions'], queryFn: api.chat.sessions }).data ?? []
  const t = useT()
  if (!sessions.length) return null
  const dots = ['bg-tile-violet', 'bg-tile-green', 'bg-tile-orange']
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-0.5">
      <p className="px-2.5 pt-2 pb-1 text-xs text-muted-foreground">{t('최근')}</p>
      {sessions.slice(0, 3).map((s, i) => (
        <NavLink key={s.id} to={`/chat/${s.id}`}
          className={({ isActive }) => cn('flex h-[34px] items-center gap-2.5 rounded-lg px-2.5 text-[13px] text-sidebar-foreground hover:bg-sidebar-accent/60 hover:text-foreground', isActive && 'bg-sidebar-accent text-foreground')}>
          <i aria-hidden className={cn('size-2 shrink-0 rounded-full', dots[i])} />
          <span className="min-w-0 truncate" title={s.title ?? undefined}>{s.title ?? s.agent_name ?? t('새 대화')}</span>
        </NavLink>
      ))}
    </div>
  )
}

// 위쪽 줄 검색: 쓸 수 있는 에이전트와 내 대화 제목에서 찾는다 (서버 목록을 받아 브라우저에서 거른다)
function GlobalSearch() {
  const [text, setText] = useState('')
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const navigate = useNavigate()
  const t = useT()
  const agents = useQuery({ queryKey: ['agents', 'usable'], queryFn: () => api.agents.usable(), enabled: open })
  const sessions = useQuery({ queryKey: ['chat-sessions'], queryFn: api.chat.sessions, enabled: open })
  const q = text.trim()
  const hits = q ? [
    ...(agents.data ?? []).filter((a) => a.name.includes(q)).slice(0, 5).map((a) => ({ key: `a${a.id}`, to: `/agents/${a.id}`, name: a.name, icon: Bot })),
    ...(sessions.data ?? []).filter((s) => (s.title ?? '').includes(q)).slice(0, 5).map((s) => ({ key: `s${s.id}`, to: `/chat/${s.id}`, name: s.title ?? '', icon: MessageSquare })),
  ] : []

  useEffect(() => {
    const close = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [])

  return (
    <div ref={box} className="relative hidden md:block">
      <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
      <input
        value={text}
        onChange={(e) => { setText(e.target.value); setOpen(true) }}
        onFocus={() => setOpen(true)}
        onKeyDown={(e) => { if (e.key === 'Enter' && hits[0]) { navigate(hits[0].to); setOpen(false); setText('') } if (e.key === 'Escape') setOpen(false) }}
        placeholder={t('에이전트·대화 검색')}
        aria-label={t('에이전트·대화 검색')}
        className="h-9 w-64 rounded-[10px] border bg-surface-2 pr-3 pl-9 text-[13px] outline-none placeholder:text-muted-foreground focus:border-ring"
      />
      {open && q && (
        <div className="absolute top-full right-0 z-50 mt-1.5 w-80 overflow-hidden rounded-xl border bg-popover p-1 shadow-lg">
          {hits.map(({ key, to, name, icon: Icon }) => (
            <Link key={key} to={to} onClick={() => { setOpen(false); setText('') }} className="flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm hover:bg-muted">
              <Icon className="size-4 text-muted-foreground" aria-hidden /><span className="truncate">{name}</span>
            </Link>
          ))}
          {!hits.length && <p className="px-2.5 py-3 text-[13px] text-muted-foreground">{agents.isPending || sessions.isPending ? t('찾는 중…') : t('맞는 에이전트·대화가 없어요.')}</p>}
        </div>
      )}
    </div>
  )
}
