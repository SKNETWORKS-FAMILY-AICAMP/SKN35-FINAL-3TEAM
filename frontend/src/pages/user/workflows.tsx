// 워크플로 목록: 자동 실행 결과(auto-results.tsx) + 검색·상태·트리거 거르기 + 표. 새로 만들기는 빈 워크플로를 바로 만들어 캔버스 편집기로 간다.
// 내 워크플로(GET /api/workflows)와 공유받은 워크플로(GET /api/workflows/shared)를 탭으로 나눈다.
// 줄 끝에서 바로 실행·복제·삭제한다. 실행하면 그 실행을 보는 화면으로 간다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Copy, Play, Plus, Search, Trash2, Workflow } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCan } from '@/api/hooks'
import type { FieldDef, WorkflowShareState } from '@/api/types'
import { RUN_STATUS_DOT, RUN_STATUS_LABEL, TRIGGER_LABEL, workflowApi, type TriggerKind, type WorkflowListItem, type WorkflowRunRow } from '@/api/workflows'
import { PageHeader, QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { CountTabs, StatusPill } from '@/features/agents/agent-tile'
import { AutoResults } from '@/features/workflow/auto-results'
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
  const { can } = useCan()
  const newWorkflow = useNewWorkflow()
  const qc = useQueryClient()
  const canDelete = can('workflows.delete')
  const remove = useMutation({
    mutationFn: (w: WorkflowListItem) => api.workflows.remove(w.id),
    onSuccess: (_, w) => {
      if (params.get('workflow') === w.id) setParams((p) => { p.delete('workflow'); p.delete('run'); return p }, { replace: true }) // 골라 둔 자동 실행 결과도 같이 지워졌다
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

      <AutoResults />

      <CountTabs className="mx-8 mb-4" value={tab} onChange={(k) => setParams((p) => { if (k === 'shared') p.set('tab', k); else p.delete('tab'); return p }, { replace: true })} tabs={[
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
          <Table heads={[t('이름'), t('상태'), t('공유'), t('마지막 실행'), t('수정')]} widths={['', 'w-32', `w-40 ${ROOMY}`, 'w-48', `w-36 ${WIDE}`]}
            empty={!rows.length && (all.length ? t('맞는 워크플로가 없어요.') : t('아직 워크플로가 없어요.'))}>
            {rows.map((w) => (
              <tr key={w.id} className="border-b last:border-b-0 hover:bg-surface-2/60">
                <NameCell id={w.id} name={w.name} sub={[t('{n}단계', { n: w.node_count }), ...(w.triggers.length ? w.triggers.map((k) => t(TRIGGER_LABEL[k])) : [t(TRIGGER_LABEL.manual)])].join(' · ')} />
                <td className="px-4 py-3">
                  {w.status === 'published' ? <StatusPill tone="success">{t('게시됨 v{n}', { n: w.latest_release_no ?? '' })}</StatusPill> : <StatusPill tone="muted">{t('초안')}</StatusPill>}
                </td>
                <td className={cn('px-4 py-3', ROOMY)}><ShareCell share={w.share} /></td>
                <RunCell run={w.last_run} />
                <td className={cn('px-4 py-3 text-strong', WIDE)}>{formatTime(w.updated_at)}</td>
                {actions(w, w)}
              </tr>
            ))}
          </Table>
        )}
        {tab === 'shared' && received.isSuccess && (
          <>
            <Table heads={[t('이름'), t('만든 사람'), t('공유 범위'), t('내 마지막 실행')]} widths={['', 'w-52', `w-32 ${ROOMY}`, 'w-48']}
              empty={!sharedRows.length && (received.data.length ? t('맞는 워크플로가 없어요.') : t('아직 공유받은 워크플로가 없어요.'))}>
              {sharedRows.map((w) => (
                <tr key={w.id} className="border-b last:border-b-0 hover:bg-surface-2/60">
                  <NameCell id={w.id} name={w.name} sub={`${t('{n}단계', { n: w.node_count })} · v${w.latest_release_no}`} />
                  <td className="px-4 py-3 text-strong">{[w.owner.name, w.owner.dept_name].filter(Boolean).join(' · ')}</td>
                  <td className={cn('px-4 py-3', ROOMY)}><StatusPill tone="primary">{t(SCOPE[w.scope])}</StatusPill></td>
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

// 표가 좁아지면 이름이 보이도록 덜 급한 칸부터 숨긴다
const ROOMY = 'hidden @4xl:table-cell'
const WIDE = 'hidden @5xl:table-cell'

function Table({ heads, widths, empty, children }: { heads: string[]; widths: string[]; empty: string | false; children: ReactNode }) {
  const t = useT()
  return (
    <div className="@container overflow-x-auto rounded-xl border bg-card">
      <table className="w-full min-w-[720px] table-fixed text-[13px]">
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
