// 공유받은 워크플로 화면: 고칠 수는 없고, 승인된 버전을 내 권한으로 실행하고 내 실행 기록을 본다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Copy, Play } from 'lucide-react'
import { useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCan } from '@/api/hooks'
import { workflowApi, type SharedWorkflow, type WorkflowRunDetail } from '@/api/workflows'
import { Button } from '@/components/ui/button'
import { useT } from '@/lib/i18n'
import { errorMessage, SCOPE } from '@/lib/utils'
import { PastRunCanvas } from './canvas'
import { RunDialog } from './run-dialog'
import { fromScalars } from './run-input-values'
import { stepStatuses, useRunRecord } from './run-model'
import { RunPanel } from './run-panel'

// 복제하면 내 새 초안을 연다 (목록·편집 화면·공유받은 화면이 같이 쓴다)
export function useCopyWorkflow() {
  const t = useT()
  const qc = useQueryClient()
  const navigate = useNavigate()
  return useMutation({
    mutationFn: workflowApi.copy,
    onSuccess: (w) => {
      void qc.invalidateQueries({ queryKey: ['workflows'] })
      navigate(`/workflows/${w.id}`)
      toast.success(t("'{name}' 초안을 만들었어요.", { name: w.name }))
    },
    onError: (e) => toast.error(errorMessage(e)),
  })
}

export function SharedWorkflowView({ workflow }: { workflow: SharedWorkflow }) {
  const t = useT()
  const qc = useQueryClient()
  const { can } = useCan()
  const [params, setParams] = useSearchParams()
  const runId = params.get('run') ?? workflow.last_run?.id ?? null
  const pick = (id: string) => setParams({ run: id }, { replace: true })
  const record = useRunRecord(workflow.id, runId)
  // 고른 실행이 없으면 공유받은 버전의 단계를 보여 준다
  const release = useQuery({ queryKey: ['workflow', workflow.id, 'releases', workflow.latest_release_no], queryFn: () => workflowApi.release(workflow.id, workflow.latest_release_no), enabled: !runId })
  const [open, setOpen] = useState(!!runId)
  const [running, setRunning] = useState<{ initial?: Record<string, string> } | null>(null)
  const copy = useCopyWorkflow()
  const stop = useMutation({
    mutationFn: (id: string) => api.workflows.stop(workflow.id, id),
    onSettled: () => void qc.invalidateQueries({ queryKey: ['workflow', workflow.id, 'runs'] }),
    onError: (e) => toast.error(errorMessage(e)),
  })
  const rerun = (d: WorkflowRunDetail) => setRunning({ initial: fromScalars(d.inputs) })
  return (
    <div className="flex h-full flex-col">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b px-5 py-2.5">
        <h1 className="truncate text-base font-bold">{workflow.name}</h1>
        <span className="text-xs text-muted-foreground">{[workflow.owner.name, workflow.owner.dept_name, t('{scope} 공유', { scope: t(SCOPE[workflow.scope]) }), `v${workflow.latest_release_no}`].filter(Boolean).join(' · ')}</span>
        <div className="ml-auto flex items-center gap-2">
          {can('workflows.edit') && <Button variant="outline" disabled={copy.isPending} onClick={() => copy.mutate(workflow.id)}><Copy /> {t('복제')}</Button>}
          {can('workflows.run') && <Button onClick={() => setRunning({})}><Play /> {t('실행')}</Button>}
        </div>
      </div>
      <PastRunCanvas key={runId} graph={runId ? record.detail?.graph : release.data?.graph} status={stepStatuses(record.run)}
        title={record.detail ? t('{v}로 돌린 내 실행을 보고 있어요', { v: `v${record.detail.release_no}` }) : t('아직 실행하지 않았어요. 내 권한으로 실행되고, 실행 기록은 나만 봐요.')} />
      <RunPanel record={record} graph={{ inputs: [], nodes: [], edges: [] }} tab="history" open={open} onTab={() => undefined} onOpen={setOpen} workflowId={workflow.id}
        canStop={can('workflows.run')} stopping={stop.isPending} onStop={(id) => stop.mutate(id)} pickedId={runId} onPick={pick} onRerun={can('workflows.run') ? rerun : undefined} />
      {running && <RunDialog workflowId={workflow.id} releaseNo={workflow.latest_release_no} fields={workflow.inputs} initial={running.initial}
        onClose={() => setRunning(null)} onStarted={(id) => { setRunning(null); setOpen(true); pick(id) }} />}
    </div>
  )
}
