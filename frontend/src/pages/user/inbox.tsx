import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Bell, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCan } from '@/api/hooks'
import type { InboxDetail, InboxItem } from '@/api/types'
import { PageHeader, Panel, QueryStatus } from '@/components/layout'
import { ApprovalCardById } from '@/features/approvals/approval-card'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { useT, type T } from '@/lib/i18n'
import { errorMessage, formatTime } from '@/lib/utils'
import { useConfirm } from '@/components/confirm-dialog'

const KIND_LABEL: Record<string, string> = {
  maturity_alert: '만기 알림', notice_result: '안내 발송 결과', workflow: '워크플로', agent_reminder: '에이전트 알림',
  share_request: '에이전트 공유 요청', share_result: '공유 요청 결과',
}
const kindLabel = (kind: string, t: T) => KIND_LABEL[kind] ? t(KIND_LABEL[kind], undefined, '하나') : kind

export default function InboxPage() {
  const [ask, askDialog] = useConfirm()
  const qc = useQueryClient()
  const t = useT()
  const { can } = useCan()
  const items = useQuery({ queryKey: ['inbox', 'list'], queryFn: api.inbox.list })
  const [detail, setDetail] = useState<InboxDetail | null>(null)
  const refresh = () => { void qc.invalidateQueries({ queryKey: ['inbox'] }) }
  const open = useMutation({
    mutationFn: api.inbox.open,
    onSuccess: (alert) => {
      qc.setQueryData<InboxItem[]>(['inbox', 'list'], (previous) =>
        previous?.map((item) => item.alert_id === alert.alert_id ? { ...item, read_at: alert.read_at } : item))
      setDetail(alert)
      refresh()
    },
    onError: (error) => toast.error(errorMessage(error)),
  })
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
    <div className="mx-auto max-w-4xl pb-8">
      <PageHeader title={t('알림함')} description={t('워크플로와 에이전트가 보낸 알림을 확인하세요.')} />
      <div className="px-8">
        <QueryStatus query={items} />
        {items.isSuccess && <Panel>
          {items.data.length ? <ul className="divide-y">
            {items.data.map((item) => <li key={item.alert_id}>
              <button type="button" disabled={open.isPending} onClick={() => open.mutate(item.alert_id)}
                className="flex w-full items-center gap-3 px-4 py-3 text-left hover:bg-surface-2 disabled:opacity-70">
                <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-surface-2"><Bell className="size-4" /></span>
                <span className="grid min-w-0 flex-1 gap-1">
                  <span className={item.read_at ? 'break-words text-sm' : 'break-words text-sm font-bold'}>{item.title}</span>
                  <span className="text-xs text-muted-foreground">{kindLabel(item.kind, t)} · {formatTime(item.created_at)}</span>
                </span>
                {!item.read_at && <span className="shrink-0 text-xs font-medium text-primary">{t('읽지 않음')}</span>}
              </button>
            </li>)}
          </ul> : <p className="p-8 text-center text-sm text-muted-foreground">{t('받은 알림이 없어요.')}</p>}
        </Panel>}
      </div>
      <Dialog open={!!detail} onOpenChange={(shown) => { if (!shown && !remove.isPending) setDetail(null) }}>
        {detail && <DialogContent>
          <DialogHeader>
            <DialogTitle>{detail.title}</DialogTitle>
            <DialogDescription>{kindLabel(detail.kind, t)} · {formatTime(detail.created_at)}</DialogDescription>
          </DialogHeader>
          {detail.payload?.approval_id
            ? <ApprovalCardById id={detail.payload.approval_id} compact />
            : <div className="max-h-80 overflow-auto whitespace-pre-wrap break-words text-sm">
              {detail.summary || (detail.summary_dropped ? t('알림 본문이 가려졌어요.') : t('표시할 본문이 없어요.'))}
            </div>}
          <DialogFooter>
            {can('inbox.delete') && <Button variant="outline" disabled={remove.isPending} onClick={async () => {
              if (await ask({ title: t('이 알림을 삭제할까요?') })) remove.mutate(detail.alert_id)
            }}><Trash2 /> {t('삭제')}</Button>}
            <Button disabled={remove.isPending} onClick={() => setDetail(null)}>{t('닫기')}</Button>
          </DialogFooter>
        </DialogContent>}
      </Dialog>
      {askDialog}
    </div>
  )
}
