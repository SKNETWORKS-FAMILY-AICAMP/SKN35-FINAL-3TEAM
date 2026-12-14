// 관리자: 감사 로그 (audit_log). 추가만 되는 기록이라 보기만 한다.
import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { api } from '@/api/client'
import { useCatalog } from '@/api/hooks'
import type { AuditLog, AuditLogQuery } from '@/api/types'
import { PageHeader, QueryStatus } from '@/components/layout'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { APPROVAL_STATUS, cn, DECISION, formatTime } from '@/lib/utils'

const PAGE_SIZE = 20
const ALL = 'all'

export default function AuditPage() {
  const tools = useCatalog().data?.tools ?? []
  const users = useQuery({ queryKey: ['users', ''], queryFn: () => api.users('') }).data ?? []
  const [filter, setFilter] = useState<AuditLogQuery>({})
  const [open, setOpen] = useState<AuditLog | null>(null)
  const set = (k: keyof AuditLogQuery, v: string) => setFilter((f) => ({ ...f, [k]: v === ALL || v === '' ? undefined : k === 'user_id' ? Number(v) : v }))

  const q = useInfiniteQuery({
    queryKey: ['audit', filter],
    queryFn: ({ pageParam }) => api.admin.auditLogs({ ...filter, cursor: pageParam, limit: PAGE_SIZE }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  })
  const rows = q.data?.pages.flatMap((p) => p.items) ?? []

  return (
    <div>
      <PageHeader title="감사 로그" description="도구 호출마다 누가, 어떤 규칙으로, 어떻게 판정됐는지 남아요. 긴 인자와 개인정보는 가려서 저장돼요." />
      <div className="flex flex-wrap gap-2 px-8 pb-4">
        <Select value={filter.user_id ? String(filter.user_id) : ALL} onValueChange={(v) => set('user_id', v)}>
          <SelectTrigger className="w-40"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>모든 사용자</SelectItem>
            {users.map((u) => <SelectItem key={u.id} value={String(u.id)}>{u.name}</SelectItem>)}
          </SelectContent>
        </Select>
        <Select value={filter.tool_name ?? ALL} onValueChange={(v) => set('tool_name', v)}>
          <SelectTrigger className="w-48"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>모든 도구</SelectItem>
            {tools.map((t) => <SelectItem key={t.id} value={t.id}>{t.display_name}</SelectItem>)}
          </SelectContent>
        </Select>
        <Select value={filter.decision ?? ALL} onValueChange={(v) => set('decision', v)}>
          <SelectTrigger className="w-32"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>모든 판정</SelectItem>
            <SelectItem value="allow">allow</SelectItem>
            <SelectItem value="ask">ask</SelectItem>
            <SelectItem value="deny">deny</SelectItem>
          </SelectContent>
        </Select>
        <Input type="date" className="w-40" value={filter.from ?? ''} onChange={(e) => set('from', e.target.value)} />
        <Input type="date" className="w-40" value={filter.to ?? ''} onChange={(e) => set('to', e.target.value)} />
      </div>
      <div className="px-8 pb-8">
        <QueryStatus query={q} className="mb-3" />
        <div className={cn('overflow-hidden rounded-xl border bg-card', !q.data && 'hidden')}>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>시각</TableHead><TableHead>사용자</TableHead><TableHead>에이전트</TableHead><TableHead>도구</TableHead>
              <TableHead>판정</TableHead><TableHead>규칙</TableHead><TableHead>승인</TableHead><TableHead>실행</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((l) => (
              <TableRow key={l.id} className="cursor-pointer" onClick={() => setOpen(l)}>
                <TableCell>{formatTime(l.ts)}</TableCell>
                <TableCell>{l.user.name}</TableCell>
                <TableCell>{l.agent_name ?? '-'}</TableCell>
                <TableCell><code>{l.tool_name}</code></TableCell>
                <TableCell>{l.decision && <Badge variant={DECISION[l.decision].variant}>{DECISION[l.decision].label}</Badge>}</TableCell>
                <TableCell className="text-xs">{l.rule_id ?? '기본'}</TableCell>
                <TableCell>{l.approval ? (APPROVAL_STATUS[l.approval] ?? l.approval) : '-'}</TableCell>
                <TableCell>{l.executed ? (l.tool_ok === false ? '실패' : '됨') : '안 됨'}</TableCell>
              </TableRow>
            ))}
            {q.isSuccess && !rows.length && <TableRow><TableCell colSpan={8} className="py-8 text-center text-muted-foreground">조건에 맞는 기록이 없어요.</TableCell></TableRow>}
          </TableBody>
        </Table>
        </div>
        {q.hasNextPage && (
          <div className="pt-4 text-center">
            <Button variant="outline" onClick={() => q.fetchNextPage()} disabled={q.isFetchingNextPage}>더 보기</Button>
          </div>
        )}
      </div>

      <Sheet open={!!open} onOpenChange={(o) => !o && setOpen(null)}>
        <SheetContent className="data-[side=right]:sm:max-w-lg">
          {open && (
            <>
              <SheetHeader>
                <SheetTitle>#{open.id} {open.tool_name}</SheetTitle>
                <SheetDescription>{formatTime(open.ts)} · {open.user.name} · {open.event_type}</SheetDescription>
              </SheetHeader>
              <div className="space-y-3 overflow-auto px-4 pb-4 text-sm">
                {open.reason && <p>{open.reason}</p>}
                {(['arguments', 'context'] as const).map((k) => (
                  <div key={k}>
                    <div className="mb-1 text-xs text-muted-foreground">{k}</div>
                    <pre className="overflow-auto rounded-md bg-muted p-2 text-xs">{JSON.stringify(open[k], null, 2)}</pre>
                  </div>
                ))}
                <div className="text-xs text-muted-foreground">세션 {open.session_id ?? '-'} · 실행 {open.run_id ?? '-'}</div>
              </div>
            </>
          )}
        </SheetContent>
      </Sheet>
    </div>
  )
}
