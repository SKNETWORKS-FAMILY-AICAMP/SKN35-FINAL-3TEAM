// 워크플로 목록. 새로 만들기는 만들기 시작 화면(/new?pick=workflow)으로.
import { useQuery } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { Link } from 'react-router'
import { api } from '@/api/client'
import { useCan } from '@/api/hooks'
import { PageHeader, QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { formatTime } from '@/lib/utils'

export default function WorkflowsPage() {
  const q = useQuery({ queryKey: ['workflows'], queryFn: api.workflows.list })
  const { can } = useCan()
  const data = q.data ?? []
  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader title="워크플로" description="게시한 에이전트를 버전 고정으로 순서대로 잇고, 사람 확인·값에 따라 나누기를 넣어요.">
        {can('new.workflow') && <Button size="lg" asChild><Link to="/new?pick=workflow"><Plus /> 새로 만들기</Link></Button>}
      </PageHeader>
      <QueryStatus query={q} kind="cards" className="mx-8" />
      <div className="grid grid-cols-[repeat(auto-fill,minmax(280px,1fr))] gap-3 px-8 pb-8">
        {data.map((w) => (
          <Link key={w.id} to={`/workflows/${w.id}`} className="rounded-xl border bg-card p-4 transition hover:border-input hover:shadow-md">
            <div className="text-[15px] font-bold">{w.name}</div>
            <div className="mt-3 text-xs text-muted-foreground">
              {w.latest_release_no ? `게시본 r${w.latest_release_no}` : '게시 전'} · {formatTime(w.updated_at)}
            </div>
          </Link>
        ))}
        {q.isSuccess && !data.length && <p className="col-span-full rounded-xl border bg-card py-12 text-center text-muted-foreground">없어요.</p>}
      </div>
    </div>
  )
}
