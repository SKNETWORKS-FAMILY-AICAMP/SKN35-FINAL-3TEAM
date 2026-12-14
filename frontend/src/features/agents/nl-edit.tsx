// 자연어로 고치기: 말로 요청하면 서버가 고친 초안을 돌려주고, 화면의 초안에 바로 반영한다 (저장은 따로).
import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { toast } from 'sonner'
import { api } from '@/api/client'
import type { AgentSpec } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { errorMessage } from '@/lib/utils'

export function NlEdit({ spec, onApply }: { spec: AgentSpec; onApply: (s: AgentSpec) => void }) {
  const [instruction, setInstruction] = useState('')
  const [history, setHistory] = useState<{ instruction: string; summary: string }[]>([])

  const edit = useMutation({
    mutationFn: () => api.agents.draftEdit({ spec, instruction }),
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
        placeholder={'예: 메일 발송 도구를 빼 줘\n예: 답은 항상 표로 정리하라고 시스템 프롬프트에 넣어 줘'}
        value={instruction}
        onChange={(e) => setInstruction(e.target.value)}
      />
      <Button className="self-end" onClick={() => edit.mutate()} disabled={!instruction.trim() || edit.isPending}>
        {edit.isPending ? '고치는 중…' : '고치기'}
      </Button>
      <p className="text-xs text-muted-foreground">고친 내용은 단계마다 바로 들어가요. 확인한 뒤 저장을 눌러 주세요.</p>
      <ul className="max-h-60 space-y-2 overflow-auto text-sm">
        {history.map((h, i) => (
          <li key={i} className="rounded-xl bg-muted p-2.5">
            <div className="font-medium">{h.instruction}</div>
            <div className="text-muted-foreground">{h.summary}</div>
          </li>
        ))}
      </ul>
    </div>
  )
}
