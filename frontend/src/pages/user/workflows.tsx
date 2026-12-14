// 워크플로 목록. 새로 만들기는 빈 워크플로를 바로 만들어 캔버스 편집기로 간다.
import { useQuery } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { Link } from 'react-router'
import { api } from '@/api/client'
import { useCan } from '@/api/hooks'
import { PageHeader, QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { useNewWorkflow } from '@/features/workflow/use-new-workflow'
import { formatTime } from '@/lib/utils'

export default function WorkflowsPage() {
  const q = useQuery({ queryKey: ['workflows'], queryFn: api.workflows.list })
  const { can } = useCan()
  const newWorkflow = useNewWorkflow()
  const data = q.data ?? []
  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader title="워크플로" description="배포한 에이전트를 버전 고정으로 순서대로 잇고, 사람 승인·조건 분기를 넣어요.">
        {can('new.workflow') && <Button size="lg" disabled={newWorkflow.isPending} onClick={() => newWorkflow.mutate()}><Plus /> 새로 만들기</Button>}
      </PageHeader>
      <QueryStatus query={q} kind="cards" className="mx-8" />
      <div className="grid grid-cols-[repeat(auto-fill,minmax(280px,1fr))] gap-3 px-8 pb-8">
        {data.map((w) => (
          <Link key={w.id} to={`/workflows/${w.id}`} className="rounded-xl border bg-card p-4 transition hover:border-input hover:shadow-md">
            <div className="text-[15px] font-bold">{w.name}</div>
            <div className="mt-3 text-xs text-muted-foreground">
              {w.latest_release_no ? `배포 v${w.latest_release_no}` : '배포 전'} · {formatTime(w.updated_at)}
            </div>
          </Link>
        ))}
        {q.isSuccess && !data.length && <p className="col-span-full rounded-xl border bg-card py-12 text-center text-muted-foreground">없어요.</p>}
      </div>
    </div>
  )
}
