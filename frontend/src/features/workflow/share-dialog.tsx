// 워크플로 공유 요청: 부서는 부서장이, 전사는 관리자가 승인한다. 승인되면 다른 사람이 승인된 버전을 자기 권한으로 실행한다.
// 이 워크플로가 쓰는 에이전트가 같은 범위에 공유돼 있어야 요청할 수 있다 (안 그러면 받은 사람이 실행할 수 없다).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, ExternalLink } from 'lucide-react'
import { createElement, useState } from 'react'
import { Link } from 'react-router'
import { toast } from 'sonner'
import type { WorkflowShare } from '@/api/types'
import { workflowApi } from '@/api/workflows'
import { useConfirm } from '@/components/confirm-dialog'
import { QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { useAgentGlyph } from '@/features/agents/agent-glyph'
import { useT } from '@/lib/i18n'
import { cn, errorMessage, SCOPE } from '@/lib/utils'

type Scope = WorkflowShare['scope']
const SCOPES: { scope: Scope; title: string; hint: string }[] = [
  { scope: 'dept', title: '부서에 공유', hint: '우리 부서장이 승인' },
  { scope: 'company', title: '전사에 공유', hint: '관리자가 승인' },
]

export function ShareDialog({ workflowId, dirty, onClose }: { workflowId: string; dirty: boolean; onClose: () => void }) {
  const glyph = useAgentGlyph()
  const t = useT()
  const qc = useQueryClient()
  const [ask, askDialog] = useConfirm()
  const [scope, setScope] = useState<Scope>('dept')
  const [comment, setComment] = useState('')
  const q = useQuery({ queryKey: ['workflow', workflowId, 'share'], queryFn: () => workflowApi.share(workflowId), refetchOnWindowFocus: true }) // 새 탭에서 에이전트를 공유하고 돌아오면 다시 본다
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['workflow', workflowId] })
    void qc.invalidateQueries({ queryKey: ['workflows'] })
    void qc.invalidateQueries({ queryKey: ['share-requests'] })
  }
  const request = useMutation({
    mutationFn: () => workflowApi.requestShare(workflowId, { scope, comment: comment.trim() || undefined }),
    onSuccess: () => { refresh(); onClose(); toast.success(t('공유를 요청했어요. 결과는 알림으로 알려 드려요.')) },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const stop = useMutation({
    mutationFn: () => workflowApi.stopShare(workflowId),
    onSuccess: () => { refresh(); toast.success(t('공유를 그만뒀어요.')) },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const d = q.data
  const ready = !!d?.release_no && !d.pending && d.agents.every((a) => a[scope])
  const shareText = (s: WorkflowShare) => t('{scope} · v{n}', { scope: t(SCOPE[s.scope]), n: s.release_no })
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{t('워크플로 공유 요청')}</DialogTitle>
          <DialogDescription>{t('승인되면 다른 사람도 이 워크플로를 실행할 수 있어요.')}</DialogDescription>
        </DialogHeader>
        <QueryStatus query={q} />
        {d && !d.release_no && <p className="rounded-lg bg-warning/12 px-3 py-2 text-sm text-warning">{t('게시한 버전만 공유할 수 있어요. 먼저 게시해 주세요.')}</p>}
        {d?.approved && (
          <div className="flex items-center gap-2 rounded-lg border bg-background px-3 py-2 text-sm">
            <span className="flex-1">{t('지금 공유 중')} <b className="font-medium">{shareText(d.approved)}</b></span>
            <Button size="sm" variant="outline" disabled={stop.isPending} onClick={async () => {
              if (await ask({ title: t('공유를 그만둘까요?'), description: t('다른 사람은 더 이상 이 워크플로를 볼 수 없어요. 다시 공유하려면 승인을 새로 받아야 해요.'), action: t('공유 그만하기') })) stop.mutate()
            }}>{t('공유 그만하기')}</Button>
          </div>
        )}
        {d?.pending && <p className="rounded-lg bg-warning/12 px-3 py-2 text-sm text-warning">{t('승인을 기다리고 있어요: {share}', { share: shareText(d.pending) })}</p>}
        {!!d?.release_no && !d.pending && (
          <>
            <div role="radiogroup" aria-label={t('공유 범위')} className="grid gap-2 sm:grid-cols-2">
              {SCOPES.map((s) => (
                <label key={s.scope} className={cn('flex cursor-pointer gap-2.5 rounded-xl border bg-background p-3 text-sm', scope === s.scope && 'border-primary bg-accent')}>
                  <input type="radio" name="share-scope" className="mt-1 accent-primary" checked={scope === s.scope} onChange={() => setScope(s.scope)} />
                  <span><span className="font-medium">{t(s.title)}</span><span className="block text-xs text-muted-foreground">{t(s.hint)}</span></span>
                </label>
              ))}
            </div>
            <p className="text-xs text-muted-foreground">
              {t('게시한 v{n}을 공유해요. 새로 게시한 버전은 다시 승인을 받아야 다른 사람에게 보여요.', { n: d.release_no })}{dirty && ` ${t('게시하지 않은 변경은 들어가지 않아요.')}`}
            </p>
            {d.agents.length > 0 && (
              <div className="space-y-1.5">
                <Label>{t('이 워크플로가 쓰는 에이전트')}</Label>
                <ul className="space-y-1.5">
                  {d.agents.map((a) => {
                    const ok = a[scope]
                    const state = ok ? t('{scope} 공유됨', { scope: t(SCOPE[a.company ? 'company' : 'dept']) })
                      : a.name === null ? t('지워진 에이전트예요. 다른 에이전트로 바꿔 다시 게시해 주세요')
                      : a.dept ? t('부서에만 공유된 에이전트예요. 먼저 전사에 공유해 주세요')
                      : scope === 'dept' ? t('나만 쓰는 에이전트예요. 먼저 부서에 공유해 주세요') : t('나만 쓰는 에이전트예요. 먼저 전사에 공유해 주세요')
                    return (
                      <li key={a.id} className={cn('flex items-center gap-2.5 rounded-[10px] border bg-background px-3 py-2 text-sm', !ok && 'border-destructive/50 bg-destructive/10')}>
                        <span aria-hidden className="grid size-6 shrink-0 place-items-center rounded-md bg-tile-violet text-white">{createElement(glyph(a.id, a.name), { className: 'size-3.5' })}</span>
                        <span className="min-w-0 flex-1">
                          <span className="block truncate">{a.name ?? t('에이전트 #{id}', { id: a.id })}</span>
                          <span className={cn('block text-xs text-muted-foreground', !ok && 'text-destructive')}>{state}</span>
                        </span>
                        {ok ? <Check className="size-4 text-success" /> : a.name !== null && (
                          <Button size="sm" variant="outline" asChild><Link to={`/agents/${a.id}`} target="_blank"><ExternalLink /> {t('공유하러 가기')}</Link></Button>
                        )}
                      </li>
                    )
                  })}
                </ul>
              </div>
            )}
            <div className="space-y-1.5">
              <Label htmlFor="share-comment">{t('요청 사유 (선택)')}</Label>
              <Textarea id="share-comment" rows={2} maxLength={1000} placeholder={t('어디에 쓰는지 적으면 승인이 빨라요')} value={comment} onChange={(e) => setComment(e.target.value)} />
            </div>
          </>
        )}
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>{t(d?.release_no && !d.pending ? '취소' : '닫기')}</Button>
          {!!d?.release_no && !d.pending && <Button disabled={!ready || request.isPending} onClick={() => request.mutate()}>{t('요청')}</Button>}
        </DialogFooter>
        {askDialog}
      </DialogContent>
    </Dialog>
  )
}
