// 앱 틀 (기존 Agent Argus 화면): 왼쪽 묶음 메뉴(접으면 아이콘만) + 위쪽 경로·승인 알림·다크 모드·계정 줄.
// 메뉴 묶음은 app.tsx 가 정해서 넘긴다 (업무 화면 / 관리자 콘솔).
import type { LucideIcon } from 'lucide-react'
import { ArrowLeftRight, Bell, ChevronRight, LogOut, Moon, PanelLeftClose, PanelLeftOpen, Sun } from 'lucide-react'
import { createContext, Fragment, useContext, useEffect, useState, useSyncExternalStore, type ReactNode } from 'react'
import { Link, NavLink } from 'react-router'
import type { Me } from '@/api/types'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { setTheme, useTheme } from '@/lib/theme'

export type NavGroup = { title: string; pages: { path: string; name: string; icon: LucideIcon }[] }

const NAV_KEY = 'agent-builder.nav-collapsed'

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

function Avatar({ name, small }: { name: string; small?: boolean }) {
  return (
    <span aria-hidden className={cn('grid shrink-0 place-items-center rounded-full bg-accent font-bold text-accent-foreground', small ? 'size-[26px] text-xs' : 'size-8 text-[13px]')}>
      {name.charAt(0)}
    </span>
  )
}

export function Shell({ brand, subtitle, home, groups, counts, switchTo, crumbs, me, onLogout, children }: {
  brand: string
  subtitle: string
  home: string
  groups: NavGroup[]
  counts: Record<string, number> // 메뉴 옆 빨간 숫자 (주소별)
  switchTo?: { to: string; label: string } // 업무 화면 ↔ 관리자 콘솔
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
  const theme = useTheme()
  const dark = theme === 'dark'
  const approvals = counts['/approvals'] ?? 0

  function toggle() {
    setCollapsed((previous) => {
      try { localStorage.setItem(NAV_KEY, previous ? '0' : '1') } catch { /* 저장 못 해도 화면은 바뀜 */ }
      return !previous
    })
  }

  return (
    <div className={cn('grid h-screen overflow-hidden', collapsed ? 'grid-cols-[64px_minmax(0,1fr)]' : 'grid-cols-[240px_minmax(0,1fr)]')}>
      <aside className="flex min-h-0 flex-col border-r bg-sidebar">
        <div className={cn('flex shrink-0 items-center gap-2', collapsed ? 'justify-center py-3.5' : 'h-14 pr-3 pl-4')}>
          {!collapsed && (
            <Link to={home} className="grid min-w-0 flex-1 leading-tight">
              <strong className="text-[15px] font-extrabold tracking-tight">{brand}</strong>
              <small className="text-[11.5px] text-muted-foreground">{subtitle}</small>
            </Link>
          )}
          {!narrow && (
            <Button variant="ghost" size="icon-sm" onClick={toggle} aria-expanded={!collapsed} title={collapsed ? '메뉴 펼치기' : '메뉴 접기'}>
              {collapsed ? <PanelLeftOpen /> : <PanelLeftClose />}
            </Button>
          )}
        </div>

        <nav className="grid min-h-0 flex-1 content-start gap-3.5 overflow-y-auto px-2.5 pt-1.5 pb-3">
          {groups.map((group, i) => (
            <div key={group.title} className={cn('grid gap-0.5', collapsed && i > 0 && 'border-t pt-1.5')}>
              {!collapsed && <p className="px-2.5 pt-1.5 pb-1 text-xs font-semibold text-muted-foreground/80">{group.title}</p>}
              {group.pages.map(({ path, name, icon: Icon }) => {
                const count = counts[path] ?? 0
                return (
                  <NavLink
                    key={path}
                    to={path}
                    title={collapsed ? name : undefined}
                    className={({ isActive }) => cn(
                      'relative flex h-[38px] items-center gap-2.5 rounded-lg px-2.5 text-sm font-medium text-strong hover:bg-muted hover:text-foreground [&_svg]:text-muted-foreground',
                      collapsed && 'justify-center px-0',
                      isActive && 'bg-accent font-bold text-accent-foreground hover:bg-accent hover:text-accent-foreground [&_svg]:text-primary',
                    )}
                  >
                    <Icon className="size-[18px] shrink-0" aria-hidden />
                    {!collapsed && <span className="min-w-0 flex-1 truncate">{name}</span>}
                    {count > 0 && (
                      <span className={cn('grid place-items-center rounded-full bg-destructive font-bold text-white',
                        collapsed ? 'absolute top-0.5 right-1 h-4 min-w-4 px-1 text-[10px]' : 'h-5 min-w-5 px-1.5 text-[11.5px]')}>
                        {count > 99 ? '99+' : count}
                      </span>
                    )}
                  </NavLink>
                )
              })}
            </div>
          ))}
        </nav>

        <div className="grid shrink-0 gap-1 border-t p-2.5">
          {switchTo && (
            <Link to={switchTo.to} title={collapsed ? switchTo.label : undefined}
              className={cn('flex h-9 items-center gap-2.5 rounded-lg px-2.5 text-[13px] font-semibold text-muted-foreground hover:bg-muted hover:text-foreground', collapsed && 'justify-center px-0')}>
              <ArrowLeftRight className="size-4 shrink-0" aria-hidden />
              {!collapsed && switchTo.label}
            </Link>
          )}
          {me && (
            <div className={cn('flex min-w-0 items-center gap-2.5 rounded-lg p-2', collapsed && 'justify-center p-1.5')}>
              <Avatar name={me.name} />
              {!collapsed && (
                <span className="grid min-w-0 leading-tight">
                  <strong className="truncate text-[13.5px]">{me.name}</strong>
                  <small className="truncate text-xs text-muted-foreground">{[me.dept_name, me.job].filter(Boolean).join(' · ')}</small>
                </span>
              )}
            </div>
          )}
        </div>
      </aside>

      <div className="flex min-h-0 min-w-0 flex-col">
        <header className="flex h-14 shrink-0 items-center justify-between gap-3 border-b bg-card pr-5 pl-6">
          <nav className="flex min-w-0 items-center gap-1.5 text-sm text-muted-foreground" aria-label="현재 위치">
            {trail.map((crumb, i) => (
              <Fragment key={i}>
                {i > 0 && <ChevronRight className="size-3.5 text-muted-foreground/70" aria-hidden />}
                {i === trail.length - 1 ? <strong className="font-bold text-foreground">{crumb}</strong> : <span>{crumb}</span>}
              </Fragment>
            ))}
          </nav>
          <div className="flex items-center gap-1">
            {'/approvals' in counts && (
              <Button asChild variant="ghost" size="icon" className="relative" title="승인함">
                <Link to="/approvals" aria-label={approvals ? `승인함, 기다리는 승인 ${approvals}개` : '승인함'}>
                  <Bell className="size-[18px]" />
                  {approvals > 0 && <span aria-hidden className="absolute top-2 right-2 size-[7px] rounded-full bg-destructive ring-2 ring-card" />}
                </Link>
              </Button>
            )}
            <Button variant="ghost" size="icon" onClick={() => setTheme(dark ? 'light' : 'dark')} title={dark ? '라이트 모드로' : '다크 모드로'}>
              {dark ? <Sun className="size-[18px]" /> : <Moon className="size-[18px]" />}
            </Button>
            {me && (
              <Link to="/memories" title="내 기억" className="ml-2 flex items-center gap-2 rounded-md border-l pl-3.5 text-[13.5px] font-semibold leading-tight hover:text-primary">
                <Avatar name={me.name} small />
                <span className="grid">{me.name}<small className="text-[11.5px] font-medium text-muted-foreground">{me.dept_name}</small></span>
              </Link>
            )}
            {onLogout && (
              <Button variant="ghost" size="icon" onClick={onLogout} title="로그아웃" aria-label="로그아웃"><LogOut /></Button>
            )}
          </div>
        </header>
        <main className="min-h-0 flex-1 overflow-y-auto"><CrumbContext.Provider value={setDetail}>{children}</CrumbContext.Provider></main>
      </div>
    </div>
  )
}
