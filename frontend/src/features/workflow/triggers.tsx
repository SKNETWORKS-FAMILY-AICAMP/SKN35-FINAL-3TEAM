// 트리거 설정 (GET·PUT /api/workflows/:id/triggers). 예약·메일·문서 세 가지를 따로 켜고 저장한다.
// 서버 규칙: 예약은 시각(HH:MM) 필수, 요일과 매월 말일은 같이 못 고른다. 요일 0=월 … 6=일, 비우면 매일.
// 메일은 내 Gmail 받은편지함에 온 새 메일(보낸 사람·제목 중 하나 필수), 문서는 내 문서함에 새로 올려 다 읽은 파일마다 돈다. 저장한 뒤에 들어온 것만 본다.
// 트리거는 최신 게시 버전으로 돈다 (게시 전이면 돌지 않는다).
// 켠 트리거만 설정 칸을 펼친다 (시작 단계 설정 패널 안이라 좁다).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CalendarClock, FileText, Mail, type LucideIcon } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import type { FieldDef } from '@/api/types'
import { workflowApi, type EventValue, type TriggerKind, type WorkflowTriggerRow } from '@/api/workflows'
import { QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { useT } from '@/lib/i18n'
import { cn, errorMessage, formatTime } from '@/lib/utils'
import { fromScalars, inputsReady, toScalars } from './run-input-values'
import { RunInputFields } from './run-inputs'

const KINDS: { kind: TriggerKind; label: string; icon: LucideIcon; tile: string; hint: string }[] = [
  { kind: 'schedule', label: '예약', icon: CalendarClock, tile: 'bg-tile-blue', hint: '정한 시각마다 실행해요' },
  { kind: 'mail', label: '메일', icon: Mail, tile: 'bg-tile-orange', hint: '내 Gmail에 새 메일이 오면 실행해요' },
  { kind: 'document', label: '문서', icon: FileText, tile: 'bg-tile-green', hint: '내 문서함에 새 파일을 올리면 실행해요' },
]
const EVENT_VALUES: Record<TriggerKind, { value: EventValue; label: string; file?: boolean }[]> = {
  schedule: [],
  mail: [{ value: 'sender', label: '보낸 사람' }, { value: 'subject', label: '메일 제목' }, { value: 'body', label: '메일 본문' }],
  document: [{ value: 'file', label: '올린 파일', file: true }, { value: 'title', label: '파일 이름' }],
}
const TYPED = 'typed' // 받은 값 대신 직접 적기
const WEEKDAYS = ['월', '화', '수', '목', '금', '토', '일'] // 서버 weekday(): 0=월

export function TriggerSettings({ workflowId, fields, released, canEdit }: { workflowId: string; fields: FieldDef[]; released: boolean; canEdit: boolean }) {
  const t = useT()
  const q = useQuery({ queryKey: ['workflow', workflowId, 'triggers'], queryFn: () => workflowApi.triggers(workflowId) })
  return (
    <div className="space-y-3">
      {!released && <p className="rounded-lg bg-warning/12 px-3 py-2 text-xs text-warning">{t('트리거는 게시한 버전으로 돌아요. 아직 게시 전이라 켜 두어도 실행되지 않아요.')}</p>}
      <QueryStatus query={q} />
      {q.isSuccess && KINDS.map((k) => (
        <TriggerCard key={k.kind} meta={k} workflowId={workflowId} fields={fields} canEdit={canEdit} row={q.data.find((t) => t.kind === k.kind)} />
      ))}
    </div>
  )
}

function TriggerCard({ meta, workflowId, fields, row, canEdit }: {
  meta: (typeof KINDS)[number]; workflowId: string; fields: FieldDef[]; row: WorkflowTriggerRow | undefined; canEdit: boolean
}) {
  const t = useT()
  const qc = useQueryClient()
  const c = row?.configuration ?? {}
  const [enabled, setEnabled] = useState(row?.enabled ?? false)
  const [time, setTime] = useState(c.time ?? '')
  const [weekdays, setWeekdays] = useState<number[]>(c.weekdays ?? [])
  const [lastDay, setLastDay] = useState(c.last_day_of_month ?? false)
  const [sender, setSender] = useState(c.sender ?? '')
  const [subject, setSubject] = useState(c.subject ?? '')
  const [fileName, setFileName] = useState(c.file_name ?? '')
  const [values, setValues] = useState(() => fromScalars(c.inputs))
  const schedule = meta.kind === 'schedule'
  // 입력마다 받은 메일·문서에서 고를 수 있는 값: 파일 칸에는 파일만, 글 칸에는 글만. 처음 켜면 첫 파일 칸에 올린 파일, 첫 글 칸에 메일 본문이 들어간다
  const choices = (f: FieldDef) => EVENT_VALUES[meta.kind].filter((v) => (f.type === 'file' ? v.file : f.type === 'string' && !v.file))
  const [picked, setPicked] = useState<Record<string, EventValue | undefined>>(() => {
    if (c.event_inputs) return c.event_inputs
    const first = fields.find((f) => (meta.kind === 'mail' ? f.type === 'string' : meta.kind === 'document' && f.type === 'file'))
    return first ? { [first.key]: meta.kind === 'mail' ? 'body' : 'file' } : {}
  })
  const eventInputs = Object.fromEntries(fields.flatMap((f) => (choices(f).some((v) => v.value === picked[f.key]) ? [[f.key, picked[f.key]!]] : [])))
  const typed = fields.filter((f) => !eventInputs[f.key]) // 직접 적는 값
  // 자동 실행에 넣을 글은 비워 둘 수 있다 (서버도 막지 않는다)
  const ready = schedule ? /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(time)
    : inputsReady(typed.filter((f) => f.type !== 'string'), values) && (meta.kind === 'document' || !!(sender.trim() || subject.trim()))

  const save = useMutation({
    mutationFn: () => workflowApi.saveTrigger(workflowId, meta.kind, {
      enabled,
      inputs: toScalars(typed, values),
      ...(schedule ? { time, weekdays: lastDay ? [] : weekdays, last_day_of_month: lastDay }
        : { event_inputs: eventInputs, ...(meta.kind === 'mail' ? { sender: sender.trim(), subject: subject.trim() } : { file_name: fileName.trim() }) }),
    }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['workflow', workflowId, 'triggers'] })
      qc.invalidateQueries({ queryKey: ['workflows'] })
      toast.success(enabled ? t('{name} 트리거를 켜서 저장했어요.', { name: t(meta.label) }) : t('{name} 트리거를 꺼서 저장했어요.', { name: t(meta.label) }))
    },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const toggleDay = (d: number) => setWeekdays((w) => (w.includes(d) ? w.filter((x) => x !== d) : [...w, d].sort()))

  return (
    <section className="rounded-xl border bg-background p-3">
      <div className="flex items-center gap-3">
        <span aria-hidden className={cn('grid size-8 shrink-0 place-items-center rounded-lg text-white [&_svg]:size-4', meta.tile)}><meta.icon /></span>
        <div className="grid min-w-0 flex-1 leading-tight">
          <strong className="text-sm">{t(meta.label)}</strong>
          <small className="text-xs text-muted-foreground">
            {schedule && row?.enabled && row.next_run_at ? t('다음 실행 {time}', { time: formatTime(row.next_run_at) }) : t(meta.hint)}
          </small>
        </div>
        <Switch aria-label={t('{name} 트리거 켜기', { name: t(meta.label) })} checked={enabled} disabled={!canEdit} onCheckedChange={setEnabled} />
      </div>

      {!enabled && row?.enabled && canEdit && (
        <div className="mt-3 flex items-center justify-between gap-2 border-t pt-3 text-xs text-muted-foreground">
          {t('끈 상태로 저장해야 멈춰요.')}
          <Button size="sm" variant="outline" disabled={save.isPending} onClick={() => save.mutate()}>{t('끄고 저장')}</Button>
        </div>
      )}
      {enabled && <div className="mt-3 space-y-3 border-t pt-3">
        {schedule ? (
          <>
            <div className="space-y-1">
              <Label htmlFor={`${meta.kind}-time`}>{t('시각')}</Label>
              <Input id={`${meta.kind}-time`} type="time" className="w-36" value={time} disabled={!canEdit} onChange={(e) => setTime(e.target.value)} />
            </div>
            <div className="space-y-1.5">
              <Label>{t('요일')} <span className="text-xs font-normal text-muted-foreground">{t('고르지 않으면 매일')}</span></Label>
              <div className="flex flex-wrap gap-1">
                {WEEKDAYS.map((d, i) => (
                  <button key={d} type="button" disabled={!canEdit || lastDay} aria-pressed={weekdays.includes(i)} onClick={() => toggleDay(i)}
                    className={cn('size-8 rounded-md border text-xs disabled:opacity-50', weekdays.includes(i) && !lastDay ? 'border-primary bg-accent font-medium text-accent-foreground' : 'bg-surface-2 text-muted-foreground')}>
                    {t(d)}
                  </button>
                ))}
              </div>
            </div>
            <label className="flex items-center gap-2 text-sm">
              <Checkbox checked={lastDay} disabled={!canEdit} onCheckedChange={(v) => setLastDay(v === true)} />
              {t('매월 말일에만 (요일 대신)')}
            </label>
          </>
        ) : (
          <>
            {(meta.kind === 'mail'
              ? [{ id: 'sender', label: '보낸 사람', value: sender, set: setSender, example: '예: hana@example.com' },
                { id: 'subject', label: '제목에 들어갈 말', value: subject, set: setSubject, example: '예: 견적 요청' }]
              : [{ id: 'file-name', label: '파일 이름에 들어갈 말', value: fileName, set: setFileName, example: '예: 거래명세서' }]
            ).map((x) => (
              <div key={x.id} className="space-y-1">
                <Label htmlFor={`${meta.kind}-${x.id}`}>{t(x.label)}</Label>
                <Input id={`${meta.kind}-${x.id}`} maxLength={100} value={x.value} disabled={!canEdit} placeholder={t(x.example)} onChange={(e) => x.set(e.target.value)} />
              </div>
            ))}
            <p className="text-xs text-muted-foreground">{t(meta.kind === 'mail'
              ? '둘 중 하나는 적어 주세요. 둘 다 적으면 둘 다 맞는 메일에만 실행돼요. 저장한 뒤에 받은 메일부터 확인하고, 에이전트가 보낸 메일은 건너뛰어요.'
              : '비워 두면 새 파일마다 실행돼요. 저장한 뒤에 올린 파일부터, 다 읽고 나면 실행돼요.')}</p>
            {row?.enabled && c.notice && <p role="alert" className="rounded-lg bg-warning/12 px-3 py-2 text-xs text-warning">{c.notice}</p>}
            {row?.enabled && c.checked_at && <p className="text-xs text-muted-foreground">{t('메일함을 {time}에 확인했어요.', { time: formatTime(c.checked_at) })}</p>}
          </>
        )}
        {fields.length > 0 && (
          <div className="space-y-2">
            <div className="text-xs font-medium text-strong">{t('실행할 때 넣을 입력값')}</div>
            {fields.map((f) => (
              <div key={f.key} className="space-y-1.5">
                {choices(f).length > 0 && (
                  <>
                    <Label htmlFor={`${meta.kind}-from-${f.key}`}>{f.description || f.key}</Label>
                    <Select value={eventInputs[f.key] ?? TYPED} disabled={!canEdit} onValueChange={(v) => setPicked((all) => ({ ...all, [f.key]: v === TYPED ? undefined : v as EventValue }))}>
                      <SelectTrigger id={`${meta.kind}-from-${f.key}`} size="sm" className="w-full"><SelectValue /></SelectTrigger>
                      <SelectContent>
                        {choices(f).map((v) => <SelectItem key={v.value} value={v.value}>{t(v.label)}</SelectItem>)}
                        <SelectItem value={TYPED}>{t(f.type === 'file' ? '늘 같은 파일' : '직접 적기')}</SelectItem>
                      </SelectContent>
                    </Select>
                  </>
                )}
                {!eventInputs[f.key] && <RunInputFields fields={[f]} values={values} onChange={setValues} disabled={!canEdit} hideLabel={choices(f).length > 0} />}
              </div>
            ))}
          </div>
        )}
        {!schedule && !Object.keys(eventInputs).length && (
          <p className="rounded-lg bg-warning/12 px-3 py-2 text-xs text-warning">{t(meta.kind === 'mail'
            ? '지금은 메일 내용이 워크플로에 들어가지 않아요. ‘실행할 때 받을 값’에 글 칸을 추가하고 여기서 메일 본문을 골라 주세요.'
            : '지금은 올린 파일이 워크플로에 들어가지 않아요. ‘실행할 때 받을 값’에 파일 칸을 추가하고 여기서 올린 파일을 골라 주세요.')}</p>
        )}
        {canEdit && (
          <div className="flex justify-end">
            <Button size="sm" disabled={!ready || save.isPending} onClick={() => save.mutate()}>{save.isPending ? t('저장 중…') : t('저장')}</Button>
          </div>
        )}
      </div>}
    </section>
  )
}
