// 화면 목록과 앱 틀. 메뉴 묶음·이름·아이콘·주소를 여기 한 곳에서 정하고, 왼쪽 메뉴·위쪽 경로 줄·라우트가 모두 이 목록을 읽는다.
// 관리자 콘솔(/admin/*)은 메뉴 묶음 전체를 관리자용으로 바꿔 끼운다.
import type { LucideIcon } from 'lucide-react'
import { Bot, KeyRound, LayoutTemplate, ListChecks, MessageSquare, Plug, Share2, ShieldCheck, Users, Workflow } from 'lucide-react'
import { useQuery } from '@tanstack/react-query'
import { CircleCheck, FileText, House, LayoutDashboard } from 'lucide-react'
import type { ReactNode } from 'react'
import { matchPath, Navigate, Route, Routes, useLocation } from 'react-router'
import { toast } from 'sonner'
import { api, ApiRequestError } from '@/api/client'
import { canOpenConsole, useCan, useMe, usePendingApprovals, useSharesToDecide, type ConsoleView } from '@/api/hooks'
import type { Me } from '@/api/types'
import { ErrorBoundary } from '@/components/error-boundary'
import { QueryStatus } from '@/components/layout'
import { Shell } from '@/components/shell'
import { KoreanOnly, useT } from '@/lib/i18n'
import { errorMessage } from '@/lib/utils'
import AuditPage from '@/pages/admin/audit'
import CompanyDocsPage from '@/pages/admin/company-docs'
import DashboardPage from '@/pages/admin/dashboard'
import EmployeesPage from '@/pages/admin/employees'
import McpServersPage from '@/pages/admin/mcp-servers'
import PermissionsPage from '@/pages/admin/permissions'
import PoliciesPage from '@/pages/admin/policies'
import SharesPage from '@/pages/admin/shares'
import TemplatesAdminPage from '@/pages/admin/templates'
import AgentBuilderPage from '@/pages/user/agent-builder'
import AgentsPage from '@/pages/user/agents'
import ApprovalsPage from '@/pages/user/approvals'
import ChatPage from '@/pages/user/chat'
import ConnectionsPage from '@/pages/user/connections'
import HomePage from '@/pages/user/home'
import LandingPage from '@/pages/landing'
import MemoriesPage from '@/pages/user/memories'
import MyDocumentsPage from '@/pages/user/my-documents'
import NewPage from '@/pages/user/new'
import TemplatesPage from '@/pages/user/templates'
import WorkflowEditorPage from '@/pages/user/workflow-editor'
import WorkflowsPage from '@/pages/user/workflows'

// icon 이 없는 화면은 메뉴에 안 나오는 상세 화면. 경로 줄에는 목록 이름 뒤에 상세 화면이 useCrumb 으로 준 이름이 붙는다
// perm 은 화면 권한 키 (/auth/me 의 screen_permissions). 권한이 없으면 메뉴에서 빠지고 주소로 와도 막힌다
// view 는 관리자가 아니어도 보기 권한을 주면 열리는 콘솔 화면. 나머지 콘솔 화면은 관리자만 연다
type Screen = { path: string; route?: string; name: string; icon?: LucideIcon; perm?: string; view?: ConsoleView; element: ReactNode }
type Group = { title: string; screens: Screen[] }

const BRAND = 'Agent Argus'

// 메뉴 순서·묶음은 피그마 시안 기준 (사용자: 한 줄 목록 / 관리자: 개요·운영·연결·보안·기록)
const USER_GROUPS: Group[] = [
  { title: '업무', screens: [
    { path: '/home', name: '홈', icon: House, element: <HomePage /> },
    { path: '/chat', route: '/chat/:sessionId?', name: '대화', icon: MessageSquare, perm: 'chat', element: <KoreanOnly><ChatPage /></KoreanOnly> }, // 채팅은 언제나 한국어
    { path: '/documents', name: '문서함', icon: FileText, perm: 'documents', element: <MyDocumentsPage /> },
    { path: '/approvals', name: '승인함', icon: CircleCheck, perm: 'approvals', element: <ApprovalsPage /> },
    { path: '/shares', name: '에이전트·워크플로 공유', icon: Share2, perm: 'approvals', element: <SharesPage /> }, // 팀장이 부서·전사 공유 요청을 결정하는 곳
    { path: '/agents', name: '에이전트', icon: Bot, perm: 'agents', element: <AgentsPage /> },
    { path: '/agents/:agentId', name: '에이전트', perm: 'agents', element: <AgentBuilderPage /> },
    { path: '/workflows', name: '워크플로', icon: Workflow, perm: 'workflows', element: <WorkflowsPage /> },
    { path: '/workflows/:workflowId', name: '워크플로', perm: 'workflows', element: <WorkflowEditorPage /> },
    { path: '/templates', name: '템플릿', icon: LayoutTemplate, perm: 'templates', element: <TemplatesPage /> },
    { path: '/new', name: '새로 만들기', perm: 'new', element: <NewPage /> }, // 왼쪽 위 '새로 만들기' 단추로 연다
    { path: '/memories', name: '내 기억', element: <MemoriesPage /> }, // 아래 둘은 왼쪽 아래 내 이름 메뉴에서 연다 (components/account-menu.tsx)
    { path: '/connections', name: '연결된 계정', element: <ConnectionsPage /> },
  ] },
]

const ADMIN_GROUPS: Group[] = [
  { title: '개요', screens: [{ path: '/admin/dashboard', name: '대시보드', icon: LayoutDashboard, view: 'dashboard', element: <DashboardPage /> }] }, // 관리자 첫 화면
  { title: '운영', screens: [
    { path: '/admin/employees', name: '직원 관리', icon: Users, element: <EmployeesPage /> },
    { path: '/admin/shares', name: '공유 요청 승인', icon: Share2, element: <SharesPage /> },
    { path: '/admin/documents', name: '전사 문서', icon: FileText, element: <CompanyDocsPage /> },
    { path: '/admin/templates', name: '템플릿 관리', icon: LayoutTemplate, element: <TemplatesAdminPage /> },
  ] },
  { title: '연결·보안', screens: [
    { path: '/admin/mcp', name: 'MCP 서버', icon: Plug, element: <McpServersPage /> },
    { path: '/admin/policies', name: '정책 규칙', icon: ShieldCheck, view: 'policy', element: <PoliciesPage /> },
    { path: '/admin/permissions', name: '역할별 화면 권한', icon: KeyRound, element: <PermissionsPage /> },
  ] },
  { title: '기록', screens: [
    { path: '/admin/audit', name: '감사 로그', icon: ListChecks, view: 'audit', element: <AuditPage /> },
  ] },
]

// 메뉴·경로 줄 이름은 고른 언어로 바꿔 보여 준다 (lib/i18n.ts). 목록 안의 이름은 한국어 원문 그대로 둔다
const menu = (groups: Group[], t: (ko: string) => string) =>
  groups.map((g) => ({ title: t(g.title), pages: g.screens.flatMap((s) => (s.icon ? [{ path: s.path, name: t(s.name), icon: s.icon }] : [])) }))

const screens = (groups: Group[]) => groups.flatMap((g) => g.screens.map((s) => ({ ...s, group: g.title })))

export function App() {
  const query = useMe()
  if (!query.data) {
    if (query.error instanceof ApiRequestError && query.error.status === 401) return <LandingPage />
    return <QueryStatus query={query} kind="page" className="m-8" />
  }
  return <Workspace me={query.data} />
}

function Workspace({ me }: { me?: Me }) {
  const { ready, can } = useCan()
  const t = useT()
  const pending = usePendingApprovals().data?.length ?? 0
  const shares = useSharesToDecide(ready).data ?? 0 // 내가 결정할 공유 요청 (부서장·관리자)
  const { pathname } = useLocation()
  const adminGroups = ADMIN_GROUPS.map((g) => ({ ...g, screens: g.screens.filter((s) => canOpenConsole(me, s.view)) })).filter((g) => g.screens.length)
  const adminHome = adminGroups[0]?.screens[0].path // 열 수 있는 콘솔 화면이 없으면 undefined
  const admin = !!adminHome && pathname.startsWith('/admin')
  const unread = useQuery({ queryKey: ['inbox', 'unread'], queryFn: api.inbox.unread,
    enabled: ready && !admin && can('inbox'), refetchInterval: 30000 }).data?.unread ?? 0
  const allowed = (s: Screen) => !s.perm || can(s.perm)
  const userGroups = USER_GROUPS.map((g) => ({ ...g, screens: g.screens.filter(allowed) })).filter((g) => g.screens.length)
  const visible = [...screens(USER_GROUPS), ...screens(adminGroups)]
  const current = visible.find((s) => matchPath(s.route ?? s.path, pathname))
  const userHome = userGroups[0]?.screens[0].path ?? '/' // 시안: 첫 화면은 홈

  return (
    <Shell
      admin={admin} // 시안: 관리자 콘솔은 위쪽 줄 없이 왼쪽 메뉴만
      home={admin ? adminHome : userHome}
      groups={menu(admin ? adminGroups : userGroups, t)}
      counts={{ ...(can('approvals') && { '/approvals': pending, '/shares': shares }), ...(can('inbox') && { '/inbox': unread }),
        ...(me?.is_admin && { '/admin/shares': shares }) }}
      switchTo={adminHome ? (admin ? { to: userHome, label: t('업무 화면으로') } : { to: adminHome, label: t('관리자 콘솔') }) : undefined}
      crumbs={current ? [t(current.group), t(current.name)] : [BRAND]}
      me={me}
      onLogout={() => {
        void api.logout().then(() => window.location.assign('/login')).catch((error) => toast.error(errorMessage(error)))
      }}
    >
      {ready && (
        <ErrorBoundary key={pathname}>{/* 다른 메뉴로 가면 다시 그린다 */}
        <Routes>
          <Route path="/" element={userHome === '/' ? <Notice text={t('쓸 수 있는 화면이 없어요. 관리자에게 화면 권한을 요청해 주세요.')} /> : <Navigate to={me?.is_admin && adminHome ? adminHome : userHome} replace />} />
          <Route path="/login" element={<Navigate to={me?.is_admin && adminHome ? adminHome : userHome} replace />} />
          <Route path="/inbox" element={<Navigate to={userHome} replace />} />
          {adminHome && <Route path="/admin" element={<Navigate to={adminHome} replace />} />}
          {visible.map((s) => (
            <Route key={s.path} path={s.route ?? s.path}
              element={allowed(s) ? s.element : <Notice text={t("'{name}' 화면을 쓸 권한이 없어요. 필요하면 관리자에게 요청해 주세요.", { name: t(s.name) })} />} />
          ))}
          <Route path="*" element={<Notice text={t('없는 화면이에요.')} />} />
        </Routes>
        </ErrorBoundary>
      )}
    </Shell>
  )
}

const Notice = ({ text }: { text: string }) => <div className="p-8 text-muted-foreground">{text}</div>
