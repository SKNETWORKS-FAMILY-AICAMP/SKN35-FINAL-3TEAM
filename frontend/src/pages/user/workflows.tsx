// 워크플로 목록 (피그마 시안 U08: 실행 통계 + 검색·상태·트리거 거르기 + 표). 새로 만들기는 빈 워크플로를 바로 만들어 캔버스 편집기로 간다.
// 내 워크플로(GET /api/workflows)와 공유받은 워크플로(GET /api/workflows/shared)를 탭으로 나눈다. 통계는 GET /api/workflows/stats (시험 실행 제외).
// 줄 끝에서 바로 실행·복제·삭제한다. 실행하면 그 실행을 보는 화면으로 간다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, Clock, Copy, Hourglass, Play, Plus, Search, Trash2, Workflow, type LucideIcon } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCan } from '@/api/hooks'
import type { FieldDef, WorkflowShareState } from '@/api/types'
import {
  formatSeconds, RUN_STATUS_DOT, RUN_STATUS_LABEL, TRIGGER_LABEL, workflowApi, type TriggerKind, type WorkflowListItem, type WorkflowRunRow, type WorkflowStats,
} from '@/api/workflows'
import { Panel, PageHeader, QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { CountTabs, StatusPill } from '@/features/agents/agent-tile'
import { RunDialog } from '@/features/workflow/run-dialog'
import { useCopyWorkflow } from '@/features/workflow/shared-workflow'
import { useNewWorkflow } from '@/features/workflow/use-new-workflow'
import { useT } from '@/lib/i18n'
import { cn, errorMessage, formatTime, SCOPE } from '@/lib/utils'
import { useConfirm } from '@/components/confirm-dialog'

type StatusFilter = 'all' | WorkflowListItem['status']
const STATUS_LABEL: Record<StatusFilter, string> = { all: '상태: 전체', published: '게시됨', draft: '초안' }
type TriggerFilter = 'all' | 'manual' | TriggerKind
const TRIGGER_FILTER: Record<TriggerFilter, string> = { all: '트리거: 전체', manual: '수동만', schedule: '예약', mail: '메일', document: '문서' }

type Runnable = { id: string; latest_release_no: number; inputs: FieldDef[] }

export default function WorkflowsPage() {
  const [ask, askDialog] = useConfirm()
  const t = useT()
  // 편집기도 같은 키로 목록을 읽는다 (같은 API라 모양이 같다)
  const q = useQuery({ queryKey: ['workflows'], queryFn: workflowApi.list })
  const received = useQuery({ queryKey: ['workflows', 'shared'], queryFn: workflowApi.shared })
  const [params, setParams] = useSearchParams()
  const tab: 'mine' | 'shared' = params.get('tab') === 'shared' ? 'shared' : 'mine'
  const navigate = useNavigate()
  const [running, setRunning] = useState<Runnable | null>(null)
  const copy = useCopyWorkflow()
  const stats = useQuery({ queryKey: ['workflows', 'stats'], queryFn: workflowApi.stats })
  const { can } = useCan()
  const newWorkflow = useNewWorkflow()
  const qc = useQueryClient()
  const canDelete = can('workflows.delete')
  const remove = useMutation({
    mutationFn: (w: WorkflowListItem) => api.workflows.remove(w.id),
    onSuccess: (_, w) => {
      qc.removeQueries({ queryKey: ['workflow', w.id] })
      void qc.invalidateQueries({ queryKey: ['workflows'] })
      void qc.invalidateQueries({ queryKey: ['approvals'] })
      toast.success(t("'{name}' 워크플로를 삭제했어요.", { name: w.name }))
    },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const [text, setText] = useState('')
  const [status, setStatus] = useState<StatusFilter>('all')
  const [trigger, setTrigger] = useState<TriggerFilter>('all')
  const all = q.data ?? []
  const word = text.trim().toLowerCase()
  const rows = all.filter((w) =>
    (!word || w.name.toLowerCase().includes(word))
    && (status === 'all' || w.status === status)
    && (trigger === 'all' || (trigger === 'manual' ? !w.triggers.length : w.triggers.includes(trigger))))
  const sharedRows = (received.data ?? []).filter((w) => !word || [w.name, w.owner.name, w.owner.dept_name].some((x) => x?.toLowerCase().includes(word)))

  // 줄 끝 단추: 실행(글자)·복제·삭제
  const actions = (w: { id: string; name: string; latest_release_no: number | null; inputs: FieldDef[] }, mine?: WorkflowListItem) => (
    <td className="px-3 py-3">
      <div className="flex items-center justify-end gap-1">
        {can('workflows.run') && (w.latest_release_no
          ? <Button size="sm" variant="outline" onClick={() => setRunning(w as Runnable)}><Play /> {t('실행')}</Button>
          : <span className="px-1 text-xs whitespace-nowrap text-muted-foreground">{t('게시하면 실행')}</span>)}
        {can('workflows.edit') && <Button variant="ghost" size="icon-sm" title={t('복제')} aria-label={t("'{name}' 복제", { name: w.name })} disabled={copy.isPending} onClick={() => copy.mutate(w.id)}><Copy className="text-muted-foreground" /></Button>}
        {mine && canDelete && <Button variant="ghost" size="icon-sm" title={t('워크플로 삭제')} aria-label={t("'{name}' 삭제", { name: w.name })}
          disabled={remove.isPending} onClick={async () => {
            if (await ask({ title: t('‘{name}’ 워크플로와 실행 기록을 삭제할까요?', { name: w.name }) })) remove.mutate(mine)
          }}><Trash2 className="text-muted-foreground" /></Button>}
      </div>
    </td>
  )

  return (
    <div className="mx-auto max-w-[1200px] pb-10">
      <PageHeader title={t('워크플로')} description={tab === 'shared' ? t('다른 직원이 공유한 워크플로예요. 내 권한으로 실행되고, 실행 기록은 나만 봐요') : t('여러 에이전트·도구를 순서대로 엮어 정해진 때에 자동으로 실행해요')}>
        {can('new.workflow') && <Button disabled={newWorkflow.isPending} onClick={() => newWorkflow.mutate()}><Plus /> {t('새 워크플로')}</Button>}
      </PageHeader>

      <div className="px-8 pb-5">
        <QueryStatus query={stats} kind="cards" />
        {stats.data && <StatsRow s={stats.data} />}
      </div>

      <CountTabs className="mx-8 mb-4" value={tab} onChange={(k) => setParams(k === 'shared' ? { tab: k } : {}, { replace: true })} tabs={[
        { key: 'mine', label: t('내 워크플로'), count: q.data?.length }, { key: 'shared', label: t('공유받은 워크플로'), count: received.data?.length },
      ]} />

      <div className="flex flex-wrap items-center gap-2 px-8 pb-4">
        <div className="relative w-full max-w-[300px]">
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <input value={text} onChange={(e) => setText(e.target.value)} placeholder={t('워크플로 검색')} aria-label={t('워크플로 검색')}
            className="h-9 w-full rounded-lg border bg-surface-2 pr-3 pl-9 text-[13px] outline-none placeholder:text-muted-foreground focus:border-ring" />
        </div>
        {tab === 'mine' && <><Select value={status} onValueChange={(v) => setStatus(v as StatusFilter)}>
          <SelectTrigger className="h-9 w-auto min-w-28 bg-card text-[13px]" aria-label={t('상태로 거르기')}><SelectValue /></SelectTrigger>
          <SelectContent>
            {(Object.keys(STATUS_LABEL) as StatusFilter[]).map((k) => <SelectItem key={k} value={k}>{t(STATUS_LABEL[k])}</SelectItem>)}
          </SelectContent>
        </Select>
        <Select value={trigger} onValueChange={(v) => setTrigger(v as TriggerFilter)}>
          <SelectTrigger className="h-9 w-auto min-w-28 bg-card text-[13px]" aria-label={t('트리거로 거르기')}><SelectValue /></SelectTrigger>
          <SelectContent>
            {(Object.keys(TRIGGER_FILTER) as TriggerFilter[]).map((k) => <SelectItem key={k} value={k}>{t(TRIGGER_FILTER[k])}</SelectItem>)}
          </SelectContent>
        </Select></>}
      </div>

      <div className="px-8">
        <QueryStatus query={tab === 'mine' ? q : received} />
        {tab === 'mine' && q.isSuccess && (
          <Table heads={[t('이름'), t('상태'), t('공유'), t('마지막 실행'), t('수정')]} widths={['', 'w-32', 'w-40', 'w-48', 'w-36']}
            empty={!rows.length && (all.length ? t('맞는 워크플로가 없어요.') : t('아직 워크플로가 없어요.'))}>
            {rows.map((w) => (
              <tr key={w.id} className="border-b last:border-b-0 hover:bg-surface-2/60">
                <NameCell id={w.id} name={w.name} sub={[t('{n}단계', { n: w.node_count }), ...(w.triggers.length ? w.triggers.map((k) => t(TRIGGER_LABEL[k])) : [t(TRIGGER_LABEL.manual)])].join(' · ')} />
                <td className="px-4 py-3">
                  {w.status === 'published' ? <StatusPill tone="success">{t('게시됨 v{n}', { n: w.latest_release_no ?? '' })}</StatusPill> : <StatusPill tone="muted">{t('초안')}</StatusPill>}
                </td>
                <td className="px-4 py-3"><ShareCell share={w.share} /></td>
                <RunCell run={w.last_run} />
                <td className="px-4 py-3 text-strong">{formatTime(w.updated_at)}</td>
                {actions(w, w)}
              </tr>
            ))}
          </Table>
        )}
        {tab === 'shared' && received.isSuccess && (
          <>
            <Table heads={[t('이름'), t('만든 사람'), t('공유 범위'), t('내 마지막 실행')]} widths={['', 'w-52', 'w-32', 'w-48']}
              empty={!sharedRows.length && (received.data.length ? t('맞는 워크플로가 없어요.') : t('아직 공유받은 워크플로가 없어요.'))}>
              {sharedRows.map((w) => (
                <tr key={w.id} className="border-b last:border-b-0 hover:bg-surface-2/60">
                  <NameCell id={w.id} name={w.name} sub={`${t('{n}단계', { n: w.node_count })} · v${w.latest_release_no}`} />
                  <td className="px-4 py-3 text-strong">{[w.owner.name, w.owner.dept_name].filter(Boolean).join(' · ')}</td>
                  <td className="px-4 py-3"><StatusPill tone="primary">{t(SCOPE[w.scope])}</StatusPill></td>
                  <RunCell run={w.last_run} />
                  {actions(w)}
                </tr>
              ))}
            </Table>
            <p className="mt-3 text-xs text-muted-foreground">{t('공유받은 워크플로는 고칠 수 없어요. 고쳐 쓰려면 복제해서 내 것으로 만들면 돼요. 예약·메일 자동 실행은 만든 사람의 것만 돌아요.')}</p>
          </>
        )}
      </div>
      {running && <RunDialog workflowId={running.id} releaseNo={running.latest_release_no} fields={running.inputs} onClose={() => setRunning(null)}
        onStarted={(runId) => navigate(`/workflows/${running.id}?run=${runId}`)} />}
      {askDialog}
    </div>
  )
}

function Table({ heads, widths, empty, children }: { heads: string[]; widths: string[]; empty: string | false; children: ReactNode }) {
  const t = useT()
  return (
    <div className="overflow-x-auto rounded-xl border bg-card">
      <table className="w-full min-w-[860px] table-fixed text-[13px]">
        <thead className="border-b bg-surface-2 text-xs text-muted-foreground">
          <tr>
            {heads.map((h, i) => <th key={h} className={cn('px-4 py-3 text-left font-normal', i === 0 && 'px-[18px]', widths[i])}>{h}</th>)}
            <th className="w-44 px-3 py-3"><span className="sr-only">{t('실행·복제·삭제')}</span></th>
          </tr>
        </thead>
        <tbody>
          {children}
          {empty && <tr><td colSpan={heads.length + 1} className="py-12 text-center text-muted-foreground">{empty}</td></tr>}
        </tbody>
      </table>
    </div>
  )
}

const NameCell = ({ id, name, sub }: { id: string; name: string; sub: string }) => (
  <td className="px-[18px] py-3">
    <Link to={`/workflows/${id}`} className="flex items-center gap-3">
      <span aria-hidden className="grid size-8 shrink-0 place-items-center rounded-lg bg-tile-violet text-white"><Workflow className="size-4" /></span>
      <span className="grid min-w-0 leading-tight">
        <span className="truncate text-sm font-medium text-foreground">{name}</span>
        <span className="truncate text-xs text-muted-foreground">{sub}</span>
      </span>
    </Link>
  </td>
)

function ShareCell({ share }: { share: WorkflowShareState }) {
  const t = useT()
  if (!share.approved && !share.pending) return <span className="text-xs text-muted-foreground">{t('나만')}</span>
  return (
    <div className="flex flex-wrap gap-1">
      {share.approved && <StatusPill tone="primary">{t('{scope} · v{n}', { scope: t(SCOPE[share.approved.scope]), n: share.approved.release_no })}</StatusPill>}
      {share.pending && <StatusPill tone="warning">{t('{scope} 승인 대기', { scope: t(SCOPE[share.pending.scope]) })}</StatusPill>}
    </div>
  )
}

function RunCell({ run }: { run: WorkflowRunRow | null }) {
  const t = useT()
  return (
    <td className="px-4 py-3">
      {run ? (
        <div className="grid leading-tight">
          <span className="inline-flex items-center gap-1.5 text-strong">
            <i aria-hidden className={cn('size-1.5 rounded-full', RUN_STATUS_DOT[run.status])} />
            {RUN_STATUS_LABEL[run.status] ? t(RUN_STATUS_LABEL[run.status]) : run.status}
            <span className="text-xs text-muted-foreground">· {TRIGGER_LABEL[run.trigger] ? t(TRIGGER_LABEL[run.trigger]) : run.trigger}</span>
          </span>
          <small className="text-xs text-muted-foreground">{formatTime(run.started_at)}</small>
        </div>
      ) : <span className="text-xs text-muted-foreground">{t('실행 전')}</span>}
    </td>
  )
}

// 통계 기간은 서버 설정(stats_days)이라 since 로 날짜 수를 거꾸로 센다
function StatsRow({ s }: { s: WorkflowStats }) {
  const t = useT()
  const [now] = useState(Date.now)
  const days = Math.max(1, Math.round((now - new Date(s.since).getTime()) / 86_400_000))
  const diff = s.total - s.previous_total
  return (
    <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
      <Stat icon={Play} tile="bg-tile-violet" label={t('최근 {n}일 실행', { n: days })} value={t('{n}회', { n: s.total })}
        hint={t('시험 실행 제외') + ' · ' + (diff === 0 ? t('직전 {n}일과 같음', { n: days }) : diff > 0 ? t('직전 {n}일보다 {c}회 많음', { n: days, c: Math.abs(diff) }) : t('직전 {n}일보다 {c}회 적음', { n: days, c: Math.abs(diff) }))} />
      <Stat icon={CheckCircle2} tile="bg-tile-green" label={t('성공률')} value={s.success_rate === null ? '-' : `${Math.round(s.success_rate * 100)}%`}
        hint={t('완료 {ok} · 실패 {fail}', { ok: s.by_status.completed ?? 0, fail: s.by_status.failed ?? 0 })} />
      <Stat icon={Clock} tile="bg-tile-blue" label={t('평균 걸린 시간')} value={formatSeconds(s.average_seconds, t)} hint={t('가장 오래 {time}', { time: formatSeconds(s.maximum_seconds, t) })} />
      <Stat icon={Hourglass} tile="bg-tile-orange" label={t('승인 대기')} value={t('{n}건', { n: s.pending_approvals })} warn={s.pending_approvals > 0}
        hint={s.oldest_approval_at ? t('가장 오래된 요청 {time}', { time: formatTime(s.oldest_approval_at) }) : t('기다리는 승인 없음')} />
    </div>
  )
}

function Stat({ icon: Icon, tile, label, value, hint, warn }: { icon: LucideIcon; tile: string; label: string; value: string; hint: string; warn?: boolean }) {
  return (
    <Panel className={cn('flex items-center gap-3.5 p-4', warn && 'border-warning/60')}>
      <span aria-hidden className={cn('grid size-10 shrink-0 place-items-center rounded-[10px] text-white', tile)}><Icon className="size-5" /></span>
      <div className="min-w-0">
        <div className="text-xs text-strong">{label}</div>
        <div className={cn('text-xl font-bold tabular-nums', warn && 'text-warning')}>{value}</div>
        <div className="truncate text-xs text-muted-foreground">{hint}</div>
      </div>
    </Panel>
  )
}
