// 승인 카드(피그마 시안 U03·U04): 채팅 안 도구 승인·워크플로 실행 화면은 ApprovalCard,
// 승인함의 왼쪽 목록은 ApprovalListItem, 오른쪽 자세히 보기는 ApprovalDetail.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { FlaskConical, MessageSquare, PencilLine, ShieldCheck, TriangleAlert, Workflow } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCatalog, useMe } from '@/api/hooks'
import type { Approval, ApprovalOutcome, ApprovalStatus } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { useLang, useT, type Lang, type T } from '@/lib/i18n'
import { cn, errorMessage, formatTime } from '@/lib/utils'

const STATUS: Record<ApprovalStatus, { label: string; dot: string }> = {
  pending: { label: '대기', dot: 'bg-warning' },
  approved: { label: '승인됨', dot: 'bg-success' },
  rejected: { label: '거절됨', dot: 'bg-destructive' },
  timeout: { label: '시간 초과', dot: 'bg-muted-foreground' },
}

// 어디서 멈췄는지에 따라 아이콘 칸 색
const SOURCE: Record<Approval['source']['type'], { label: string; icon: ReactNode; tile: string }> = {
  chat: { label: '채팅', icon: <MessageSquare />, tile: 'bg-tile-violet' },
  test: { label: '테스트 채팅', icon: <FlaskConical />, tile: 'bg-tile-cyan' },
  workflow: { label: '워크플로', icon: <Workflow />, tile: 'bg-tile-green' },
}
const ARG_MAX = 300 // 값이 길면 이만큼만 보이고 '전체 보기'로 편다

const TABLE_ROWS = 8 // 표로 넘기는 값은 앞에서부터 이만큼만 보인다

// 도구 인자 이름 → 화면 말. 없는 이름은 그대로 보인다
const ARG_LABEL: Record<string, string> = {
  path: '파일', csv_path: 'CSV 파일', image_path: '그림 파일', sheet: '시트', to_sheet: '옮길 시트', range: '셀 범위', at: '시작 칸', cell: '칸',
  rows: '넣을 값', new_name: '새 이름', overwrite: '있던 파일 덮어쓰기', axis: '행·열', start: '시작 위치', count: '개수', query: '찾을 값', replacement: '바꿀 값',
  to: '받는 사람', cc: '참조', subject: '제목', body: '본문', title: '제목', message: '내용', send_at: '보낼 시각', notify_at: '알릴 시각',
  scheduled_action_id: '예약 번호', kind: '종류', due_at: '예정 시각',
  trigger: '알리는 때', deadline: '기한', business_days_before: '며칠 전 (영업일)', notify_time: '알릴 시간', delay_minutes: '몇 분 뒤',
}
// 정해진 값 중에서 고르는 인자 → 화면 말 (알림 예약의 trigger: 서버 core/tools/scheduled_actions.py 의 NotificationArgs)
const ARG_VALUE: Record<string, Record<string, string>> = {
  trigger: { before_deadline: '기한 며칠 전', at_time: '정한 시각', after_minutes: '몇 분 뒤', run_complete: '이 실행이 끝났을 때' },
}

function showValue(value: unknown, t: T) {
  if (typeof value === 'string') return value
  if (typeof value === 'boolean') return value ? t('예') : t('아니요')
  if (Array.isArray(value) && value.every((v) => typeof v !== 'object')) return value.join(', ')
  return JSON.stringify(value, null, 2)
}

export function StatusPill({ status }: { status: ApprovalStatus }) {
  const t = useT()
  const s = STATUS[status]
  return (
    <span className="inline-flex shrink-0 items-center gap-1.5 rounded-full border bg-card px-2.5 py-0.5 text-xs font-medium">
      <i aria-hidden className={cn('size-1.5 rounded-full', s.dot)} />{t(s.label)}
    </span>
  )
}

export function SourceIcon({ approval, size = 'md' }: { approval: Approval; size?: 'md' | 'lg' }) {
  const s = SOURCE[approval.source.type]
  return (
    <span aria-hidden className={cn('grid shrink-0 place-items-center text-white', s.tile,
      size === 'lg' ? 'size-10 rounded-[10px] [&_svg]:size-5' : 'size-8 rounded-lg [&_svg]:size-4')}>
      {s.icon}
    </span>
  )
}

const meta = (a: Approval, t: T, lang: Lang) => `${t(SOURCE[a.source.type].label)} · ${a.source.name} · ${a.requester.name} · ${formatTime(a.created_at, lang)}`

// 도구 인자: 항목 이름 · 값. 긴 값은 접어 둔다. table 이면 시안 U04 의 '실행할 내용' 표 모양.
// 워크플로 승인 단계의 payload 는 제목·설명을 되풀이한 내부 값이라 보이지 않는다. 도구 승인만 넘길 인자를 보인다
// 도구 승인 payload 의 모양은 서버 core/middleware/permission.py 의 _approval_request
type ToolPayload = { arguments?: Record<string, unknown>; editable?: Record<string, { max_length: number | null }>; edits?: Record<string, string>; effect?: string; destructive?: boolean; content?: { risk_names?: string[]; checked?: boolean } | null
  preview?: { title: string; items: Record<string, unknown>; note?: string | null } | null } // preview: 바뀌기 전 값·취소할 예약 (서버 contracts.py 의 ApprovalPreview)
const toolOf = (a: Approval): ToolPayload => (a.kind === 'tool' ? a.payload : {})
const argsOf = (a: Approval) => ({ ...toolOf(a).arguments, ...toolOf(a).edits }) // 고쳐서 승인했으면 실제로 실행한 값

// 승인하면 무엇이 달라지는지, 되돌릴 수 있는지. 보낼 글에서 걸린 것이 있으면 같이 알린다
function Impact({ approval }: { approval: Approval }) {
  const t = useT()
  const { effect, destructive, content } = toolOf(approval)
  if (approval.status !== 'pending') return null
  const lines = [
    destructive ? t('있던 내용을 덮어쓰거나 지울 수 있고, 되돌릴 수 없어요. 대상이 맞는지 확인해 주세요.')
      : effect === 'send' ? t('보낸 뒤에는 되돌릴 수 없어요. 받는 사람과 내용을 확인해 주세요.')
        : effect === 'write' ? t('승인하면 자료를 새로 만들거나 바꿔요. 대상이 맞는지 확인해 주세요.') : null,
    content?.risk_names?.length ? t('보낼 글에서 주의할 내용이 나왔어요: {names}', { names: content.risk_names.join(', ') }) : null,
    content?.checked === false ? t('보낼 글을 모두 검사하지는 못했어요. 직접 확인해 주세요.') : null,
  ].filter((line) => line !== null)
  if (!lines.length) return null
  return (
    <div className={cn('flex gap-2 rounded-lg px-3 py-2 text-[13px]', destructive ? 'bg-destructive/10 text-destructive' : 'bg-warning/10 text-warning')}>
      <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
      <div className="grid gap-0.5">{lines.map((line) => <p key={line}>{line}</p>)}</div>
    </div>
  )
}

// 승인을 요청할 때 읽어 둔 지금 상태
function Preview({ approval }: { approval: Approval }) {
  const { preview } = toolOf(approval)
  if (!preview) return null
  return (
    <div className="grid gap-2.5">
      <h3 className="text-xs text-muted-foreground">{preview.title}</h3>
      <ArgList args={preview.items} />
      {preview.note && <p className="text-[13px] text-muted-foreground">{preview.note}</p>}
    </div>
  )
}

// 표로 넘기는 값(엑셀에 쓸 행들)
const isTable = (value: unknown): value is unknown[][] => Array.isArray(value) && value.length > 0 && value.every(Array.isArray)
function ValueTable({ rows }: { rows: unknown[][] }) {
  const t = useT()
  return (
    <div className="overflow-x-auto">
      <table className="text-xs">
        <tbody>
          {rows.slice(0, TABLE_ROWS).map((row, i) => (
            <tr key={i}>{row.map((cell, j) => <td key={j} className="border px-2 py-1">{typeof cell === 'object' ? cell && JSON.stringify(cell) : String(cell)}</td>)}</tr>
          ))}
        </tbody>
      </table>
      <p className="mt-1 text-xs text-muted-foreground">
        {rows.length > TABLE_ROWS ? t('모두 {n}행 중 앞 {shown}행이에요.', { n: rows.length, shown: TABLE_ROWS }) : t('모두 {n}행이에요.', { n: rows.length })}
      </p>
    </div>
  )
}

function ArgList({ args, toolRow, table, edited }: { args: Record<string, unknown>; toolRow?: ReactNode; table?: boolean; edited?: Record<string, string> }) {
  const t = useT()
  const [open, setOpen] = useState<string[]>([])
  const entries = Object.entries(args).filter(([, value]) => value !== null && value !== undefined && value !== '' && !(Array.isArray(value) && !value.length))
  if (!entries.length && !toolRow) return null
  const rows = entries.map(([key, value]) => {
    const label = <span className={cn(!ARG_LABEL[key] && /^\w+$/.test(key) && 'font-mono text-xs')} title={key}>{ARG_LABEL[key] ? t(ARG_LABEL[key]) : key}{edited && key in edited && <span className="ml-1.5 text-xs text-accent-foreground">{t('고침')}</span>}</span>
    if (isTable(value)) return { key, label, value: <ValueTable rows={value} /> }
    const shown = ARG_VALUE[key]?.[String(value)]
    const text = shown ? t(shown) : showValue(value, t)
    const long = text.length > ARG_MAX && !open.includes(key)
    return { key, label, value: <>
      {long ? `${text.slice(0, ARG_MAX)}…` : text}
      {long && <button type="button" className="ml-1 text-xs font-semibold text-accent-foreground hover:underline" onClick={() => setOpen([...open, key])}>{t('전체 보기')}</button>}
    </> }
  })
  const all = toolRow ? [{ key: '__tool', label: <span>{t('도구', undefined, '하나')}</span>, value: toolRow }, ...rows] : rows
  return (
    <dl className={cn('grid grid-cols-[minmax(88px,auto)_minmax(0,1fr)] text-[13px]',
      table ? 'overflow-hidden rounded-xl border bg-card' : 'gap-x-4 gap-y-1.5 rounded-[10px] bg-surface-2 px-3.5 py-3')}>
      {all.map((r, i) => (
        <div key={r.key} className="contents">
          <dt className={cn('leading-5 text-muted-foreground', table && 'px-4 py-2.5', table && i > 0 && 'border-t')}>{r.label}</dt>
          <dd className={cn('min-w-0 whitespace-pre-wrap [overflow-wrap:anywhere]', table && 'px-4 py-2.5', table && i > 0 && 'border-t')}>{r.value}</dd>
        </div>
      ))}
    </dl>
  )
}

// 결정하기: 결정하면 바로 바꿔 보여 주고 목록·카드를 새로 받는다
function useDecision(initial: Approval) {
  const t = useT()
  // 같은 승인을 여러 곳(팝업·실행 패널·알림함)에서 보여도 한쪽에서 결정하면 모두 바뀌게 캐시 하나를 같이 본다
  const qc = useQueryClient()
  const approval = useQuery({ queryKey: ['approval', initial.id], queryFn: () => api.approvals.get(initial.id), initialData: initial, staleTime: Infinity }).data
  useEffect(() => { // 목록을 다시 받아 이미 결정된 걸 알았으면 캐시도 맞춘다
    const cur = qc.getQueryData<Approval>(['approval', initial.id])
    if (cur?.status === 'pending' && initial.status !== 'pending') qc.setQueryData(['approval', initial.id], initial)
  }, [initial, qc])
  const me = useMe().data
  const decider = approval.approver ?? approval.requester
  const canDecide = approval.status === 'pending' && me?.id === decider.id
  const editable = canDecide ? toolOf(approval).editable ?? {} : {} // 결정할 사람이 승인하면서 고칠 수 있는 인자 (서버 services/runs.py 의 _checked_edits)
  const decide = useMutation({
    mutationFn: ({ outcome, comment, edits }: { outcome: ApprovalOutcome; comment?: string; edits?: Record<string, string> }) =>
      api.approvals.decide(approval.id, { outcome, comment: comment || undefined, edits }),
    onSuccess: ({ approval: a, resumed }) => {
      qc.setQueryData(['approval', a.id], a)
      qc.invalidateQueries({ queryKey: ['approvals'] })
      toast.success(`${a.status === 'approved' ? (toolOf(a).edits ? t('고친 내용으로 승인했어요.') : t('승인했어요.')) : t('거절했어요.')}${resumed ? ` ${t('실행을 이어 가요.')}` : ''}`)
    },
    onError: (e) => toast.error(errorMessage(e)),
  })
  return { approval, decider, canDecide, editable, decide }
}

// 승인하면서 글 고치기 (메일 제목·본문 등 도구가 고쳐도 된다고 한 인자만). 고칠 수 없으면 아무것도 그리지 않는다
function EditButton({ approval, editable, decide }: Pick<ReturnType<typeof useDecision>, 'approval' | 'editable' | 'decide'>) {
  const t = useT()
  const args = argsOf(approval)
  const limit = (key: string) => editable[key].max_length ?? Infinity
  const fields = Object.keys(editable).filter((key) => typeof args[key] === 'string').sort((a, b) => limit(a) - limit(b)) // 짧은 칸(제목)부터
  const [draft, setDraft] = useState<Record<string, string> | null>(null)
  if (!fields.length) return null
  const changed = draft && fields.some((key) => draft[key] !== args[key])
  return (
    <>
      <Button variant="outline" disabled={decide.isPending} onClick={() => setDraft(Object.fromEntries(fields.map((key) => [key, String(args[key])])))}><PencilLine /> {t('내용 고치기')}</Button>
      <Dialog open={!!draft} onOpenChange={(open) => { if (!open) setDraft(null) }}>
        <DialogContent className="sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>{t('내용을 고쳐서 승인할까요?')}</DialogTitle>
            <DialogDescription>{t('승인하면 아래 내용 그대로 바로 실행돼요.')}</DialogDescription>
          </DialogHeader>
          {draft && fields.map((key) => {
            const max = editable[key].max_length ?? undefined
            const field = { id: `approval-${approval.id}-${key}`, value: draft[key], maxLength: max,
              onChange: (e: { target: { value: string } }) => setDraft({ ...draft, [key]: e.target.value }) }
            return (
              <div key={key} className="grid gap-1.5">
                <Label htmlFor={field.id}>{ARG_LABEL[key] ? t(ARG_LABEL[key]) : key}</Label>
                {max && max <= ARG_MAX ? <Input {...field} /> : <Textarea {...field} className="max-h-[45vh] min-h-48" />}
              </div>
            )
          })}
          <DialogFooter>
            <Button variant="outline" onClick={() => setDraft(null)}>{t('취소')}</Button>
            <Button disabled={decide.isPending || !draft || fields.some((key) => !draft[key].trim())}
              onClick={() => decide.mutate({ outcome: 'approved', edits: changed ? draft : undefined }, { onSuccess: () => setDraft(null) })}>
              {changed ? t('고친 내용으로 승인') : t('승인')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}

function ToolName({ name }: { name: string }) {
  const tools = useCatalog().data?.tools
  const display = tools?.find((t) => t.id === name)?.display_name
  return <>{display ?? name}{display && <code className="ml-1.5 text-xs text-muted-foreground">{name}</code>}</>
}

function DecidedLine({ approval }: { approval: Approval }) {
  const t = useT()
  const lang = useLang()
  if (!approval.decided_by) return null
  const who = { name: approval.decided_by.name, time: formatTime(approval.decided_at, lang) }
  return (
    <div className="grid gap-1.5 text-[13px]">
      <p className="text-muted-foreground">{toolOf(approval).edits ? t('{name} 님이 {time}에 내용을 고쳐서 승인했어요.', who) : t('{name} 님이 {time}에 결정했어요.', who)}</p>
      {approval.decision_comment && <p className="rounded-lg bg-surface-2 px-3 py-2 whitespace-pre-wrap [overflow-wrap:anywhere]">{t('사유: {text}', { text: approval.decision_comment })}</p>}
    </div>
  )
}

// 채팅 안·워크플로 실행 화면의 카드
export function ApprovalCard({ approval: initial, compact }: { approval: Approval; compact?: boolean }) {
  const t = useT()
  const lang = useLang()
  const { approval, decider, canDecide, editable, decide } = useDecision(initial)
  const [rejecting, setRejecting] = useState(false)
  const [comment, setComment] = useState('')
  const pending = approval.status === 'pending'

  return (
    <section className={cn('grid gap-3 rounded-2xl border bg-card', compact ? 'p-4' : 'p-5', pending && 'border-2 border-warning')}>
      <div className="flex items-start gap-3">
        <span aria-hidden className={cn('grid size-8 shrink-0 place-items-center rounded-lg text-white', pending ? 'bg-warning' : 'bg-surface-3 text-strong')}>
          <ShieldCheck className="size-4" />
        </span>
        <div className="grid min-w-0 flex-1 gap-0.5">
          <strong className="text-sm font-semibold">{approval.title}</strong>
          <span className="text-xs text-muted-foreground">
            {approval.tool_name && <>{approval.tool_name} · </>}{meta(approval, t, lang)}
          </span>
        </div>
        <StatusPill status={approval.status} />
      </div>
      {approval.reason && <p className="text-[13px] text-strong">{approval.reason}</p>}
      <Impact approval={approval} />
      <Preview approval={approval} />
      {toolOf(approval).preview && <h3 className="-mb-1 text-xs text-muted-foreground">{t('실행할 내용')}</h3>}
      <ArgList args={argsOf(approval)} edited={toolOf(approval).edits} />
      <DecidedLine approval={approval} />
      {(canDecide || pending) && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="min-w-0 flex-1 text-xs text-muted-foreground">
            {canDecide ? t(approval.approver ? '결정할 사람: {name}' : '결정할 사람: {name} (요청자 본인)', { name: decider.name }) : t('{name} 님의 결정을 기다리고 있어요.', { name: decider.name })}
          </span>
          {canDecide && <>
            <Button variant="ghost" onClick={() => setRejecting(true)} disabled={decide.isPending}>{t('거절')}</Button>
            <EditButton approval={approval} editable={editable} decide={decide} />
            <Button onClick={() => decide.mutate({ outcome: 'approved' })} disabled={decide.isPending}>{t('승인')}</Button>
          </>}
        </div>
      )}

      <Dialog open={rejecting} onOpenChange={setRejecting}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('이 요청을 거절할까요?')}</DialogTitle>
            <DialogDescription>{t('이 작업은 실행되지 않아요. 적은 사유는 요청한 사람도 볼 수 있어요.')}</DialogDescription>
          </DialogHeader>
          <Textarea placeholder={t('거절 사유 (선택, 요청한 사람도 볼 수 있어요)')} value={comment} onChange={(e) => setComment(e.target.value)} />
          <DialogFooter>
            <Button variant="outline" onClick={() => setRejecting(false)}>{t('취소')}</Button>
            <Button variant="destructive" disabled={decide.isPending}
              onClick={() => decide.mutate({ outcome: 'rejected', comment }, { onSuccess: () => setRejecting(false) })}>{t('거절하기')}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </section>
  )
}

// 대화 기록처럼 id 만 있을 때
export function ApprovalCardById({ id, compact }: { id: number; compact?: boolean }) {
  const { data } = useQuery({ queryKey: ['approval', id], queryFn: () => api.approvals.get(id) })
  return data ? <ApprovalCard approval={data} compact={compact} /> : null
}

// 승인함 왼쪽 목록 한 줄
export function ApprovalListItem({ approval, selected, onSelect }: { approval: Approval; selected: boolean; onSelect: () => void }) {
  const lang = useLang()
  return (
    <button type="button" onClick={onSelect} aria-pressed={selected}
      className={cn('grid w-full gap-2.5 rounded-2xl border bg-card p-4 text-left hover:border-input',
        selected && 'border-2 border-primary p-[15px] hover:border-primary')}>
      <span className="flex items-start gap-3">
        <SourceIcon approval={approval} />
        <span className="grid min-w-0 flex-1 gap-0.5">
          <strong className="truncate text-sm font-semibold">{approval.title}</strong>
          <span className="truncate text-xs text-muted-foreground">{approval.source.name} · {approval.requester.name} · {formatTime(approval.created_at, lang)}</span>
        </span>
        <StatusPill status={approval.status} />
      </span>
      {(approval.tool_name || approval.reason) && (
        <span className="truncate text-[13px] text-strong">{[approval.tool_name, approval.reason].filter(Boolean).join(' · ')}</span>
      )}
    </button>
  )
}

// 승인함 오른쪽 자세히 보기 (고른 건이 바뀌면 key 로 새로 그린다)
export function ApprovalDetail({ approval: initial }: { approval: Approval }) {
  const t = useT()
  const lang = useLang()
  const { approval, decider, canDecide, editable, decide } = useDecision(initial)
  const [comment, setComment] = useState('')

  return (
    <section className="flex min-h-0 flex-col overflow-hidden rounded-2xl border bg-card">
      <header className="flex items-start gap-3.5 border-b px-6 py-5">
        <SourceIcon approval={approval} size="lg" />
        <div className="grid min-w-0 flex-1 gap-1">
          <h2 className="text-lg font-bold tracking-tight">{approval.title}</h2>
          <p className="text-xs text-muted-foreground">
            {t(SOURCE[approval.source.type].label)} · {approval.source.name} · {t('요청자 {name}', { name: approval.requester.name })} · {formatTime(approval.created_at, lang)}
          </p>
        </div>
        <StatusPill status={approval.status} />
      </header>

      <div className="grid min-h-0 flex-1 content-start gap-5 overflow-auto px-6 py-5">
        {approval.reason && (
          <div className="flex gap-3 rounded-xl border border-warning bg-warning/5 px-4 py-3.5">
            <ShieldCheck className="mt-0.5 size-[18px] shrink-0 text-warning" aria-hidden />
            <div className="grid gap-1">
              <strong className="text-sm font-semibold">{t('왜 승인이 필요한가요?')}</strong>
              <p className="text-[13px] text-strong">{approval.reason}</p>
            </div>
          </div>
        )}
        <Impact approval={approval} />
        <Preview approval={approval} />
        <div className="grid gap-2.5">
          <h3 className="text-xs text-muted-foreground">{t('실행할 내용')}</h3>
          <ArgList table args={argsOf(approval)} edited={toolOf(approval).edits} toolRow={approval.tool_name ? <ToolName name={approval.tool_name} /> : undefined} />
          {!approval.tool_name && !Object.keys(argsOf(approval)).length && <p className="text-[13px] text-muted-foreground">{t('따로 넘길 값이 없어요.')}</p>}
        </div>
        <p className="text-xs text-muted-foreground">{t(approval.approver ? '결정할 사람: {name}' : '결정할 사람: {name} (요청자 본인)', { name: decider.name })}</p>
        <DecidedLine approval={approval} />
      </div>

      {canDecide && (
        <footer className="flex items-center gap-2.5 border-t bg-surface-2/60 px-5 py-3.5">
          <input value={comment} onChange={(e) => setComment(e.target.value)} placeholder={t('거절 사유 (선택, 요청한 사람도 볼 수 있어요)')} aria-label={t('거절 사유')}
            className="h-9 min-w-0 flex-1 rounded-lg border bg-card px-3 text-[13px] outline-none placeholder:text-muted-foreground focus:border-ring" />
          <Button variant="ghost" disabled={decide.isPending} onClick={() => decide.mutate({ outcome: 'rejected', comment })}>{t('거절')}</Button>
          <EditButton approval={approval} editable={editable} decide={decide} />
          <Button disabled={decide.isPending} onClick={() => decide.mutate({ outcome: 'approved' })}>{t('승인')}</Button>
        </footer>
      )}
      {approval.status === 'pending' && !canDecide && (
        <footer className="border-t px-6 py-3.5 text-[13px] text-muted-foreground">{t('{name} 님의 결정을 기다리고 있어요.', { name: decider.name })}</footer>
      )}
    </section>
  )
}
