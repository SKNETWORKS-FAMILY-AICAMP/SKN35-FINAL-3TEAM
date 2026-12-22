// 워크플로 편집기 안에서 새 에이전트를 만든다: 할 일을 말로 적으면 초안을 짜고(draft-edit) → 만들고 → 게시까지 한 뒤
// 그 버전을 노드로 넣는다 (워크플로에는 게시된 버전만 들어간다). 자세한 수정은 에이전트 빌더에서 한다.
// 게시가 막히면(지시문 검사 등) 에이전트는 초안으로 남으니 빌더를 열어 마저 하도록 안내한다.
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCatalog } from '@/api/hooks'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { DraftModelSelect } from '@/features/agents/nl-edit'
import { useT } from '@/lib/i18n'
import { errorMessage } from '@/lib/utils'

export type AgentRef = { agent_id: number; version_no: number; label: string }

export function NewAgentDialog({ open, onOpenChange, onCreated }: { open: boolean; onOpenChange: (o: boolean) => void; onCreated: (a: AgentRef) => void }) {
  const t = useT()
  const qc = useQueryClient()
  const catalog = useCatalog().data
  const [name, setName] = useState('')
  const [text, setText] = useState('')
  const [model, setModel] = useState<string>()

  const create = useMutation({
    mutationFn: async () => {
      const empty = { name, system_prompt: '', model_id: catalog?.default_model ?? null, tools: [], subagents: [], middleware: [] }
      const draft = await api.agents.draftEdit({ spec: empty, instruction: text, model_id: model })
      const agent = await api.agents.create({ name, description: text.split('\n')[0], draft_spec: draft.spec })
      try {
        const version = await api.agents.publish(agent.id, { note: t('워크플로 편집기에서 만듦') })
        return { agent_id: agent.id, version_no: version.version_no, label: agent.name }
      } catch (error) {
        throw Object.assign(new Error(errorMessage(error)), { agentId: agent.id })
      }
    },
    onSuccess: (a) => {
      void qc.invalidateQueries({ queryKey: ['agents'] })
      onCreated(a)
      onOpenChange(false)
      setName('')
      setText('')
      toast.success(t("'{name}' 에이전트를 만들어 노드로 넣었어요.", { name: a.label }), {
        action: { label: t('빌더에서 고치기'), onClick: () => window.open(`/agents/${a.agent_id}`, '_blank') },
      })
    },
    onError: (e: Error & { agentId?: number }) => {
      void qc.invalidateQueries({ queryKey: ['agents'] })
      if (e.agentId) {
        toast.error(t('에이전트는 만들었지만 게시하지 못했어요: {reason}', { reason: e.message }), {
          action: { label: t('빌더에서 열기'), onClick: () => window.open(`/agents/${e.agentId}`, '_blank') },
        })
        onOpenChange(false)
      } else toast.error(errorMessage(e))
    },
  })

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t('새 에이전트 만들기')}</DialogTitle>
          <DialogDescription>{t('할 일을 적으면 지시문·모델·도구를 채워 만들고 바로 게시해서 이 워크플로에 넣어요. 자세한 수정은 나중에 에이전트 빌더에서 할 수 있어요.')}</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1.5">
            <Label htmlFor="new-agent-name">{t('이름')}</Label>
            <Input id="new-agent-name" value={name} maxLength={100} placeholder={t('예: 내규 요약 도우미')} onChange={(e) => setName(e.target.value)} />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="new-agent-task">{t('하는 일')}</Label>
            <Textarea id="new-agent-task" rows={4} value={text} onChange={(e) => setText(e.target.value)}
              placeholder={t('예: 받은 문서에서 고객에게 알려야 할 변경 사항만 골라 세 줄로 요약해 줘')} />
          </div>
          <DraftModelSelect value={model} onChange={setModel} />
        </div>
        <DialogFooter>
          <Button disabled={!name.trim() || !text.trim() || create.isPending} onClick={() => create.mutate()}>
            {create.isPending ? t('만드는 중…') : t('만들어서 넣기')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
