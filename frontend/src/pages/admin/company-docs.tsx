// 관리자: 전사 문서 관리. 관리자 문서 API(/api/admin/knowledge/documents)에 scope=company 를 붙여 전사 문서만 다룬다.
// 직원 개인 문서·부서 문서는 이 화면에 나오지 않는다.
import { keepPreviousData, useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { LucideIcon } from 'lucide-react'
import { CircleOff, Download, FileCheck, Loader, Lock, RefreshCw, Search, Trash2, TriangleAlert, Upload } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { formatDate, documentsApi, type ManagedDoc, type ManagedDocPage } from '@/api/documents'
import { useConfirm } from '@/components/confirm-dialog'
import { PageHeader, Panel, QueryStatus } from '@/components/layout'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { UploadKnowledgeDialog } from '@/features/documents/upload-knowledge-dialog'
import { useT } from '@/lib/i18n'
import { cn, FILL_ROWS, FILL_TABLE, errorMessage } from '@/lib/utils'

const ALL = 'all'
// 서버 doc_version.status 값의 표시 이름 (모르는 값은 그대로 보인다)
const PARSE: Record<string, { label: string; tone: 'ok' | 'busy' | 'warn' | 'bad' }> = {
  processing: { label: '문서 읽는 중', tone: 'busy' }, ready: { label: '검색 반영', tone: 'ok' },
  partial: { label: '일부만 읽힘', tone: 'warn' }, failed: { label: '문서 읽기 실패', tone: 'bad' },
}
const parse = (s: string) => PARSE[s] ?? { label: s, tone: 'busy' as const }

export default function CompanyDocsPage() {
  const t = useT()
  const [category, setCategory] = useState<string>(ALL)
  const [text, setText] = useState('')
  const [status, setStatus] = useState<string>(ALL)
  const [selected, setSelected] = useState<number | null>(null)
  const [uploading, setUploading] = useState(false)
  const [deleteQueueOpen, setDeleteQueueOpen] = useState(false)
  const filter = { q: text.trim() || undefined, status: status === ALL ? undefined : status, category: category === ALL ? undefined : category }

  const q = useInfiniteQuery({
    queryKey: ['company-docs', filter],
    queryFn: ({ pageParam }) => documentsApi.companyDocs.list({ ...filter, before_id: pageParam }),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: (last) => last.next_before_id ?? undefined,
    placeholderData: keepPreviousData, // 분류·상태를 바꾸는 동안 숫자와 단추가 사라지지 않게
    refetchInterval: (query) => (query.state.data?.pages.some((p) => p.items.some((d) => d.status === 'processing')) ? 4000 : false),
  })
  const rows = q.data?.pages.flatMap((p) => p.items) ?? []
  const counts = q.data?.pages[0]?.counts ?? [] // 불러온 쪽만이 아니라 서버가 전부 센 값
  const categories = [...new Set(counts.map((c) => c.category))].sort()
  const current = rows.find((d) => d.id === selected) ?? rows[0] ?? null
  const count = (pred: (c: ManagedDocPage['counts'][number]) => boolean) => counts.filter(pred).reduce((sum, c) => sum + c.count, 0)

  return (
    <div>
      <PageHeader title={t('전사 문서')} description={t('전 직원이 보는 사내 문서를 올리고, AI 검색에 쓸지와 처리 상태를 관리해요. 검색에 반영된 문서는 에이전트가 답변 근거로 써요.')}>
        <Button variant="outline" onClick={() => setDeleteQueueOpen(true)}>{t('부서 문서 삭제 요청')}</Button>
        <Button onClick={() => setUploading(true)}><Upload />{t('전사 문서 올리기')}</Button>
      </PageHeader>
      <DepartmentDeleteQueue open={deleteQueueOpen} onOpenChange={setDeleteQueueOpen} />
      <div className="grid gap-4 px-8 pb-8">
        <div className="flex items-center gap-2 rounded-lg bg-muted px-3 py-2 text-[13px] text-muted-foreground">
          <Lock className="size-3.5 shrink-0" />
          {t('관리자는 전사 문서만 관리해요. 직원 개인 문서와 부서 문서는 이 목록에 나오지 않아요.')}
        </div>

        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <Stat icon={FileCheck} tile="bg-tile-blue" label={t('검색에 쓰는 중')} value={count((d) => d.enabled && d.status === 'ready')} hint={t('에이전트가 답변 근거로 써요')} />
          <Stat icon={CircleOff} tile="bg-tile-yellow" label={t('검색 꺼 둠')} value={count((d) => !d.enabled)} hint={t('목록엔 있지만 답변에 안 써요')} />
          <Stat icon={Loader} tile="bg-tile-orange" label={t('처리 중')} value={count((d) => d.status === 'processing')} hint={t('읽고 나누는 중이에요')} />
          <Stat icon={TriangleAlert} tile="bg-tile-pink" label={t('확인 필요')} value={count((d) => d.status === 'failed' || d.status === 'partial')} danger hint={t('처리 실패·일부만 읽힌 문서')} />
        </div>
        {q.data && <p className="-mt-2 text-xs text-muted-foreground">{t('전사 문서 {n}건', { n: q.data.pages[0]?.total_count ?? rows.length })}</p>}

        <div className="flex flex-wrap items-center gap-2">
          {categories.length > 0 && (
            <div className="flex flex-wrap gap-1 rounded-[10px] bg-surface-2 p-1">
              {[ALL, ...categories].map((c) => (
                <button key={c} type="button" onClick={() => setCategory(c)}
                  className={cn('rounded-lg px-3 py-1.5 text-[13px] text-strong hover:text-foreground', category === c && 'bg-card font-semibold text-foreground shadow-sm')}>
                  {c === ALL ? t('전체') : c} <span className="ml-0.5 text-xs font-normal text-muted-foreground">{count((d) => (c === ALL || d.category === c) && (status === ALL || d.status === status))}</span>
                </button>
              ))}
            </div>
          )}
          <div className="relative ml-auto">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input className="w-56 pl-8" placeholder={t('문서 이름·파일 이름')} value={text} onChange={(e) => setText(e.target.value)} />
          </div>
          <Select value={status} onValueChange={setStatus}>
            <SelectTrigger className="w-36"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>{t('모든 상태')}</SelectItem>
              {Object.entries(PARSE).map(([v, { label }]) => <SelectItem key={v} value={v}>{t(label)}</SelectItem>)}
            </SelectContent>
          </Select>
        </div>

        <QueryStatus query={q} />
        {q.data && (
          <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_340px]">
            <div className={cn('min-w-0 overflow-hidden rounded-xl border bg-card', rows.length >= FILL_ROWS && FILL_TABLE)}>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>{t('문서')}</TableHead><TableHead>{t('분류')}</TableHead><TableHead>{t('판')}</TableHead><TableHead>{t('등급')}</TableHead>
                    <TableHead>{t('검색 사용')}</TableHead><TableHead>{t('처리 상태')}</TableHead><TableHead>{t('등록일')}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map((d) => (
                    <TableRow key={d.id} onClick={() => setSelected(d.id)} data-state={current?.id === d.id ? 'selected' : undefined} className="cursor-pointer">
                      <TableCell className="w-full max-w-0 min-w-38">
                        <div className="flex items-center gap-3">
                          <FileTile name={d.file_name} />
                          <div className="min-w-0">
                            <div className="truncate font-semibold">{d.title}</div>
                            <div className="truncate text-xs text-muted-foreground">{d.owner_dept} · {d.file_name}</div>
                          </div>
                        </div>
                      </TableCell>
                      <TableCell>{d.category}</TableCell>
                      <TableCell className="tabular-nums">v{d.version}</TableCell>
                      <TableCell className="tabular-nums">{t('{n}등급', { n: d.security_grade })}</TableCell>
                      <TableCell><Badge variant={d.enabled ? 'outline' : 'secondary'}>{d.enabled ? t('켜짐') : t('꺼짐')}</Badge></TableCell>
                      <TableCell><ParseState status={d.status} />{d.hidden_passages > 0 && <div className="text-xs text-warning">{t('{n}곳 숨김', { n: d.hidden_passages })}</div>}</TableCell>
                      <TableCell className="text-muted-foreground tabular-nums">{formatDate(d.registered_at)}</TableCell>
                    </TableRow>
                  ))}
                  {!rows.length && (
                    <TableRow><TableCell colSpan={7} className="py-10 text-center text-muted-foreground">
                      {counts.length ? t('조건에 맞는 전사 문서가 없어요.') : t('아직 올린 전사 문서가 없어요.')}
                    </TableCell></TableRow>
                  )}
                </TableBody>
              </Table>
            </div>
            {current && <Detail doc={current} />}
          </div>
        )}
        {q.hasNextPage && (
          <div className="text-center"><Button variant="outline" onClick={() => q.fetchNextPage()} disabled={q.isFetchingNextPage}>{t('더 보기')}</Button></div>
        )}
      </div>
      <UploadKnowledgeDialog scope="company" open={uploading} onOpenChange={setUploading} />
    </div>
  )
}

function DepartmentDeleteQueue({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const t = useT()
  const qc = useQueryClient()
  const query = useQuery({ queryKey: ['department-delete-requests'], queryFn: documentsApi.departmentDeleteRequests.list, enabled: open })
  const finalize = useMutation({ mutationFn: documentsApi.departmentDeleteRequests.finalize,
    onSuccess: () => { toast.success(t('부서 문서를 최종 정리했어요.')); void qc.invalidateQueries({ queryKey: ['department-delete-requests'] }) },
    onError: (e) => toast.error(errorMessage(e)) })
  return <Dialog open={open} onOpenChange={onOpenChange}><DialogContent className="max-w-2xl">
    <DialogHeader><DialogTitle>{t('부서 문서 삭제 요청')}</DialogTitle><DialogDescription>{t('부서장이 요청한 문서를 확인하고 최종 정리할 수 있어요.')}</DialogDescription></DialogHeader>
    <QueryStatus query={query} />
    <ul className="max-h-[60vh] divide-y overflow-auto rounded-lg border">
      {query.data?.items.map((doc) => <li key={doc.id} className="flex items-center gap-3 p-3">
        <div className="min-w-0 flex-1"><p className="truncate text-sm font-semibold">{doc.title}</p><p className="text-xs text-muted-foreground">{doc.owner_dept} · {doc.file_name} · {t('{n}등급', { n: doc.security_grade })}</p></div>
        <Button size="sm" variant="destructive" disabled={finalize.isPending} onClick={() => {
          if (window.confirm(t("'{name}' 문서의 원본과 처리 결과를 최종 삭제할까요?", { name: doc.title }))) finalize.mutate(doc.id)
        }}>{t('최종 삭제')}</Button>
      </li>)}
      {query.data && !query.data.items.length && <li className="p-8 text-center text-sm text-muted-foreground">{t('대기 중인 삭제 요청이 없어요.')}</li>}
    </ul>
    <DialogFooter><Button variant="outline" onClick={() => onOpenChange(false)}>{t('닫기')}</Button></DialogFooter>
  </DialogContent></Dialog>
}

function Stat({ icon: Icon, tile, label, value, hint, danger }: { icon: LucideIcon; tile: string; label: string; value: number; hint?: string; danger?: boolean }) {
  const t = useT()
  return (
    <Panel className={cn('flex items-center gap-3.5 p-4', danger && value > 0 && 'border-destructive/60')}>
      <span aria-hidden className={cn('grid size-10 shrink-0 place-items-center rounded-[10px] text-white', tile)}><Icon className="size-5" /></span>
      <div className="min-w-0">
        <div className="text-xs text-strong">{label}</div>
        <div className={cn('text-xl font-bold tabular-nums', danger && value > 0 && 'text-destructive')}>{t('{n}건', { n: value })}</div>
        {hint && <div className="truncate text-xs text-muted-foreground">{hint}</div>}
      </div>
    </Panel>
  )
}

const FileTile = ({ name }: { name: string }) => (
  <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-surface-2 text-[10px] font-bold text-muted-foreground uppercase">
    {name.includes('.') ? name.split('.').pop()!.slice(0, 4) : 'FILE'}
  </span>
)

function ParseState({ status }: { status: string }) {
  const t = useT()
  const s = parse(status)
  return (
    <span className={cn('inline-flex items-center gap-1.5 text-[13px]', s.tone === 'bad' && 'text-destructive', s.tone === 'warn' && 'text-warning')}>
      <i className={cn('size-2 rounded-full', { ok: 'bg-success', busy: 'animate-pulse bg-primary', warn: 'bg-warning', bad: 'bg-destructive' }[s.tone])} />
      {t(s.label)}
    </span>
  )
}

function useDocAction<A>(fn: (a: A) => Promise<unknown>, done: string) {
  const t = useT()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      toast.success(t(done))
      qc.invalidateQueries({ queryKey: ['company-docs'] })
      qc.invalidateQueries({ queryKey: ['company-doc'] })
    },
    onError: (e) => toast.error(errorMessage(e)),
  })
}

function Detail({ doc: row }: { doc: ManagedDoc }) {
  const t = useT()
  const q = useQuery({
    queryKey: ['company-doc', row.id],
    queryFn: () => documentsApi.companyDocs.get(row.id),
    refetchInterval: (query) => ((query.state.data ?? row).status === 'processing' ? 4000 : false),
  })
  const doc = q.data ?? row
  const p = doc.parsing
  const toggle = useDocAction((enabled: boolean) => documentsApi.companyDocs.setEnabled(doc.id, enabled), doc.enabled ? '검색에서 뺐어요. 파일은 그대로 있어요.' : '다시 검색에 쓰도록 켰어요.')
  const retry = useDocAction(() => documentsApi.companyDocs.retry(doc.id), '다시 처리하도록 대기열에 넣었어요.')
  const [ask, askDialog] = useConfirm()
  // 지우면 이 문서를 고른 에이전트가 조용히 못 찾게 되므로, 누가 쓰는지 먼저 보여 주고 지운다 (주인에게는 서버가 알림을 보낸다)
  const remove = useDocAction(() => documentsApi.companyDocs.remove(doc.id), '문서를 삭제했어요.')
  const usage = useMutation({ mutationFn: () => documentsApi.companyDocs.usage(doc.id), onError: (e) => toast.error(errorMessage(e)) })
  const askRemove = async () => {
    const { agents, templates } = await usage.mutateAsync()
    const description = [
      t('원본과 검색 내용을 모두 지우고, 되돌릴 수 없어요.'),
      agents.length ? t('이 문서를 고른 에이전트 {n}개가 더는 찾지 못해요: {names}. 에이전트 주인에게 알림을 보내요.', { n: agents.length, names: agents.map((a) => `${a.name} (${a.owner.name})`).join(', ') })
        : t('이 문서를 따로 고른 에이전트는 없어요.'),
      templates.length ? t('추천 템플릿에서도 빠져요: {names}', { names: templates.map((x) => x.name).join(', ') }) : '',
    ].filter(Boolean).join(' ')
    if (await ask({ title: t("'{name}' 문서를 삭제할까요?", { name: doc.title }), description })) remove.mutate(undefined)
  }
  const accept = useDocAction(() => documentsApi.companyDocs.acceptPartial(doc.id), '읽힌 부분만 검색에 쓰도록 승인했어요.')

  return (
    // 카드 길이는 왼쪽 표와 같게 늘어나고 남는 높이는 내용 사이 간격으로 나눈다. 표가 아주 길면 내용이 스크롤을 따라온다
    <Panel className="p-4">
      <div className="grid gap-4 xl:sticky xl:top-4 xl:h-full xl:max-h-[32rem] xl:content-between">
        <div className="flex items-start gap-3">
          <FileTile name={doc.file_name} />
          <div className="min-w-0 flex-1">
            <h2 className="font-bold leading-snug">{doc.title}</h2>
            <div className="text-xs text-muted-foreground">v{doc.version} · {t('{date} 등록', { date: formatDate(doc.registered_at) })}</div>
          </div>
          <Badge variant={doc.enabled ? 'outline' : 'secondary'}>{doc.enabled ? t('검색 켜짐') : t('검색 꺼짐')}</Badge>
        </div>

        <dl className="grid grid-cols-[72px_1fr] gap-x-3 gap-y-1.5 text-[13px]">
          <dt className="text-muted-foreground">{t('분류')}</dt><dd>{doc.category}</dd>
          <dt className="text-muted-foreground">{t('담당 부서')}</dt><dd>{doc.owner_dept}</dd>
          <dt className="text-muted-foreground">{t('공개 범위')}</dt><dd>{t('전 직원')}</dd>
          <dt className="text-muted-foreground">{t('보안 등급')}</dt><dd>{t('{n}등급 이상 직원만 검색돼요', { n: doc.security_grade })}</dd>
          <dt className="text-muted-foreground">{t('파일')}</dt><dd className="truncate">{doc.file_name}</dd>
        </dl>

        <div className="grid gap-1.5 rounded-lg bg-muted p-3 text-xs">
          <div className="flex items-center gap-2">
            <ParseState status={doc.status} />
            {p?.pages != null && <span className="ml-auto text-muted-foreground">{t('{n}쪽', { n: p.pages })}{p.attempts > 1 ? ` · ${t('{n}번째 시도', { n: p.attempts })}` : ''}</span>}
          </div>
          {doc.status === 'partial' && p?.missing_pages.length ? <p className="text-warning">{t('못 읽은 쪽: {pages}', { pages: p.missing_pages.join(', ') })}</p> : null}
          {doc.hidden_passages > 0 && <p className="text-warning">{t('AI를 속이려는 글로 의심되는 {n}곳은 보안 검사가 숨겨서 검색과 답변에 쓰지 않아요. 원본을 받아 확인해 주세요.', { n: doc.hidden_passages })}</p>}
          {p?.error && <p className="break-words text-destructive">{p.error}</p>}
          <p className="text-muted-foreground">
            {doc.status === 'failed' ? t('문서를 읽지 못해 답변 근거로 쓰이지 않아요. 파일을 확인하고 다시 처리해 주세요.')
              : doc.status === 'partial' ? t('일부 쪽을 읽지 못했어요. 읽힌 부분만 쓸지 승인하거나 다시 처리해 주세요.')
              : doc.status === 'processing' ? t('읽고 나누는 중이에요. 끝나면 검색에 반영돼요.')
              : t('에이전트는 지금 판만 답변 근거로 써요.')}
          </p>
          {(doc.status === 'failed' || doc.status === 'partial') && (
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="outline" disabled={retry.isPending} onClick={() => retry.mutate(undefined)}><RefreshCw />{t('다시 처리')}</Button>
              {doc.status === 'partial' && <Button size="sm" variant="outline" disabled={accept.isPending} onClick={() => accept.mutate(undefined)}>{t('읽힌 부분만 쓰기')}</Button>}
            </div>
          )}
        </div>

        <div className="grid grid-cols-2 gap-2">
          <Button variant="outline" asChild><a href={documentsApi.companyDocs.fileUrl(doc.id, 'original')} download><Download />{t('원본')}</a></Button>
          <Button variant="outline" disabled={!['ready', 'partial'].includes(doc.status)} asChild={['ready', 'partial'].includes(doc.status)}>
            {['ready', 'partial'].includes(doc.status) ? <a href={documentsApi.companyDocs.fileUrl(doc.id, 'parsed')} download><Download />{t('문서 읽기 결과')}</a> : <span><Download />{t('문서 읽기 결과')}</span>}
          </Button>
        </div>
        <Button variant={doc.enabled ? 'outline' : 'default'} disabled={toggle.isPending} onClick={() => toggle.mutate(!doc.enabled)}>
          {doc.enabled ? t('검색에서 빼기') : t('검색에 다시 쓰기')}
        </Button>
        <Button variant="ghost" className="text-destructive hover:text-destructive" disabled={usage.isPending || remove.isPending} onClick={() => void askRemove().catch(() => undefined)}><Trash2 />{t('문서 삭제')}</Button>
      </div>
      {askDialog}
    </Panel>
  )
}

