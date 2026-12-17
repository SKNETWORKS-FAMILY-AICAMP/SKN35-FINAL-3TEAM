// [hm] 개인 문서 공유 (routers/attachments.py · services/attachments.py).
// 내 문서함에서 내가 올린 문서를 사람이나 부서에 연다. 바로 열리지 않고 적재 워커가 문서 등급을 판단해,
// 받는 쪽 보안등급이 되면 열리고(active) 아니면 거절(denied)된다. 연 사람이나 그 부서장이 취소할 수 있다.
// ShareDocDialog = 문서 하나의 공유(대상 고르기·공유·취소), SharesOverviewDialog = 내 공유 전체(부서장이면 우리 부서 사람 것까지).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Building, Search, User, X } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { meApi, type DocShare, type DocShareStatus, type ShareTarget } from '@/api/me'
import { QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { useT } from '@/lib/i18n'
import { cn, errorMessage, formatTime } from '@/lib/utils'

const STATUS: Record<DocShareStatus, { label: string; tone: string }> = {
  pending: { label: '등급 확인 중', tone: 'bg-warning/10 text-warning' },
  active: { label: '공유 중', tone: 'bg-success/10 text-success' },
  denied: { label: '열리지 않음', tone: 'bg-destructive/10 text-destructive' },
  revoked: { label: '취소함', tone: 'bg-surface-2 text-muted-foreground' },
  expired: { label: '문서 삭제됨', tone: 'bg-surface-2 text-muted-foreground' },
}
const OPEN: DocShareStatus[] = ['pending', 'active'] // 취소할 수 있는 상태 (서버 OPEN 과 같다)

function useShareActions() {
  const t = useT()
  const qc = useQueryClient()
  const refresh = () => { void qc.invalidateQueries({ queryKey: ['doc-shares'] }) }
  const share = useMutation({
    mutationFn: ({ id, target }: { id: number; target: ShareTarget }) => meApi.docShares.share(id, target),
    onSuccess: () => { refresh(); toast.success(t('공유를 요청했어요. 문서 등급을 확인한 뒤 열려요.')) },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const revoke = useMutation({
    mutationFn: (shareId: number) => meApi.docShares.revoke(shareId),
    onSuccess: () => { refresh(); toast.success(t('공유를 취소했어요. 받은 사람은 바로 못 봐요.')) },
    onError: (e) => toast.error(errorMessage(e)),
  })
  return { share, revoke }
}

function ShareRow({ s, showTitle, onRevoke, busy }: { s: DocShare; showTitle?: boolean; onRevoke: () => void; busy: boolean }) {
  const t = useT()
  const status = STATUS[s.status]
  return (
    <li className="flex items-center gap-3 px-3 py-2.5">
      <span className="grid size-7 shrink-0 place-items-center rounded-lg bg-surface-2 text-muted-foreground">
        {s.target.type === 'user' ? <User className="size-3.5" /> : <Building className="size-3.5" />}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-sm font-medium">
          {showTitle && <>{s.title} → </>}{s.target.name ?? '-'}{s.target.type === 'dept' && <span className="text-muted-foreground"> {t('(부서)')}</span>}
        </span>
        <span className="block truncate text-xs text-muted-foreground">
          {showTitle && `${s.requested_by} · `}{formatTime(s.created_at)}
          {s.denied_because && ` · ${t(s.denied_because)}`}
          {s.status === 'revoked' && s.revoked_by && ` · ${t('{name} 님이 취소', { name: s.revoked_by })}`}
        </span>
      </span>
      <span className={cn('shrink-0 rounded-full px-2 py-0.5 text-[11px] font-medium', status.tone)}>{t(status.label)}</span>
      {OPEN.includes(s.status) && <Button size="sm" variant="ghost" disabled={busy} onClick={onRevoke}>{t('취소')}</Button>}
    </li>
  )
}

export function ShareDocDialog({ doc, onOpenChange }: { doc: { id: number; title: string } | null; onOpenChange: (open: boolean) => void }) {
  const t = useT()
  const [q, setQ] = useState('')
  const { share, revoke } = useShareActions()
  const shares = useQuery({ queryKey: ['doc-shares', doc?.id], queryFn: () => meApi.docShares.list(doc!.id), enabled: !!doc,
    refetchInterval: (query) => query.state.data?.some((s) => s.status === 'pending') ? 3000 : false }) // 등급 확인이 끝날 때까지
  const targets = useQuery({ queryKey: ['share-targets', q.trim()], queryFn: () => meApi.docShares.targets(q.trim()), enabled: !!doc })
  const open = (shares.data ?? []).filter((s) => OPEN.includes(s.status))
  const taken = (type: 'user' | 'dept', id: number) => open.some((s) => s.target.type === type && s.target.id === id)
  const pick = (target: ShareTarget) => doc && share.mutate({ id: doc.id, target })
  return (
    <Dialog open={!!doc} onOpenChange={(o) => { if (!o) setQ(''); onOpenChange(o) }}>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{t("'{title}' 공유", { title: doc?.title ?? '' })}</DialogTitle>
          <DialogDescription>{t('사람이나 부서를 고르면 문서 등급을 확인한 뒤, 받는 사람의 보안등급이 되면 열려요. 언제든 취소할 수 있어요.')}</DialogDescription>
        </DialogHeader>
        <div className="grid gap-2">
          <div className="relative">
            <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input className="pl-9" value={q} onChange={(e) => setQ(e.target.value)} placeholder={t('이름이나 부서로 찾기')} />
          </div>
          <ul className="h-48 divide-y overflow-y-auto rounded-xl border">
            {targets.data?.depts.map((d) => (
              <li key={`d${d.id}`} className="flex items-center gap-3 px-3 py-2">
                <Building className="size-4 text-muted-foreground" />
                <span className="min-w-0 flex-1 truncate text-sm">{d.name} <span className="text-xs text-muted-foreground">{t('부서 전체')}</span></span>
                <Button size="sm" variant="outline" disabled={share.isPending || taken('dept', d.id)} onClick={() => pick({ dept_id: d.id })}>
                  {taken('dept', d.id) ? t('공유함') : t('공유')}
                </Button>
              </li>
            ))}
            {targets.data?.users.map((u) => (
              <li key={`u${u.id}`} className="flex items-center gap-3 px-3 py-2">
                <User className="size-4 text-muted-foreground" />
                <span className="min-w-0 flex-1 truncate text-sm">{u.name} <span className="text-xs text-muted-foreground">{u.dept_name}</span></span>
                <Button size="sm" variant="outline" disabled={share.isPending || taken('user', u.id)} onClick={() => pick({ user_id: u.id })}>
                  {taken('user', u.id) ? t('공유함') : t('공유')}
                </Button>
              </li>
            ))}
            {targets.isSuccess && !targets.data.users.length && !targets.data.depts.length &&
              <li className="px-3 py-16 text-center text-sm text-muted-foreground">{t('맞는 사람이나 부서가 없어요.')}</li>}
          </ul>
        </div>
        <div className="grid gap-1.5">
          <p className="text-xs font-medium text-muted-foreground">{t('이 문서의 공유')}</p>
          <QueryStatus query={shares} />
          {shares.data && (
            <ul className="max-h-48 divide-y overflow-y-auto rounded-xl border">
              {shares.data.map((s) => <ShareRow key={s.id} s={s} busy={revoke.isPending} onRevoke={() => revoke.mutate(s.id)} />)}
              {!shares.data.length && <li className="px-3 py-6 text-center text-sm text-muted-foreground">{t('아직 공유하지 않았어요.')}</li>}
            </ul>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}

// 내 공유 전체. 서버가 부서장에게는 우리 부서 사람이 연 공유도 같이 준다 (부서장도 취소할 수 있다)
export function SharesOverviewDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const t = useT()
  const { revoke } = useShareActions()
  const shares = useQuery({ queryKey: ['doc-shares', 'all'], queryFn: () => meApi.docShares.list(), enabled: open })
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{t('문서 공유 현황')}</DialogTitle>
          <DialogDescription>{t('내가 연 공유예요. 부서장이면 우리 부서 사람이 연 공유도 보이고 취소할 수 있어요.')}</DialogDescription>
        </DialogHeader>
        <QueryStatus query={shares} />
        {shares.data && (
          <ul className="h-[420px] divide-y overflow-y-auto rounded-xl border">
            {shares.data.map((s) => <ShareRow key={s.id} s={s} showTitle busy={revoke.isPending} onRevoke={() => revoke.mutate(s.id)} />)}
            {!shares.data.length && <li className="px-3 py-24 text-center text-sm text-muted-foreground">{t('아직 연 공유가 없어요.')}</li>}
          </ul>
        )}
        <Button variant="outline" className="justify-self-end" onClick={() => onOpenChange(false)}><X />{t('닫기')}</Button>
      </DialogContent>
    </Dialog>
  )
}
