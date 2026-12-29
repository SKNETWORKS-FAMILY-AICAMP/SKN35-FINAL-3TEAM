import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, Bell, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCan } from '@/api/hooks'
import type { InboxDetail, InboxItem } from '@/api/types'
import { workflowApi, type TriggerKind } from '@/api/workflows'
import { Button } from '@/components/ui/button'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { useT, type T } from '@/lib/i18n'
import { errorMessage, formatTime } from '@/lib/utils'
import { useConfirm } from '@/components/confirm-dialog'

const KIND_LABEL: Record<string, string> = {
  maturity_alert: '만기 알림', notice_result: '안내 발송 결과', workflow: '워크플로', agent_reminder: '에이전트 알림',
  share_request: '공유 요청', share_result: '공유 요청 결과',
}
const kindLabel = (kind: string, t: T) => KIND_LABEL[kind] ? t(KIND_LABEL[kind], undefined, '하나') : kind

export function InboxPanel({ open: shown, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const [ask, askDialog] = useConfirm()
  const t = useT()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const { can } = useCan()
  const [detail, setDetail] = useState<InboxDetail | null>(null)
  const items = useQuery({ queryKey: ['inbox', 'list'], queryFn: api.inbox.list, enabled: shown })
  const refresh = () => { void qc.invalidateQueries({ queryKey: ['inbox'] }) }
  const openAlert = useMutation({
    mutationFn: async (id: string) => {
      return api.inbox.open(id)
    },
    onSuccess: (alert) => {
      qc.setQueryData<InboxItem[]>(['inbox', 'list'], (previous) => previous?.map((item) =>
        item.alert_id === alert.alert_id ? { ...item, read_at: alert.read_at } : item))
      refresh()
      if (alert.payload?.workflow_run_id) void qc.invalidateQueries({ queryKey: ['workflows', 'auto-runs'] }) // 결과 상자의 안 본 점도 지운다
      const threadId = alert.payload?.thread_id
      if (threadId) {
        setDetail(null)
        onOpenChange(false)
        navigate(`/chat/${encodeURIComponent(threadId)}`)
      } else if (alert.payload?.approval_id) {
        setDetail(null)
        onOpenChange(false)
        navigate(`/approvals?id=${alert.payload.approval_id}`)
      } else if (alert.payload?.share_request_id) {
        setDetail(null)
        onOpenChange(false)
        navigate(`/shares?request_id=${encodeURIComponent(alert.payload.share_request_id)}`)
      } else if (alert.payload?.workflow_run_status && alert.payload.workflow_run_status !== 'failed') { // 저절로 돈 결과: 목록 위 결과 상자에서 연다
        setDetail(null)
        onOpenChange(false)
        navigate(`/workflows?workflow=${alert.payload.workflow_id}&run=${alert.payload.workflow_run_id}`)
      } else {
        setDetail(alert)
      }
    },
    onError: (error) => { refresh(); toast.error(errorMessage(error)) },
  })
  // 저절로 돈 워크플로가 실패한 알림에서 바로 그 자동 실행을 끈다 (시각·입력값은 그대로 두고 켬만 끔)
  const turnOff = useMutation({
    mutationFn: async ({ workflowId, kind }: { workflowId: string; kind: TriggerKind }) => {
      const row = (await workflowApi.triggers(workflowId)).find((x) => x.kind === kind)
      if (row?.enabled) await workflowApi.saveTrigger(workflowId, kind, { ...row.configuration, enabled: false })
      return workflowId
    },
    onSuccess: (id) => {
      void qc.invalidateQueries({ queryKey: ['workflow', id, 'triggers'] })
      void qc.invalidateQueries({ queryKey: ['workflows'] })
      toast.success(t('자동 실행을 껐어요. 워크플로의 시작 단계에서 다시 켤 수 있어요.'))
    },
    onError: (error) => toast.error(errorMessage(error)),
  })
  const failed = detail?.payload?.workflow_run_id ? detail.payload : null
  const remove = useMutation({
    mutationFn: api.inbox.remove,
    onSuccess: (_, id) => {
      qc.setQueryData<InboxItem[]>(['inbox', 'list'], (previous) => previous?.filter((item) => item.alert_id !== id))
      setDetail(null)
      refresh()
      toast.success(t('알림을 삭제했어요.'))
    },
    onError: (error) => toast.error(errorMessage(error)),
  })

  return (
    <Sheet open={shown} onOpenChange={(next) => { if (!next) setDetail(null); onOpenChange(next) }}>
      <SheetContent side="right" className="w-[92vw] gap-0 p-0 sm:max-w-md">
        {detail ? (
          <>
            <SheetHeader className="border-b pr-14">
              <Button variant="ghost" size="sm" className="-ml-2 mb-1 w-fit" onClick={() => { setDetail(null); turnOff.reset() }}><ArrowLeft /> {t('알림 목록')}</Button>
              <SheetTitle>{detail.title}</SheetTitle>
              <SheetDescription>{kindLabel(detail.kind, t)} · {formatTime(detail.created_at)}</SheetDescription>
            </SheetHeader>
            <div className="flex-1 overflow-y-auto p-5">
              <div className="whitespace-pre-wrap break-words text-sm">
                {detail.summary || (detail.summary_dropped ? t('알림 본문이 가려졌어요.') : t('표시할 본문이 없어요.'))}
              </div>
              {failed?.workflow_id && (
                <div className="mt-4 flex flex-wrap gap-2">
                  <Button size="sm" onClick={() => { setDetail(null); onOpenChange(false); navigate(`/workflows/${failed.workflow_id}?run=${failed.workflow_run_id}`) }}>{t('그때 결과 보기')}</Button>
                  {can('workflows.triggers') && failed.trigger && (
                    <Button size="sm" variant="outline" disabled={turnOff.isPending || turnOff.isSuccess} onClick={() => turnOff.mutate({ workflowId: failed.workflow_id!, kind: failed.trigger as TriggerKind })}>
                      {turnOff.isSuccess ? t('자동 실행 꺼짐') : t('자동 실행 끄기')}
                    </Button>
                  )}
                </div>
              )}
            </div>
            <div className="flex justify-end border-t p-4"><Button onClick={() => setDetail(null)}>{t('닫기')}</Button></div>
          </>
        ) : (
          <>
            <SheetHeader className="border-b pr-14">
              <SheetTitle className="flex items-center gap-2"><Bell className="size-4" />{t('알림')}</SheetTitle>
              <SheetDescription>{t('에이전트 실행 결과와 받은 알림을 확인하세요.')}</SheetDescription>
            </SheetHeader>
            <div className="min-h-0 flex-1 overflow-y-auto">
              {items.isPending && <p className="p-6 text-center text-sm text-muted-foreground">{t('불러오는 중…')}</p>}
              {items.isError && <div className="p-6 text-center text-sm text-destructive">{t('알림을 불러오지 못했어요.')} <Button variant="link" onClick={() => void items.refetch()}>{t('다시 시도')}</Button></div>}
              {items.isSuccess && !items.data.length && <p className="p-8 text-center text-sm text-muted-foreground">{t('받은 알림이 없어요.')}</p>}
              {items.data && items.data.length > 0 && <ul className="divide-y">
                {items.data.map((item) => (
                  <li key={item.alert_id} className="group flex items-stretch">
                    <button type="button" disabled={openAlert.isPending} onClick={() => openAlert.mutate(item.alert_id)}
                      className="flex min-w-0 flex-1 items-start gap-3 px-4 py-3 text-left hover:bg-surface-2 disabled:opacity-70">
                      <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-surface-2"><Bell className="size-4" /></span>
                      <span className="grid min-w-0 flex-1 gap-1">
                        <span className={item.read_at ? 'break-words text-sm' : 'break-words text-sm font-bold'}>{item.title}</span>
                        <span className="text-xs text-muted-foreground">{kindLabel(item.kind, t)} · {formatTime(item.created_at)}</span>
                      </span>
                      {!item.read_at && <span className="mt-1.5 size-2 shrink-0 rounded-full bg-primary" aria-label={t('읽지 않음')} />}
                    </button>
                    {can('inbox.delete') && <Button type="button" variant="ghost" size="icon-sm" className="m-2 self-center opacity-70 hover:opacity-100" aria-label={t('알림 삭제')}
                      disabled={remove.isPending || openAlert.isPending} onClick={async () => {
                        if (await ask({ title: t('이 알림을 삭제할까요?') })) remove.mutate(item.alert_id)
                      }}><Trash2 /></Button>}
                  </li>
                ))}
              </ul>}
            </div>
          </>
        )}
        {askDialog}
      </SheetContent>
    </Sheet>
  )
}
