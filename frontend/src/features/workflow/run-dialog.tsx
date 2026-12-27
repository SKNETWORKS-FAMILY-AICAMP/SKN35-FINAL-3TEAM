// 게시한 워크플로를 실행하는 창 (목록·편집 화면·공유받은 워크플로가 같이 쓴다). 열 때마다 새로 만든다.
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Play } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { api } from '@/api/client'
import type { FieldDef } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { useT } from '@/lib/i18n'
import { errorMessage } from '@/lib/utils'
import { inputsReady, toScalars, type Scalar } from './run-input-values'
import { InputsHint, RunInputFields } from './run-inputs'

export function RunDialog({ workflowId, releaseNo, fields, initial = {}, note, onClose, onStarted }: {
  workflowId: string; releaseNo: number; fields: FieldDef[]
  initial?: Record<string, string> // 다시 실행할 때 그때 넣은 값
  note?: string
  onClose: () => void; onStarted: (runId: string, inputs: Record<string, Scalar>) => void
}) {
  const t = useT()
  const qc = useQueryClient()
  const [values, setValues] = useState(initial)
  const start = useMutation({
    mutationFn: (inputs: Record<string, Scalar>) => api.workflows.run(workflowId, { inputs }),
    onSuccess: (r, inputs) => {
      void qc.invalidateQueries({ queryKey: ['workflow', workflowId, 'runs'] })
      void qc.invalidateQueries({ queryKey: ['workflows'] })
      onStarted(r.thread_id, inputs)
    },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const ready = inputsReady(fields, values)
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{t('워크플로 실행')}</DialogTitle>
          <DialogDescription>{t('게시한 v{n}으로 실행해요.', { n: releaseNo })}{note && ` ${note}`} {t('사람 승인 단계에 닿으면 멈추고 승인함에 쌓여요.')}</DialogDescription>
        </DialogHeader>
        <RunInputFields fields={fields} values={values} onChange={setValues} />
        <InputsHint ready={ready} />
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>{t('취소')}</Button>
          <Button disabled={start.isPending || !ready} onClick={() => start.mutate(toScalars(fields, values))}><Play /> {t('실행')}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
