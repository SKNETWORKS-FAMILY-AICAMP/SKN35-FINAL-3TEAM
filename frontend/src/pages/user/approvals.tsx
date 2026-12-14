// 승인 대기함: 내가 결정할 것 / 내가 요청한 것
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { api } from '@/api/client'
import type { ApprovalBox } from '@/api/types'
import { PageHeader, QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { ApprovalCard } from '@/features/approvals/approval-card'

export default function ApprovalsPage() {
  const [box, setBox] = useState<ApprovalBox>('to_decide')
  const [status, setStatus] = useState<'pending' | 'done'>('pending')
  const q = useQuery({ queryKey: ['approvals', box, status], queryFn: () => api.approvals.list(box, status) })
  const data = q.data ?? []

  return (
    <div>
      <PageHeader title="승인 대기함" description="도구 실행과 워크플로의 사람 승인 노드가 여기 모여요. 승인자가 정해지지 않은 건은 요청한 본인이 결정해요." />
      <div className="flex items-center justify-between px-8">
        <Tabs value={box} onValueChange={(v) => setBox(v as ApprovalBox)}>
          <TabsList variant="line">
            <TabsTrigger value="to_decide">내가 결정할</TabsTrigger>
            <TabsTrigger value="requested">내가 요청한</TabsTrigger>
          </TabsList>
        </Tabs>
        <div className="flex gap-1">
          <Button size="sm" variant={status === 'pending' ? 'secondary' : 'ghost'} onClick={() => setStatus('pending')}>대기</Button>
          <Button size="sm" variant={status === 'done' ? 'secondary' : 'ghost'} onClick={() => setStatus('done')}>처리됨</Button>
        </div>
      </div>
      <div className="grid gap-3 px-8 py-4 xl:grid-cols-2">
        <QueryStatus query={q} className="xl:col-span-2" />
        {q.isSuccess && !data.length && <p className="rounded-xl border bg-card py-12 text-center text-muted-foreground xl:col-span-2">없어요.</p>}
        {data.map((a) => <ApprovalCard key={a.id} approval={a} />)}
      </div>
    </div>
  )
}
