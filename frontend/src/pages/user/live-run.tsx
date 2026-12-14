import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useParams } from 'react-router'
import { api } from '@/api/client'
import { PageHeader, Panel, QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { errorMessage } from '@/lib/utils'

export default function LiveRunPage() {
  const agentId = Number(useParams().sessionId)
  const agent = useQuery({ queryKey: ['agent', agentId], queryFn: () => api.agents.get(agentId), enabled: agentId > 0 })
  if (!agentId) return <PageHeader title="작업 채팅"><Button asChild><Link to="/agents">에이전트 선택</Link></Button></PageHeader>
  if (!agent.data) return <QueryStatus query={agent} kind="page" />
  return <RunForm key={agentId} id={agentId} name={agent.data.name} published={!!agent.data.latest_version_no} />
}

function RunForm({ id, name, published }: { id: number; name: string; published: boolean }) {
  const [message, setMessage] = useState('')
  const run = useMutation({ mutationFn: () => api.agents.run(id, message.trim()) })
  return <div className="mx-auto max-w-4xl">
    <PageHeader title={name}><Button variant="outline" asChild><Link to="/agents">목록</Link></Button></PageHeader>
    <Panel className="mx-8 space-y-4">
      <form className="space-y-3" onSubmit={(event) => { event.preventDefault(); run.mutate() }}>
        <Label htmlFor="run-message">요청</Label>
        <Textarea id="run-message" rows={4} value={message} onChange={(event) => setMessage(event.target.value)} required />
        <Button disabled={!published || !message.trim() || run.isPending}>{run.isPending ? '실행 중…' : '실행'}</Button>
      </form>
      {!published && <p className="text-sm text-muted-foreground">배포된 버전이 필요합니다.</p>}
      {run.isError && <p role="alert" className="text-sm text-destructive">{errorMessage(run.error)}</p>}
      {run.data?.reply && <p className="whitespace-pre-wrap rounded-lg bg-muted p-4">{run.data.reply}</p>}
      {run.data?.status === 'waiting' && <p className="text-sm">도구 승인 대기 · {run.data.approval_ids.join(', ')}</p>}
    </Panel>
  </div>
}
