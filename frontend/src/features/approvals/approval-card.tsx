// 승인 카드: 채팅 안 도구 승인과 승인 대기함이 같이 쓴다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCatalog, useMe } from '@/api/hooks'
import type { Approval, ApprovalOutcome, ApprovalStatus } from '@/api/types'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Textarea } from '@/components/ui/textarea'
import { errorMessage, formatTime } from '@/lib/utils'

const STATUS: Record<ApprovalStatus, { label: string; variant: 'secondary' | 'outline' | 'destructive' | 'default' }> = {
  pending: { label: '대기', variant: 'secondary' },
  approved: { label: '승인됨', variant: 'default' },
  rejected: { label: '거절됨', variant: 'destructive' },
  timeout: { label: '시간 초과', variant: 'outline' },
}

const SOURCE = { chat: '채팅', test: '테스트 채팅', workflow: '워크플로' }
const ARG_MAX = 300 // 값이 길면 이만큼만 보이고 '전체 보기'로 편다

function showValue(value: unknown) {
  if (typeof value === 'string') return value
  if (Array.isArray(value) && value.every((v) => typeof v !== 'object')) return value.join(', ')
  return JSON.stringify(value, null, 2)
}

// 도구 인자: 항목 이름 · 값 (기존 화면의 ArgList). 긴 값은 접어 둔다.
function ArgList({ args }: { args: Record<string, unknown> }) {
  const [open, setOpen] = useState<string[]>([])
  const entries = Object.entries(args)
  if (!entries.length) return null
  return (
    <dl className="grid grid-cols-[minmax(72px,auto)_minmax(0,1fr)] gap-x-4 gap-y-1.5 rounded-lg bg-muted/60 px-3 py-2.5 text-[13px]">
      {entries.map(([key, value]) => {
        const text = showValue(value)
        const long = text.length > ARG_MAX && !open.includes(key)
        return (
          <div key={key} className="contents">
            <dt className="font-mono text-xs leading-5 text-muted-foreground">{key}</dt>
            <dd className="min-w-0 whitespace-pre-wrap [overflow-wrap:anywhere]">
              {long ? `${text.slice(0, ARG_MAX)}…` : text}
              {long && <button type="button" className="ml-1 text-xs font-semibold text-accent-foreground hover:underline" onClick={() => setOpen([...open, key])}>전체 보기</button>}
            </dd>
          </div>
        )
      })}
    </dl>
  )
}

export function ApprovalCard({ approval: initial, compact }: { approval: Approval; compact?: boolean }) {
  const [approval, setApproval] = useState(initial) // 결정하면 바로 바꿔 보여 준다
  const me = useMe().data
  const tools = useCatalog().data?.tools
  const qc = useQueryClient()
  const [rejecting, setRejecting] = useState(false)
  const [comment, setComment] = useState('')
  const decider = approval.approver ?? approval.requester
  const canDecide = approval.status === 'pending' && me?.id === decider.id

  const decide = useMutation({
    mutationFn: (outcome: ApprovalOutcome) => api.approvals.decide(approval.id, { outcome, comment: comment || undefined }),
    onSuccess: ({ approval: a, resumed }) => {
      setApproval(a)
      qc.setQueryData(['approval', a.id], a)
      qc.invalidateQueries({ queryKey: ['approvals'] })
      setRejecting(false)
      toast.success(`${a.status === 'approved' ? '승인' : '거절'}했어요.${resumed ? ' 실행을 이어 가요.' : ''}`)
    },
    onError: (e) => toast.error(errorMessage(e)),
  })

  const status = STATUS[approval.status]
  return (
    <Card size={compact ? 'sm' : undefined} className={compact ? 'border-warning/40 bg-warning/5' : undefined}>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          {approval.title}
          <Badge variant={status.variant}>{status.label}</Badge>
        </CardTitle>
        <CardDescription>
          {SOURCE[approval.source.type]} · {approval.source.name} · 요청 {approval.requester.name} · {formatTime(approval.created_at)}
          {' · '}결정할 사람 {decider.name}{approval.approver ? '' : ' (요청자 본인)'}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-2 text-sm">
        {approval.reason && <p className="text-muted-foreground">{approval.reason}</p>}
        {approval.tool_name && <p className="text-[13px]">도구: <b>{tools?.find((t) => t.id === approval.tool_name)?.display_name ?? approval.tool_name}</b> <code className="text-xs text-muted-foreground">{approval.tool_name}</code></p>}
        <ArgList args={approval.payload} />
        {approval.decided_by && (
          <p className="text-muted-foreground">{approval.decided_by.name} 님이 {formatTime(approval.decided_at)}에 결정</p>
        )}
      </CardContent>
      {canDecide && (
        <CardFooter className="gap-2">
          <Button onClick={() => decide.mutate('approved')} disabled={decide.isPending}>승인</Button>
          <Button variant="outline" onClick={() => setRejecting(true)} disabled={decide.isPending}>거절</Button>
        </CardFooter>
      )}
      {approval.status === 'pending' && !canDecide && (
        <CardFooter className="text-sm text-muted-foreground">{decider.name} 님의 결정을 기다리고 있어요.</CardFooter>
      )}

      <Dialog open={rejecting} onOpenChange={setRejecting}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>이 요청을 거절할까요?</DialogTitle>
            <DialogDescription>요청자에게 사유가 전달되고, 이 작업은 실행되지 않아요.</DialogDescription>
          </DialogHeader>
          <Textarea placeholder="거절 사유 (선택)" value={comment} onChange={(e) => setComment(e.target.value)} />
          <DialogFooter>
            <Button variant="outline" onClick={() => setRejecting(false)}>취소</Button>
            <Button variant="destructive" onClick={() => decide.mutate('rejected')} disabled={decide.isPending}>거절하기</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Card>
  )
}

// 대화 기록처럼 id 만 있을 때
export function ApprovalCardById({ id, compact }: { id: number; compact?: boolean }) {
  const { data } = useQuery({ queryKey: ['approval', id], queryFn: () => api.approvals.get(id) })
  return data ? <ApprovalCard approval={data} compact={compact} /> : null
}
