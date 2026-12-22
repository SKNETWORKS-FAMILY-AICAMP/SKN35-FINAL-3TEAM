// 트리거 설정 (GET·PUT /api/workflows/:id/triggers). 예약·메일·문서 세 가지를 따로 켜고 저장한다.
// 서버 규칙: 예약은 시각(HH:MM) 필수, 메일·문서는 출처 필수, 요일과 매월 말일은 같이 못 고른다. 요일 0=월 … 6=일, 비우면 매일.
// 트리거는 최신 게시 버전으로 돈다 (게시 전이면 돌지 않는다). 메일·문서 이벤트는 event_id 가 입력에 자동으로 붙는다.
// 켠 트리거만 설정 칸을 펼친다 (시작 단계 설정 패널 안이라 좁다).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CalendarClock, FileText, Mail, type LucideIcon } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import type { FieldDef } from '@/api/types'
import { workflowApi, type TriggerKind, type WorkflowTriggerRow } from '@/api/workflows'
import { QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { useT } from '@/lib/i18n'
import { cn, errorMessage, formatTime } from '@/lib/utils'
import { fromScalars, toScalars } from './run-input-values'
import { RunInputFields } from './run-inputs'

const KINDS: { kind: TriggerKind; label: string; icon: LucideIcon; tile: string; hint: string }[] = [
  { kind: 'schedule', label: '예약', icon: CalendarClock, tile: 'bg-tile-blue', hint: '정한 시각마다 실행해요' },
  { kind: 'mail', label: '메일', icon: Mail, tile: 'bg-tile-orange', hint: '이 출처로 메일 이벤트가 오면 실행해요' },
  { kind: 'document', label: '문서', icon: FileText, tile: 'bg-tile-green', hint: '이 출처로 문서 이벤트가 오면 실행해요' },
]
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
  const [source, setSource] = useState(c.source ?? '')
  const [values, setValues] = useState(() => fromScalars(c.inputs))
  const schedule = meta.kind === 'schedule'
  const ready = schedule ? /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(time) : !!source.trim()

  const save = useMutation({
    mutationFn: () => workflowApi.saveTrigger(workflowId, meta.kind, {
      enabled,
      inputs: toScalars(fields, values),
      ...(schedule ? { time, weekdays: lastDay ? [] : weekdays, last_day_of_month: lastDay } : { source: source.trim() }),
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
          <div className="space-y-1">
            <Label htmlFor={`${meta.kind}-source`}>{t('이벤트 출처')}</Label>
            <Input id={`${meta.kind}-source`} maxLength={150} value={source} disabled={!canEdit} onChange={(e) => setSource(e.target.value)} />
            <p className="text-xs text-muted-foreground">{t('외부 시스템이 보내는 이벤트의 source 값과 똑같아야 실행돼요. 이벤트 ID는 입력값 event_id 로 자동으로 들어가요.')}</p>
          </div>
        )}
        {fields.length > 0 && (
          <div className="space-y-2">
            <div className="text-xs font-medium text-strong">{t('실행할 때 넣을 입력값')}</div>
            <RunInputFields fields={fields} values={values} onChange={setValues} disabled={!canEdit} />
          </div>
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
