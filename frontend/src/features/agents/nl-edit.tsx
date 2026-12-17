// 자연어로 고치기: 말로 요청하면 서버가 고친 초안을 돌려주고, 화면의 초안에 바로 반영한다 (저장은 따로).
import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCatalog } from '@/api/hooks'
import type { AgentSpec } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import { useT } from '@/lib/i18n'
import { errorMessage } from '@/lib/utils'

// 초안을 짜는 모델 고르기 (에이전트·워크플로 초안 공용). 서버 설정이 없는 모델은 고를 수 없다
export function DraftModelSelect({ value, onChange }: { value?: string; onChange: (id: string) => void }) {
  const t = useT()
  const catalog = useCatalog().data
  return (
    <div className="flex items-center gap-2 text-sm">
      <span className="text-muted-foreground">{t('초안 짜는 모델')}</span>
      <Select value={value ?? catalog?.default_model ?? ''} onValueChange={onChange}>
        <SelectTrigger className="w-56"><SelectValue /></SelectTrigger>
        <SelectContent>
          {catalog?.models.map((m) => (
            <SelectItem key={m.id} value={m.id} disabled={m.available === false}>
              {m.label}{m.external ? t(' · 외부') : ''}{m.available === false ? t(' · 설정 없음') : ''}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  )
}

export function NlEdit({ spec, onApply }: { spec: AgentSpec; onApply: (s: AgentSpec) => void }) {
  const t = useT()
  const [instruction, setInstruction] = useState('')
  const [model, setModel] = useState<string>()
  const [history, setHistory] = useState<{ instruction: string; summary: string }[]>([])

  const edit = useMutation({
    mutationFn: () => api.agents.draftEdit({ spec, instruction, model_id: model }),
    onSuccess: (r) => {
      onApply(r.spec)
      setHistory((h) => [{ instruction, summary: r.summary }, ...h])
      setInstruction('')
    },
    onError: (e) => toast.error(errorMessage(e)),
  })

  return (
    <div className="flex flex-col gap-3">
      <Textarea
        rows={3}
        placeholder={t('예: 메일 발송 도구를 빼 줘\n예: 답은 항상 표로 정리하라고 시스템 프롬프트에 넣어 줘')}
        value={instruction}
        onChange={(e) => setInstruction(e.target.value)}
      />
      <DraftModelSelect value={model} onChange={setModel} />
      <Button className="self-end" onClick={() => edit.mutate()} disabled={!instruction.trim() || edit.isPending}>
        {edit.isPending ? t('고치는 중…') : t('고치기')}
      </Button>
      <p className="text-xs text-muted-foreground">{t('고친 내용은 단계마다 바로 들어가요. 확인한 뒤 저장을 눌러 주세요.')}</p>
      <ul className="max-h-60 space-y-2 overflow-auto text-sm">
        {history.map((h, i) => (
          <li key={i} className="rounded-[10px] border bg-surface-2 p-2.5">
            <div className="font-medium">{h.instruction}</div>
            <div className="text-muted-foreground">{h.summary}</div>
          </li>
        ))}
      </ul>
    </div>
  )
}
