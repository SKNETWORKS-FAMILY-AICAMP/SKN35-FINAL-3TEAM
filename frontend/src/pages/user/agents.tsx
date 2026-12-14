// 에이전트 목록: 내가 만든 것 / 쓸 수 있는 것. 새로 만들기는 만들기 시작 화면(/new)으로.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { Link, useNavigate } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCan } from '@/api/hooks'
import type { AgentScope } from '@/api/types'
import { config } from '@/config'
import { PageHeader, QueryStatus } from '@/components/layout'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { errorMessage, formatTime, SCOPE } from '@/lib/utils'

function AgentCards({ view }: { view: 'mine' | 'usable' | AgentScope }) {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const { can } = useCan()
  const mock = useQuery({ queryKey: ['agents', view], queryFn: () => api.agents.list(view === 'mine' ? 'mine' : 'usable'),
    enabled: config.useMock })
  const live = useQuery({ queryKey: ['agents', 'home'], queryFn: api.agents.home, enabled: !config.useMock })
  const q = config.useMock ? mock : live
  const data = config.useMock ? mock.data ?? [] : live.data?.[view as AgentScope] ?? []
  const startChat = useMutation({
    mutationFn: (a: { id: number }) => api.chat.create({ agent_id: a.id }),
    onSuccess: (s) => {
      qc.invalidateQueries({ queryKey: ['chat-sessions'] })
      navigate(`/chat/${s.id}`)
    },
    onError: (e) => toast.error(errorMessage(e)),
  })

  if (q.isPending || q.isError) return <QueryStatus query={q} kind="cards" />
  if (!data.length) return <p className="rounded-xl border bg-card py-12 text-center text-muted-foreground">없어요.</p>
  return (
    <div className="grid grid-cols-[repeat(auto-fill,minmax(280px,1fr))] gap-3">
      {data.map((a) => (
        <div key={a.id} className="flex flex-col rounded-xl border bg-card p-4 transition hover:border-input hover:shadow-md">
          <div className="flex items-start gap-2">
            <div className="min-w-0 flex-1">
              <div className="truncate text-[15px] font-bold">{a.name}</div>
              <div className="mt-1 line-clamp-2 min-h-10 text-[13px] text-muted-foreground">{a.description}</div>
            </div>
            <Badge variant="outline">{SCOPE[a.scope]}</Badge>
          </div>
          <div className="mt-3 text-xs text-muted-foreground">
            {a.latest_version_no ? `배포 v${a.latest_version_no}` : '배포 전'} · {'owner' in a ? a.owner.name : a.creator_name} · {formatTime(a.updated_at)}
          </div>
          <div className="mt-4 flex gap-2">
            {view === 'mine' && can('agents.edit') && <Button variant="secondary" className="flex-1" asChild><Link to={`/agents/${a.id}`}>편집</Link></Button>}
            {!config.useMock && <Button variant="secondary" className="flex-1" asChild>
              <Link to={`/agents/${a.id}`}>{view === 'personal' ? '편집' : '상세'}</Link>
            </Button>}
            {can('agents.run') && <Button className="flex-1" disabled={!a.latest_version_no || startChat.isPending}
              onClick={() => config.useMock ? startChat.mutate(a) : navigate(`/chat/${a.id}`)}>대화하기</Button>}
          </div>
        </div>
      ))}
    </div>
  )
}

export default function AgentsPage() {
  const { can } = useCan()
  const tabs = config.useMock
    ? [{ id: 'mine', title: '내가 만든' }, { id: 'usable', title: '쓸 수 있는' }] as const
    : [{ id: 'personal', title: '내 에이전트' }, { id: 'dept', title: '부서 공유' }, { id: 'company', title: '전사 공유' }] as const
  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader title="에이전트" description="시스템 프롬프트·모델·도구·서브에이전트를 골라 나만의 에이전트를 만들어요.">
        {can('new') && <Button size="lg" asChild><Link to="/new"><Plus /> 새로 만들기</Link></Button>}
      </PageHeader>
      <Tabs defaultValue={tabs[0].id} className="px-8 pb-8">
        <TabsList variant="line">
          {tabs.map((tab) => <TabsTrigger key={tab.id} value={tab.id}>{tab.title}</TabsTrigger>)}
        </TabsList>
        {tabs.map((tab) => <TabsContent key={tab.id} value={tab.id} className="mt-3"><AgentCards view={tab.id} /></TabsContent>)}
      </Tabs>
    </div>
  )
}
