// [hm] 관리자: 전사 문서 관리. 관리자 문서 API(/api/admin/knowledge/documents)에 scope=company 를 붙여 전사 문서만 다룬다.
// 직원 개인 문서·부서 문서는 이 화면에 나오지 않는다.
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { LucideIcon } from 'lucide-react'
import { CircleOff, Download, FileCheck, Loader, Lock, RefreshCw, Search, TriangleAlert, Upload } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { toast } from 'sonner'
import { formatDate, hmApi, type ManagedDoc } from '@/api/hm-docs'
import { PageHeader, Panel, QueryStatus } from '@/components/layout'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useT } from '@/lib/i18n'
import { cn, errorMessage } from '@/lib/utils'

const ALL = 'all'
// 서버 doc_version.status 값의 표시 이름 (모르는 값은 그대로 보인다)
const PARSE: Record<string, { label: string; tone: 'ok' | 'busy' | 'warn' | 'bad' }> = {
  processing: { label: '처리 중', tone: 'busy' }, ready: { label: '검색 반영', tone: 'ok' },
  partial: { label: '일부만 읽힘', tone: 'warn' }, failed: { label: '처리 실패', tone: 'bad' },
}
const parse = (s: string) => PARSE[s] ?? { label: s, tone: 'busy' as const }

export default function CompanyDocsPage() {
  const t = useT()
  const [category, setCategory] = useState<string>(ALL)
  const [text, setText] = useState('')
  const [status, setStatus] = useState<string>(ALL)
  const [selected, setSelected] = useState<number | null>(null)
  const [uploading, setUploading] = useState(false)
  const filter = { q: text.trim() || undefined, status: status === ALL ? undefined : status }

  const q = useInfiniteQuery({
    queryKey: ['company-docs', filter],
    queryFn: ({ pageParam }) => hmApi.companyDocs.list({ ...filter, before_id: pageParam }),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: (last) => last.next_before_id ?? undefined,
    refetchInterval: (query) => (query.state.data?.pages.some((p) => p.items.some((d) => d.status === 'processing')) ? 4000 : false),
  })
  const all = q.data?.pages.flatMap((p) => p.items) ?? []
  const categories = [...new Set(all.map((d) => d.category))].sort()
  const rows = all.filter((d) => category === ALL || d.category === category)
  const current = rows.find((d) => d.id === selected) ?? rows[0] ?? null
  const count = (pred: (d: ManagedDoc) => boolean) => all.filter(pred).length

  return (
    <div>
      <PageHeader title={t('전사 문서')} description={t('전 직원이 보는 사내 문서를 올리고, AI 검색에 쓸지와 처리 상태를 관리해요. 검색에 반영된 문서는 에이전트가 답변 근거로 써요.')}>
        <Button onClick={() => setUploading(true)}><Upload />{t('전사 문서 올리기')}</Button>
      </PageHeader>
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
        {q.hasNextPage && <p className="-mt-2 text-xs text-muted-foreground">{t('숫자는 지금까지 불러온 문서 기준이에요.')}</p>}

        <div className="flex flex-wrap items-center gap-2">
          {categories.length > 0 && (
            <div className="flex flex-wrap gap-1 rounded-[10px] bg-surface-2 p-1">
              {[ALL, ...categories].map((c) => (
                <button key={c} type="button" onClick={() => setCategory(c)}
                  className={cn('rounded-lg px-3 py-1.5 text-[13px] text-strong hover:text-foreground', category === c && 'bg-card font-semibold text-foreground shadow-sm')}>
                  {c === ALL ? t('전체') : c} <span className="ml-0.5 text-xs font-normal text-muted-foreground">{c === ALL ? all.length : count((d) => d.category === c)}</span>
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
          <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1fr)_340px]">
            <div>
              <div className="overflow-hidden rounded-xl border bg-card">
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
                        <TableCell className="w-full max-w-0">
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
                        <TableCell><ParseState status={d.status} /></TableCell>
                        <TableCell className="text-muted-foreground tabular-nums">{formatDate(d.registered_at)}</TableCell>
                      </TableRow>
                    ))}
                    {!rows.length && (
                      <TableRow><TableCell colSpan={7} className="py-10 text-center text-muted-foreground">
                        {all.length ? t('조건에 맞는 전사 문서가 없어요.') : t('아직 올린 전사 문서가 없어요.')}
                      </TableCell></TableRow>
                    )}
                  </TableBody>
                </Table>
              </div>
              {q.hasNextPage && (
                <div className="pt-4 text-center"><Button variant="outline" onClick={() => q.fetchNextPage()} disabled={q.isFetchingNextPage}>{t('더 보기')}</Button></div>
              )}
            </div>
            {current && <Detail doc={current} />}
          </div>
        )}
      </div>
      <UploadDialog open={uploading} onOpenChange={setUploading} categories={categories} />
    </div>
  )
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
    queryFn: () => hmApi.companyDocs.get(row.id),
    refetchInterval: (query) => ((query.state.data ?? row).status === 'processing' ? 4000 : false),
  })
  const doc = q.data ?? row
  const p = doc.parsing
  const toggle = useDocAction((enabled: boolean) => hmApi.companyDocs.setEnabled(doc.id, enabled), doc.enabled ? '검색에서 뺐어요. 파일은 그대로 있어요.' : '다시 검색에 쓰도록 켰어요.')
  const retry = useDocAction(() => hmApi.companyDocs.retry(doc.id), '다시 처리하도록 대기열에 넣었어요.')
  const accept = useDocAction(() => hmApi.companyDocs.acceptPartial(doc.id), '읽힌 부분만 검색에 쓰도록 승인했어요.')

  return (
    <Panel className="grid gap-4 p-4 xl:sticky xl:top-4">
      <div className="flex items-start gap-3">
        <FileTile name={doc.file_name} />
        <div className="min-w-0 flex-1">
          <h2 className="font-bold leading-snug">{doc.title}</h2>
          <div className="text-xs text-muted-foreground">v{doc.version} · {t('{date} 등록', { date: formatDate(doc.registered_at) })}</div>
        </div>
        <Badge variant={doc.enabled ? 'outline' : 'secondary'}>{doc.enabled ? t('검색 켜짐') : t('검색 꺼짐')}</Badge>
      </div>

      <dl className="grid grid-cols-[72px_1fr] gap-x-3 gap-y-1.5 text-[13px]">
        <dt className="text-muted-foreground">{t('분류')}</dt><dd>{doc.category}{doc.domain ? ` · ${doc.domain}` : ''}</dd>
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
        <Button variant="outline" asChild><a href={hmApi.companyDocs.fileUrl(doc.id, 'original')} download><Download />{t('원본')}</a></Button>
        <Button variant="outline" disabled={!['ready', 'partial'].includes(doc.status)} asChild={['ready', 'partial'].includes(doc.status)}>
          {['ready', 'partial'].includes(doc.status) ? <a href={hmApi.companyDocs.fileUrl(doc.id, 'parsed')} download><Download />{t('파싱 결과')}</a> : <span><Download />{t('파싱 결과')}</span>}
        </Button>
      </div>
      <Button variant={doc.enabled ? 'outline' : 'default'} disabled={toggle.isPending} onClick={() => toggle.mutate(!doc.enabled)}>
        {doc.enabled ? t('검색에서 빼기') : t('검색에 다시 쓰기')}
      </Button>
    </Panel>
  )
}

function UploadDialog({ open, onOpenChange, categories }: { open: boolean; onOpenChange: (o: boolean) => void; categories: string[] }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>{open && <UploadForm onClose={() => onOpenChange(false)} categories={categories} />}</DialogContent>
    </Dialog>
  )
}

// 열릴 때마다 새로 그려서 입력값이 비어 있게 한다
function UploadForm({ onClose, categories }: { onClose: () => void; categories: string[] }) {
  const t = useT()
  const [file, setFile] = useState<File | null>(null)
  const [title, setTitle] = useState('')
  const [category, setCategory] = useState('')
  const [grade, setGrade] = useState('')
  const upload = useDocAction(() => hmApi.companyDocs.upload({ file: file!, title, category: category.trim(), security_grade: Number(grade) }),
    '올렸어요. 처리가 끝나면 검색에 반영돼요.')
  const ready = !!file && !!category.trim() && Number(grade) >= 1
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (ready) upload.mutate(undefined, { onSuccess: onClose })
  }
  return (
        <form onSubmit={submit} className="grid gap-4">
          <DialogHeader>
            <DialogTitle>{t('전사 문서 올리기')}</DialogTitle>
            <DialogDescription>{t('공개 범위는 전 직원으로 정해져요. 분류·등급이 맞지 않으면 서버가 이유를 알려 줘요.')}</DialogDescription>
          </DialogHeader>
          <div className="grid gap-1.5">
            <Label htmlFor="hm-doc-file">{t('파일')}</Label>
            <Input id="hm-doc-file" type="file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor="hm-doc-title">{t('문서 이름 (비우면 파일 이름)')}</Label>
            <Input id="hm-doc-title" value={title} maxLength={255} onChange={(e) => setTitle(e.target.value)} />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div className="grid gap-1.5">
              <Label htmlFor="hm-doc-category">{t('분류')}</Label>
              <Input id="hm-doc-category" list="hm-doc-categories" value={category} onChange={(e) => setCategory(e.target.value)} />
              <datalist id="hm-doc-categories">{categories.map((c) => <option key={c} value={c} />)}</datalist>
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="hm-doc-grade">{t('보안 등급')}</Label>
              <Input id="hm-doc-grade" type="number" min={1} step={1} value={grade} onChange={(e) => setGrade(e.target.value)} />
            </div>
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>{t('취소')}</Button>
            <Button type="submit" disabled={!ready || upload.isPending}>{t('올리기')}</Button>
          </DialogFooter>
        </form>
  )
}
