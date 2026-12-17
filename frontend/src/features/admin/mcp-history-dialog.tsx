// MCP 서버 연결 확인 기록 (GET /api/admin/mcp-servers/:id/history, 최신 순 최대 50개).
// 기록은 서버가 연결·다시 연결할 때마다 mcp_probe 표에 한 줄씩 남긴다.
import { useQuery } from '@tanstack/react-query'
import { adminExtra } from '@/api/admin-extra'
import { QueryStatus } from '@/components/layout'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useT } from '@/lib/i18n'
import { cn, formatTime } from '@/lib/utils'

const LABEL: Record<string, string> = { connected: '연결됨', unreachable: '연결 안 됨', unconfigured: '설정 없음', error: '오류', disabled: '꺼짐' }
const TONE: Record<string, string> = {
  connected: 'bg-success/10 text-success',
  unreachable: 'bg-warning/10 text-warning',
  unconfigured: 'bg-destructive/10 text-destructive',
  error: 'bg-destructive/10 text-destructive',
}

export function McpHistoryDialog({ server, onClose }: { server: { id: string; label: string }; onClose: () => void }) {
  const t = useT()
  const q = useQuery({ queryKey: ['admin-mcp-history', server.id], queryFn: () => adminExtra.mcpHistory(server.id) })
  const rows = q.data ?? []
  const ok = rows.filter((r) => r.status === 'connected')
  const avg = ok.filter((r) => r.latency_ms != null)
  const avgMs = avg.length ? Math.round(avg.reduce((n, r) => n + (r.latency_ms ?? 0), 0) / avg.length) : null

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{t('{label} 연결 기록', { label: server.label })}</DialogTitle>
          <DialogDescription>
            {rows.length ? `${t('최근 {total}번 중 {ok}번 연결됐어요', { total: rows.length, ok: ok.length })}${avgMs != null ? ` · ${t('평균 응답 {ms}ms', { ms: avgMs })}` : ''}.` : t('연결을 확인할 때마다 한 줄씩 남아요.')}
          </DialogDescription>
        </DialogHeader>
        <QueryStatus query={q} kind="rows" />
        {q.isSuccess && (
          <div className="max-h-[60vh] overflow-y-auto rounded-xl border">
            <Table>
              <TableHeader className="sticky top-0 bg-surface-2 [&_th]:h-9 [&_th]:text-xs [&_th]:font-normal [&_th]:text-muted-foreground">
                <TableRow><TableHead className="pl-4">{t('확인 시각')}</TableHead><TableHead>{t('상태')}</TableHead><TableHead className="pr-4 text-right">{t('응답')}</TableHead></TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((r) => (
                  <TableRow key={r.id}>
                    <TableCell className="pl-4 text-sm tabular-nums">{formatTime(r.checked_at)}</TableCell>
                    <TableCell>
                      <span className={cn('inline-flex h-6 items-center gap-1.5 rounded-full px-2.5 text-xs font-medium', TONE[r.status] ?? 'border bg-surface-2 text-muted-foreground')}>
                        <i aria-hidden className="size-1.5 rounded-full bg-current" />{LABEL[r.status] ? t(LABEL[r.status]) : r.status}
                      </span>
                    </TableCell>
                    <TableCell className="pr-4 text-right text-sm text-muted-foreground tabular-nums">{r.latency_ms != null ? `${r.latency_ms}ms` : '-'}</TableCell>
                  </TableRow>
                ))}
                {!rows.length && <TableRow><TableCell colSpan={3} className="py-8 text-center text-muted-foreground">{t('아직 기록이 없어요.')}</TableCell></TableRow>}
              </TableBody>
            </Table>
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}
