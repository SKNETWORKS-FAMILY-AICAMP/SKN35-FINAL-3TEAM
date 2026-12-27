// 실행 입력값 칸 (실행·시험 실행·트리거가 같이 쓴다). 날짜는 달력, 참/거짓은 스위치, 파일은 올리기. 값 변환은 run-input-values.ts
import { useQuery } from '@tanstack/react-query'
import { FileText, Loader2, Upload, X } from 'lucide-react'
import { useEffect, useId, useRef, type Dispatch, type SetStateAction } from 'react'
import { ATTACHMENT_LIMIT, meApi } from '@/api/me'
import type { FieldDef } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { STATUS_TEXT, useAttachmentTray } from '@/features/chat/attachment-tray'
import { useT } from '@/lib/i18n'
import { isNumber } from './run-input-values'

// 실행 단추를 누를 수 없는 이유
export function InputsHint({ ready }: { ready: boolean }) {
  const t = useT()
  return ready ? null : <p className="text-xs text-muted-foreground">{t('빈칸을 모두 채우면 실행할 수 있어요.')}</p>
}

export function RunInputFields({ fields, values, onChange, disabled, hideLabel }: {
  fields: FieldDef[]; values: Record<string, string>; onChange: Dispatch<SetStateAction<Record<string, string>>>; disabled?: boolean; hideLabel?: boolean
}) {
  const t = useT()
  const uid = useId()
  return fields.map((f) => {
    const value = values[f.key] ?? ''
    const id = `${uid}-${f.key}`
    const set = (v: string) => onChange((all) => ({ ...all, [f.key]: v }))
    return (
      <div key={f.key} className="space-y-1.5">
        <Label htmlFor={id} className={hideLabel ? 'sr-only' : undefined}>{f.description || f.key}</Label>
        {f.type === 'boolean' ? (
          <div className="flex h-9 items-center justify-between rounded-lg border bg-background px-3 text-sm">
            <span className="text-muted-foreground">{t(value === 'true' ? '예' : '아니요')}</span>
            <Switch id={id} checked={value === 'true'} disabled={disabled} onCheckedChange={(on) => set(String(on))} />
          </div>
        ) : f.type === 'file' ? <FileField id={id} value={value} disabled={disabled} onChange={set} />
          : <Input id={id} value={value} disabled={disabled} type={f.type === 'date' ? 'date' : 'text'} inputMode={f.type === 'number' ? 'decimal' : undefined}
              aria-invalid={f.type === 'number' && !!value && !isNumber(value)} onChange={(e) => set(e.target.value)} />}
        {f.type === 'number' && <p className={value && !isNumber(value) ? 'text-xs text-destructive' : 'text-xs text-muted-foreground'}>{t('숫자만 적을 수 있어요.')}</p>}
        {f.type === 'date' && <p className="text-xs text-muted-foreground">{t('날짜는 달력에서 골라요.')}</p>}
      </div>
    )
  })
}

// 파일 하나: 올리고 서버가 다 읽으면 그 첨부의 id 가 값이 된다 (채팅 첨부와 같은 규칙)
function FileField({ id, value, disabled, onChange }: { id: string; value: string; disabled?: boolean; onChange: (v: string) => void }) {
  const t = useT()
  const tray = useAttachmentTray()
  const picker = useRef<HTMLInputElement>(null)
  const slot = tray.slots[0]
  const readyId = tray.ready[0]?.id
  const send = useRef(onChange)
  useEffect(() => { send.current = onChange })
  useEffect(() => { if (readyId) send.current(String(readyId)) }, [readyId])
  // 다시 실행처럼 이미 고른 파일이 있으면 이름만 보인다
  const before = useQuery({ queryKey: ['attachment', value], queryFn: () => meApi.attachments.get(Number(value)), enabled: !!value && !slot, retry: false })
  const name = slot?.filename ?? before.data?.filename ?? (before.isError ? t('지금은 볼 수 없는 파일') : undefined)
  const reading = slot && (slot.uploading || slot.item?.status === 'processing')
  const clear = () => { if (slot) tray.drop(slot); onChange('') }
  return (
    <div className="space-y-1">
      <div className="flex min-h-9 items-center gap-2 rounded-lg border bg-background px-3 text-sm">
        {name ? (
          <>
            {reading ? <Loader2 className="size-4 shrink-0 animate-spin text-muted-foreground" /> : <FileText className="size-4 shrink-0 text-muted-foreground" />}
            <span className="min-w-0 flex-1 truncate">{name}</span>
            {slot && <span className="text-xs text-muted-foreground">{slot.uploading ? t('올리는 중') : slot.item && t(STATUS_TEXT[slot.item.status])}</span>}
            {slot?.item?.status === 'partial' && <Button size="sm" variant="ghost" type="button" onClick={() => void tray.acceptPartial(slot.item!.id)}>{t('읽힌 부분만 쓰기')}</Button>}
            {!disabled && !slot?.uploading && <Button size="icon-sm" variant="ghost" type="button" aria-label={t('빼기')} onClick={clear}><X /></Button>}
          </>
        ) : (
          <button id={id} type="button" disabled={disabled} className="flex flex-1 items-center gap-2 text-left text-muted-foreground hover:text-foreground" onClick={() => picker.current?.click()}>
            <Upload className="size-4" /> {t('파일 올리기')}
          </button>
        )}
      </div>
      {slot?.item?.error && <p className="text-xs text-destructive">{slot.item.error}</p>}
      <input ref={picker} type="file" hidden accept={ATTACHMENT_LIMIT.extensions.join(',')} onChange={(e) => { tray.add([...(e.target.files ?? [])].slice(0, 1)); e.target.value = '' }} />
    </div>
  )
}
