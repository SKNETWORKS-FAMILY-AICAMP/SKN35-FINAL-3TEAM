// 워크플로 목록 (피그마 시안 U08: 검색·상태 거르기 + 표). 새로 만들기는 빈 워크플로를 바로 만들어 캔버스 편집기로 간다.
// 목록 API(GET /api/workflows)는 상태·단계 수·트리거·마지막 실행·소유자도 주고, 실행 통계는 GET /api/workflows/stats 에 있다 (아직 화면에 안 그림).
import { useQuery } from '@tanstack/react-query'
import { Plus, Search, Workflow } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import { api } from '@/api/client'
import { useCan } from '@/api/hooks'
import { PageHeader, QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { useNewWorkflow } from '@/features/workflow/use-new-workflow'
import { cn, formatTime } from '@/lib/utils'

type StatusFilter = 'all' | 'released' | 'draft'
const STATUS_LABEL: Record<StatusFilter, string> = { all: '상태: 전체', released: '배포됨', draft: '초안' }

export default function WorkflowsPage() {
  const q = useQuery({ queryKey: ['workflows'], queryFn: api.workflows.list })
  const { can } = useCan()
  const newWorkflow = useNewWorkflow()
  const [text, setText] = useState('')
  const [status, setStatus] = useState<StatusFilter>('all')
  const all = q.data ?? []
  const word = text.trim()
  const rows = all.filter((w) =>
    (!word || w.name.includes(word))
    && (status === 'all' || (status === 'released') === !!w.latest_release_no))

  return (
    <div className="mx-auto max-w-[1200px] pb-10">
      <PageHeader title="워크플로" description="여러 에이전트·도구를 순서대로 엮어 정해진 때에 자동으로 실행해요">
        {can('new.workflow') && <Button disabled={newWorkflow.isPending} onClick={() => newWorkflow.mutate()}><Plus /> 새 워크플로</Button>}
      </PageHeader>

      <div className="flex flex-wrap items-center gap-2 px-8 pb-4">
        <div className="relative w-full max-w-[300px]">
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <input value={text} onChange={(e) => setText(e.target.value)} placeholder="워크플로 검색" aria-label="워크플로 검색"
            className="h-9 w-full rounded-lg border bg-surface-2 pr-3 pl-9 text-[13px] outline-none placeholder:text-muted-foreground focus:border-ring" />
        </div>
        <Select value={status} onValueChange={(v) => setStatus(v as StatusFilter)}>
          <SelectTrigger className="h-9 w-auto min-w-28 bg-card text-[13px]" aria-label="상태로 거르기"><SelectValue /></SelectTrigger>
          <SelectContent>
            {(Object.keys(STATUS_LABEL) as StatusFilter[]).map((k) => <SelectItem key={k} value={k}>{STATUS_LABEL[k]}</SelectItem>)}
          </SelectContent>
        </Select>
      </div>

      <div className="px-8">
        <QueryStatus query={q} />
        {q.isSuccess && (
          <div className="overflow-hidden rounded-xl border bg-card">
            <table className="w-full text-[13px]">
              <thead className="border-b bg-surface-2 text-xs text-muted-foreground">
                <tr>
                  <th className="px-[18px] py-3 text-left font-normal">이름</th>
                  <th className="w-36 px-4 py-3 text-left font-normal">상태</th>
                  <th className="w-44 px-4 py-3 text-left font-normal">수정</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((w) => (
                  <tr key={w.id} className="border-b last:border-b-0 hover:bg-surface-2/60">
                    <td className="px-[18px] py-3">
                      <Link to={`/workflows/${w.id}`} className="flex items-center gap-3">
                        <span aria-hidden className="grid size-8 shrink-0 place-items-center rounded-lg bg-tile-violet text-white"><Workflow className="size-4" /></span>
                        <span className="truncate text-sm font-medium text-foreground">{w.name}</span>
                      </Link>
                    </td>
                    <td className="px-4 py-3"><StatusPill release={w.latest_release_no} /></td>
                    <td className="px-4 py-3 text-strong">{formatTime(w.updated_at)}</td>
                  </tr>
                ))}
                {!rows.length && (
                  <tr><td colSpan={3} className="py-12 text-center text-muted-foreground">{all.length ? '맞는 워크플로가 없어요.' : '아직 워크플로가 없어요.'}</td></tr>
                )}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}

function StatusPill({ release }: { release: number | null }) {
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border bg-surface-2 px-2.5 py-0.5 text-xs font-medium">
      <i aria-hidden className={cn('size-1.5 rounded-full', release ? 'bg-success' : 'bg-muted-foreground')} />
      {release ? `배포됨 v${release}` : '초안'}
    </span>
  )
}
