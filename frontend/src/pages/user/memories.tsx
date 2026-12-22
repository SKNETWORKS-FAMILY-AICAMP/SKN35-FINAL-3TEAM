// 내 기억: '사용자 기억'을 켠 에이전트가 대화 중에 적어 둔 메모를 보고 고치고 지운다.
// 공통 메모는 켠 에이전트 모두가, 에이전트 메모는 그 에이전트만 읽는다. 개인정보가 들어가면 저장되지 않는다 (서버가 422).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Brain, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { api } from '@/api/client'
import type { UserMemory } from '@/api/types'
import { PageHeader, Panel, QueryStatus } from '@/components/layout'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { ConnectionList } from '@/features/connections/connections'
import { Textarea } from '@/components/ui/textarea'
import { useT } from '@/lib/i18n'
import { errorMessage, formatTime } from '@/lib/utils'

export default function MemoriesPage() {
  const t = useT()
  const q = useQuery({ queryKey: ['memories'], queryFn: api.memories.list })
  const common = q.data?.find((m) => !m.agent) ?? null
  const agents = q.data?.filter((m) => m.agent) ?? []
  return (
    <div className="mx-auto max-w-4xl pb-14">
      <PageHeader title={t('내 기억')}
        description={t("빌더에서 '사용자 기억'을 켠 에이전트가 대화하면서 적어 둔 메모예요. 다음 대화부터 참고해요. 개인정보는 저장되지 않아요.")} />
      <div className="grid gap-4 px-8">
        {q.data ? <>
          <MemoryCard key={`common-${common?.id}`} title={t('공통 메모')} hint={t('켠 에이전트 모두가 읽어요')} agentId={null} memory={common} />
          {agents.map((m) => (
            <MemoryCard key={m.id} title={m.agent!.name} hint={t('이 에이전트만 읽어요')} agentId={m.agent!.id} memory={m} />
          ))}
          {!agents.length && <p className="text-sm text-muted-foreground">{t('에이전트별 메모는 아직 없어요.')}</p>}
        </> : <QueryStatus query={q} kind="cards" />}
        <Panel className="space-y-3 p-5">
          <div>
            <h2 className="text-[15px] font-semibold">{t('연결된 계정')}</h2>
            <p className="text-xs text-muted-foreground">{t('에이전트가 메일·드라이브 도구를 쓸 때 이 계정으로 읽고 써요.')}</p>
          </div>
          <ConnectionList />
        </Panel>
      </div>
    </div>
  )
}

function MemoryCard({ title, hint, agentId, memory }: { title: string; hint: string; agentId: number | null; memory: UserMemory | null }) {
  const t = useT()
  const qc = useQueryClient()
  const [text, setText] = useState(memory?.content ?? '')
  const done = (message: string) => () => { qc.invalidateQueries({ queryKey: ['memories'] }); toast.success(message) }
  const save = useMutation({ mutationFn: () => api.memories.save(agentId, text), onSuccess: done(t('저장했어요.')),
    onError: (e) => toast.error(errorMessage(e)) })
  const remove = useMutation({ mutationFn: () => api.memories.remove(agentId), onSuccess: done(t('지웠어요.')),
    onError: (e) => toast.error(errorMessage(e)) })
  return (
    <Panel className="space-y-3 p-5">
      <div className="flex items-center gap-2">
        <Brain className="size-4 text-primary" />
        <span className="font-bold">{title}</span>
        <span className="text-xs text-muted-foreground">{hint}</span>
        {memory && <Badge variant="secondary" className="ml-auto">
          {memory.updated_via === 'agent' ? t('에이전트가 적음') : t('내가 고침')} · {formatTime(memory.updated_at)}
        </Badge>}
      </div>
      <Textarea rows={5} value={text} onChange={(e) => setText(e.target.value)}
        placeholder={agentId ? '' : t('예: 보고서는 표로, 금액은 원 단위로 써 줘')} />
      <div className="flex justify-end gap-2">
        {memory && <Button variant="ghost" disabled={remove.isPending} onClick={() => remove.mutate()}><Trash2 /> {t('지우기')}</Button>}
        <Button disabled={save.isPending || text === (memory?.content ?? '')} onClick={() => save.mutate()}>{t('저장')}</Button>
      </div>
    </Panel>
  )
}
