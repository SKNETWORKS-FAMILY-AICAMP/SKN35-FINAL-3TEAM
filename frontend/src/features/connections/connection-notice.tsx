// 연결 안내: 고른 도구 가운데 계정 연결이 필요한데 아직 쓸 수 없는 것을, 실행하기 전에 알려 준다.
import { CircleAlert } from 'lucide-react'
import { Link } from 'react-router'
import { useCatalog } from '@/api/hooks'
import type { ConnectionProvider } from '@/api/me'
import { useT } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { isUsable, PROVIDER_NAME, STATUS_TEXT, useConnections } from './connection'

const needsAccount = (server?: string | null): server is ConnectionProvider => !!server && server in PROVIDER_NAME

export function ConnectionNotice({ tools, className }: { tools: string[]; className?: string }) {
  const t = useT()
  const catalog = useCatalog().data?.tools ?? []
  const using = catalog.filter((tool) => tools.includes(tool.id) && needsAccount(tool.mcp_server))
  const connections = useConnections(using.length > 0).data ?? []
  const blocked = connections.filter((c) => !isUsable(c) && using.some((tool) => tool.mcp_server === c.provider))
  if (!blocked.length) return null
  return (
    <ul className={cn('grid gap-2', className)}>
      {blocked.map((c) => {
        const names = using.filter((tool) => tool.mcp_server === c.provider).map((tool) => tool.display_name).join(', ')
        return (
          <li key={c.provider} className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg bg-warning/10 px-3 py-2 text-xs text-warning">
            <CircleAlert className="size-3.5 shrink-0" aria-hidden />
            <span className="min-w-0 flex-1">
              {c.status === 'disconnected'
                ? t('{account} 계정을 아직 연결하지 않아 이 도구를 쓸 수 없어요: {tools}', { account: t(PROVIDER_NAME[c.provider]), tools: names })
                : t('{account}: {status}. 이 도구가 실패할 수 있으니 계속되면 관리자에게 알려 주세요: {tools}', { account: t(PROVIDER_NAME[c.provider]), status: t(STATUS_TEXT[c.status]), tools: names })}
            </span>
            {/* 쓰던 글이나 고치던 설정이 사라지지 않게 새 창으로 연다 */}
            {c.status === 'disconnected' && <Link to="/connections" target="_blank" className="shrink-0 font-semibold underline">{t('계정 연결하기')}</Link>}
          </li>
        )
      })}
    </ul>
  )
}
