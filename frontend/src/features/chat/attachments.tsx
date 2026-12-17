// 채팅 첨부 화면 조각: 입력칸 위 파일 칩, 붙이기 단추, 보낸 메시지의 첨부 이름. 상태는 attachment-tray.ts.
// 예전에 올린 파일(30일 보관)도 다시 고를 수 있다.
import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, CheckCircle2, FileText, History, Loader2, Paperclip, X } from 'lucide-react'
import { useRef, useState } from 'react'
import { ATTACHMENT_LIMIT, userApi, type Attachment, type MessageAttachment } from '@/api/user-extra'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { STATUS_TEXT, type AttachmentTray } from '@/features/chat/attachment-tray'
import { cn, errorMessage } from '@/lib/utils'

// 입력칸 왼쪽 아래 단추 둘: 파일 올리기 · 예전에 올린 파일 고르기
export function AttachButtons({ tray, disabled }: { tray: AttachmentTray; disabled?: boolean }) {
  const input = useRef<HTMLInputElement>(null)
  const [picking, setPicking] = useState(false)
  return (
    <>
      <input ref={input} type="file" multiple hidden accept={ATTACHMENT_LIMIT.extensions.join(',')}
        onChange={(e) => { tray.add([...(e.target.files ?? [])]); e.target.value = '' }} />
      <Button type="button" size="icon-sm" variant="ghost" disabled={disabled || tray.full} onClick={() => input.current?.click()}
        title="파일 붙이기 (20MB까지, 5개까지)" aria-label="파일 붙이기"><Paperclip /></Button>
      <Button type="button" size="icon-sm" variant="ghost" disabled={disabled || tray.full} onClick={() => setPicking(true)}
        title="예전에 올린 파일" aria-label="예전에 올린 파일"><History /></Button>
      <Dialog open={picking} onOpenChange={setPicking}>
        <DialogContent>{picking && <PickPrevious onPick={(items) => { tray.pick(items); setPicking(false) }} />}</DialogContent>
      </Dialog>
    </>
  )
}

function PickPrevious({ onPick }: { onPick: (items: Attachment[]) => void }) {
  const q = useQuery({ queryKey: ['attachments'], queryFn: userApi.attachments.list })
  const [chosen, setChosen] = useState<Set<number>>(new Set())
  const ready = (q.data ?? []).filter((a) => a.status === 'ready')
  return (
    <>
      <DialogHeader>
        <DialogTitle>예전에 올린 파일</DialogTitle>
        <DialogDescription>다 읽은 파일만 나와요. 마지막으로 쓴 날부터 30일 동안 보관돼요.</DialogDescription>
      </DialogHeader>
      {q.isPending && <p className="py-6 text-center text-sm text-muted-foreground">불러오는 중…</p>}
      {q.isError && <p className="py-6 text-center text-sm text-destructive">{errorMessage(q.error)}</p>}
      {q.isSuccess && !ready.length && <p className="py-6 text-center text-sm text-muted-foreground">다시 쓸 수 있는 파일이 없어요.</p>}
      <ul className="grid max-h-80 gap-1 overflow-auto">
        {ready.map((a) => (
          <li key={a.id}>
            <label className={cn('flex cursor-pointer items-center gap-3 rounded-lg border px-3 py-2 text-sm hover:bg-surface-2', chosen.has(a.id) && 'border-primary bg-accent')}>
              <input type="checkbox" className="accent-primary" checked={chosen.has(a.id)}
                onChange={(e) => setChosen((s) => { const n = new Set(s); if (e.target.checked) n.add(a.id); else n.delete(a.id); return n })} />
              <FileText className="size-4 text-muted-foreground" />
              <span className="min-w-0 flex-1 truncate">{a.filename}</span>
              <span className="shrink-0 text-xs text-muted-foreground">{a.mine ? '내 파일' : `${a.owner_name} 공유`}</span>
            </label>
          </li>
        ))}
      </ul>
      <div className="flex justify-end">
        <Button disabled={!chosen.size} onClick={() => onPick(ready.filter((a) => chosen.has(a.id)))}>{chosen.size ? `${chosen.size}개 붙이기` : '붙이기'}</Button>
      </div>
    </>
  )
}

// 입력칸 위 칩 줄
export function AttachmentChips({ tray }: { tray: AttachmentTray }) {
  if (!tray.slots.length) return null
  return (
    <div className="flex flex-wrap gap-1.5 pb-2">
      {tray.slots.map((s) => {
        const status = s.uploading ? 'uploading' : s.item?.status
        return (
          <span key={s.key} title={s.item?.error ?? undefined}
            className={cn('inline-flex max-w-full items-center gap-1.5 rounded-lg border bg-surface-2 py-1 pr-1 pl-2 text-xs',
              status === 'failed' && 'border-destructive/40 text-destructive', status === 'partial' && 'border-warning/50')}>
            {status === 'ready' ? <CheckCircle2 className="size-3.5 text-success" />
              : status === 'failed' || status === 'partial' ? <AlertTriangle className={cn('size-3.5', status === 'partial' ? 'text-warning' : 'text-destructive')} />
              : <Loader2 className="size-3.5 animate-spin text-muted-foreground" />}
            <span className="max-w-48 truncate">{s.filename}</span>
            <span className="text-muted-foreground">
              {s.uploading ? '올리는 중' : s.item ? STATUS_TEXT[s.item.status] : ''}
              {s.item?.status === 'partial' && s.item.missing_pages.length ? ` (${s.item.missing_pages.join('·')}쪽 빠짐)` : ''}
            </span>
            {s.item?.status === 'partial' && s.item.mine && (
              <button type="button" className="rounded px-1 font-medium text-accent-foreground hover:bg-accent" onClick={() => void tray.acceptPartial(s.item!.id)}>
                읽힌 부분만 쓰기
              </button>
            )}
            {!s.uploading && (
              <button type="button" aria-label={`${s.filename} 빼기`} className="rounded p-0.5 text-muted-foreground hover:bg-surface-3 hover:text-foreground"
                onClick={() => tray.drop(s)}>
                <X className="size-3.5" />
              </button>
            )}
          </span>
        )
      })}
    </div>
  )
}

// 보낸 메시지 위 첨부 이름 (대화 기록에 저장된 것 · 방금 보낸 것)
export function SentAttachments({ files }: { files: MessageAttachment[] }) {
  return (
    <div className="flex flex-wrap justify-end gap-1.5">
      {files.map((f) => (
        <span key={f.file_id} className="inline-flex max-w-64 items-center gap-1.5 rounded-lg border bg-card px-2 py-1 text-xs text-strong">
          <FileText className="size-3.5 text-muted-foreground" /><span className="truncate">{f.filename}</span>
        </span>
      ))}
    </div>
  )
}
