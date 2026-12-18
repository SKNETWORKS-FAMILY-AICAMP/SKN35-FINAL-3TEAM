// 계정 연결 화면 조각: 홈 상단 안내 띠, 내 기억 화면의 '연결된 계정' 목록
import { CheckCircle2, CircleAlert, HardDrive, Link2, Mail, RefreshCw } from 'lucide-react'
import type { ConnectionProvider } from '@/api/me'
import { QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { isUsable, PROVIDER_NAME, STATUS_TEXT, useConnect, useConnections } from '@/features/connections/connection'
import { useT } from '@/lib/i18n'
import { cn } from '@/lib/utils'

const ICON: Record<ConnectionProvider, typeof Mail> = { gmail: Mail, drive: HardDrive }

// 홈 맨 위: 연결할 수 있는데 아직 안 한 계정이 있을 때만 보인다
export function ConnectionBanner() {
  const t = useT()
  const q = useConnections()
  const connect = useConnect()
  const todo = (q.data ?? []).filter((c) => c.status === 'disconnected')
  if (!todo.length) return null
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-xl border bg-accent px-4 py-3 text-sm text-accent-foreground">
      <Link2 className="size-4 shrink-0" aria-hidden />
      <span className="min-w-0 flex-1">
        {t('{names} 계정을 연결하면 에이전트가 메일과 파일을 읽고 초안을 만들 수 있어요.', { names: todo.map((c) => t(PROVIDER_NAME[c.provider])).join('·') })}
      </span>
      {todo.map((c) => (
        <Button key={c.provider} size="sm" disabled={connect.isPending} onClick={() => connect.mutate(c.provider)}>
          {todo.length > 1 ? t('{name} 연결하기', { name: t(PROVIDER_NAME[c.provider]) }) : t('연결하기')}
        </Button>
      ))}
    </div>
  )
}

// 내 기억 화면: 계정마다 상태와 연결 단추
export function ConnectionList() {
  const t = useT()
  const q = useConnections()
  const connect = useConnect()
  if (!q.data) return <QueryStatus query={q} />
  return (
    <div className="grid gap-2">
    <ul className="grid gap-2">
      {q.data.map((c) => {
        const Icon = ICON[c.provider]
        const ok = isUsable(c)
        return (
          <li key={c.provider} className="flex items-center gap-3 rounded-lg border px-4 py-3">
            <span className="grid size-9 place-items-center rounded-lg bg-surface-2"><Icon className="size-4" aria-hidden /></span>
            <div className="min-w-0 flex-1">
              <div className="text-sm font-medium">{t(PROVIDER_NAME[c.provider])}</div>
              <div className={cn('flex items-center gap-1 text-xs', ok ? 'text-success' : 'text-muted-foreground')}>
                {ok ? <CheckCircle2 className="size-3.5" /> : <CircleAlert className="size-3.5" />}{t(STATUS_TEXT[c.status])}
              </div>
            </div>
            {c.status === 'disconnected' && (
              <Button size="sm" disabled={connect.isPending} onClick={() => connect.mutate(c.provider)}>{t('연결하기')}</Button>
            )}
            {c.status === 'connected' && (
              <Button size="sm" variant="outline" disabled={connect.isPending} onClick={() => connect.mutate(c.provider)}>{t('다시 연결')}</Button>
            )}
          </li>
        )
      })}
    </ul>
    <div className="flex justify-end">
      <Button size="sm" variant="ghost" disabled={q.isFetching} onClick={() => void q.refetch()}>
        <RefreshCw className={cn('size-3.5', q.isFetching && 'animate-spin')} /> {t('상태 새로고침')}
      </Button>
    </div>
    </div>
  )
}
