// 관리자: 에이전트 공유 요청 (agent_share_request). 승인하면 에이전트 공개 범위가 요청한 범위로 바뀐다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { toast } from 'sonner'
import { api } from '@/api/client'
import type { ShareRequest } from '@/api/types'
import { PageHeader, QueryStatus } from '@/components/layout'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { cn, errorMessage, formatTime, SCOPE } from '@/lib/utils'

export default function SharesPage() {
  const qc = useQueryClient()
  const [status, setStatus] = useState<'pending' | 'done'>('pending')
  const [deciding, setDeciding] = useState<{ req: ShareRequest; outcome: 'approved' | 'rejected' } | null>(null)
  const [comment, setComment] = useState('')
  const q = useQuery({ queryKey: ['share-requests', status], queryFn: () => api.admin.shareRequests(status) })
  const data = q.data ?? []

  const decide = useMutation({
    mutationFn: () => api.admin.decideShare(deciding!.req.id, { outcome: deciding!.outcome, comment: comment || undefined }),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ['share-requests'] })
      qc.invalidateQueries({ queryKey: ['agents'] })
      setDeciding(null)
      setComment('')
      toast.success(r.status === 'pending' ? '1차 승인했습니다. 관리자 최종 승인 대기 중입니다.'
        : r.status === 'approved' ? `${r.agent.name} 을(를) ${SCOPE[r.requested_scope]}에 공유했어요.` : '거절했어요.')
    },
    onError: (e) => toast.error(errorMessage(e)),
  })

  return (
    <div>
      <PageHeader title="공유 요청" description="개인 에이전트를 부서나 전사에 공유해 달라는 요청이에요." />
      <Tabs value={status} onValueChange={(v) => setStatus(v as 'pending' | 'done')} className="px-8">
        <TabsList variant="line">
          <TabsTrigger value="pending">대기</TabsTrigger>
          <TabsTrigger value="done">처리됨</TabsTrigger>
        </TabsList>
      </Tabs>
      <div className="px-8 pb-8">
        <QueryStatus query={q} className="mb-3" />
        <div className={cn('overflow-hidden rounded-xl border bg-card', !q.data && 'hidden')}>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>에이전트</TableHead><TableHead>요청자</TableHead><TableHead>범위</TableHead><TableHead>사유</TableHead>
              <TableHead>요청</TableHead><TableHead>{status === 'pending' ? '' : '결과'}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.map((r) => (
              <TableRow key={r.id}>
                <TableCell className="font-medium">{r.agent.name} <span className="text-xs text-muted-foreground">v{r.agent.latest_version_no}</span></TableCell>
                <TableCell>{r.requester.name}<div className="text-xs text-muted-foreground">{r.requester.dept_name}</div></TableCell>
                <TableCell><Badge variant="outline">{SCOPE[r.requested_scope]}</Badge></TableCell>
                <TableCell className="max-w-72 whitespace-normal text-sm">{r.comment ?? '-'}</TableCell>
                <TableCell>{formatTime(r.requested_at)}</TableCell>
                <TableCell className="text-right">
                  {r.status === 'pending' && r.can_decide === false ? (
                    <span className="text-sm text-muted-foreground">{r.stage === 'admin' ? '관리자 승인 대기' : '팀장 승인 대기'}</span>
                  ) : r.status === 'pending' ? (
                    <>
                      <Button size="sm" onClick={() => setDeciding({ req: r, outcome: 'approved' })}>승인</Button>{' '}
                      <Button size="sm" variant="outline" onClick={() => setDeciding({ req: r, outcome: 'rejected' })}>거절</Button>
                    </>
                  ) : (
                    <div className="text-left text-sm">
                      <Badge variant={r.status === 'approved' ? 'default' : 'destructive'}>{r.status === 'approved' ? '승인' : '거절'}</Badge>
                      <div className="text-xs text-muted-foreground">{r.decided_by?.name} · {formatTime(r.decided_at)}</div>
                      {r.decision_comment && <div className="text-xs">{r.decision_comment}</div>}
                    </div>
                  )}
                </TableCell>
              </TableRow>
            ))}
            {q.isSuccess && !data.length && <TableRow><TableCell colSpan={6} className="py-8 text-center text-muted-foreground">없어요.</TableCell></TableRow>}
          </TableBody>
        </Table>
        </div>
      </div>

      <Dialog open={!!deciding} onOpenChange={(o) => !o && setDeciding(null)}>
        <DialogContent>
          {deciding && (
            <>
              <DialogHeader>
                <DialogTitle>{deciding.req.agent.name} 공유를 {deciding.outcome === 'approved' ? '승인' : '거절'}할까요?</DialogTitle>
                <DialogDescription>
                  {deciding.outcome === 'approved' ? `${SCOPE[deciding.req.requested_scope]} 사용자가 이 에이전트의 게시 버전을 쓸 수 있게 돼요.` : '요청자에게 사유가 전달돼요.'}
                </DialogDescription>
              </DialogHeader>
              <Textarea placeholder="메모 (선택)" value={comment} onChange={(e) => setComment(e.target.value)} />
              <DialogFooter>
                <Button variant={deciding.outcome === 'approved' ? 'default' : 'destructive'} disabled={decide.isPending} onClick={() => decide.mutate()}>
                  {deciding.outcome === 'approved' ? '승인' : '거절'}
                </Button>
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>
    </div>
  )
}
