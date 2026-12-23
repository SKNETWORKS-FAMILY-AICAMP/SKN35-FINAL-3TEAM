// 연결된 계정: 에이전트가 쓰는 사내 메일·드라이브 계정의 상태를 보고 연결한다.
import { CheckCircle2, CircleAlert, HardDrive, Mail, RefreshCw } from 'lucide-react'
import type { ConnectionProvider } from '@/api/me'
import { PageHeader, Panel, QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { isUsable, PROVIDER_NAME, STATUS_TEXT, useConnect, useConnections } from '@/features/connections/connection'
import { useT } from '@/lib/i18n'
import { cn } from '@/lib/utils'

const ICON: Record<ConnectionProvider, typeof Mail> = { gmail: Mail, drive: HardDrive }

export default function ConnectionsPage() {
  const t = useT()
  return (
    <div className="mx-auto max-w-4xl pb-14">
      <PageHeader title={t('연결된 계정')} description={t('에이전트가 메일·드라이브 도구를 쓸 때 이 계정으로 읽고 써요.')} />
      <div className="px-8"><Panel className="p-5"><ConnectionList /></Panel></div>
    </div>
  )
}

// 계정마다 상태와 연결 단추
function ConnectionList() {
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
