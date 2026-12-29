// 문서함: 에이전트가 만든 내 문서 + 내가 볼 수 있는 부서·전사 문서를 한곳에. 묶음집(재생목록처럼 문서를 골라 모아 두기)도 여기서.
// 전체는 섞어서 최근 순, 범위를 고르면 그 범위의 규칙대로 정렬한다 (아래 RULES).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, Download, FileText, Info, Layers, ListPlus, Plus, Search, Share2, SlidersHorizontal, Trash2, Upload, Users, X } from 'lucide-react'
import { useState } from 'react'
import { useSearchParams } from 'react-router'
import { toast } from 'sonner'
import { formatDate, documentsApi, LIBRARY_SCOPE_LABEL, LIBRARY_SCOPES, type DocCollection, type LibraryItem, type LibraryScope, type ManagedDoc } from '@/api/documents'
import { ATTACHMENT_LIMIT, meApi } from '@/api/me'
import { PageHeader, Panel, QueryStatus } from '@/components/layout'
import { useCrumb } from '@/components/shell'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useMe } from '@/api/hooks'
import { ShareDocDialog, SharesOverviewDialog } from '@/features/documents/doc-shares'
import { UploadKnowledgeDialog } from '@/features/documents/upload-knowledge-dialog'
import { useT } from '@/lib/i18n'
import { cn, errorMessage } from '@/lib/utils'
import { useConfirm } from '@/components/confirm-dialog'

type View = 'all' | LibraryScope
const SCOPE_DOT: Record<LibraryScope, string> = { mine: 'bg-tile-violet', dept: 'bg-tile-orange', company: 'bg-tile-blue' }
const TILE = ['bg-tile-violet', 'bg-tile-green', 'bg-tile-blue', 'bg-tile-orange', 'bg-tile-pink', 'bg-tile-cyan', 'bg-tile-yellow'] // 묶음집 아이콘 색 (목록 순서대로)

// 범위별 정렬 규칙. 묶어 보이는 경우 group 이 제목 줄이 된다
const RULES: Record<View, { hint: string; short?: string; group?: (d: LibraryItem) => string; sort: (a: LibraryItem, b: LibraryItem) => number }> = {
  all: { hint: '모든 문서를 섞어서 최근에 바뀐 순서로 보여 줘요.', sort: (a, b) => b.updated_at.localeCompare(a.updated_at) },
  mine: { hint: '직접 올리거나 에이전트가 만든 문서를 최근 순서로 보여 줘요.', short: '최근 순', sort: (a, b) => b.updated_at.localeCompare(a.updated_at) },
  dept: { hint: '부서 문서를 담당 부서별로 묶고, 부서 안에서는 최근 순서로 보여 줘요.', short: '부서별 → 최근 순', group: (d) => d.owner ?? '부서 미상',
    sort: (a, b) => (a.owner ?? '').localeCompare(b.owner ?? '') || b.updated_at.localeCompare(a.updated_at) },
  company: { hint: '전사 문서를 분류별로 묶고, 분류 안에서는 이름 순서로 보여 줘요.', short: '분류별 → 이름 순', group: (d) => d.kind,
    sort: (a, b) => a.kind.localeCompare(b.kind) || a.title.localeCompare(b.title) },
}

export default function MyDocumentsPage() {
  const t = useT()
  const [params, setParams] = useSearchParams()
  const openId = params.get('c')
  const [text, setText] = useState('')
  const [view, setView] = useState<View>('all')
  const [uploadOpen, setUploadOpen] = useState(false)
  const [deptUpload, setDeptUpload] = useState(false)
  const [manageDept, setManageDept] = useState(false)
  const [sharesOpen, setSharesOpen] = useState(false)
  const head = !!useMe().data?.roles.includes('dept_head') // 부서장은 우리 부서 문서를 올릴 수 있다 (서버 DEPT_HEAD 역할)
  const library = useQuery({ queryKey: ['library', text.trim()], queryFn: () => documentsApi.library.list(text.trim()),
    refetchInterval: (query) => query.state.data?.items.some((item) => item.upload?.status === 'processing') ? 3000 : false })
  const everything = useQuery({ queryKey: ['library', ''], queryFn: () => documentsApi.library.list(''), enabled: !!openId }) // 묶음집 안 문서는 검색어와 상관없이
  const collections = useQuery({ queryKey: ['collections'], queryFn: documentsApi.collections.list })
  const opened = collections.data?.find((c) => c.id === openId) ?? null
  useCrumb(opened?.name)
  const open = (id: string | null) => setParams(id ? { c: id } : {})

  return (
    <div>
      <PageHeader title={t('문서함')}
        description={t('직접 올린 문서, 에이전트가 만든 문서, 읽을 수 있는 사내 문서를 한곳에서 봐요.')}>
        <Button variant="outline" onClick={() => setSharesOpen(true)}><Users />{t('공유 현황')}</Button>
        {head && <Button variant="outline" onClick={() => setDeptUpload(true)}><Upload />{t('부서 문서 올리기')}</Button>}
        {head && <Button variant="outline" onClick={() => setManageDept(true)}><FileText />{t('부서 문서 관리')}</Button>}
        <Button onClick={() => setUploadOpen(true)}><Upload />{t('문서 올리기')}</Button>
      </PageHeader>
      <SharesOverviewDialog open={sharesOpen} onOpenChange={setSharesOpen} />
      {head && <UploadKnowledgeDialog scope="dept" open={deptUpload} onOpenChange={setDeptUpload} />}
      {head && <DepartmentDocumentsDialog open={manageDept} onOpenChange={setManageDept} />}
      <UploadDocumentDialog open={uploadOpen} onOpenChange={setUploadOpen} onUploaded={() => {
        setUploadOpen(false)
        setText('')
        setView('mine')
        open(null)
      }} />
      <div className="grid items-start gap-4 px-8 pb-8 xl:grid-cols-[minmax(0,1fr)_300px]">
        <div className="grid min-w-0 gap-3">
          {opened ? (
            <CollectionView collection={opened} items={everything.data?.items ?? []} loading={everything.isPending} onBack={() => open(null)} />
          ) : (
            <Library query={library} text={text} setText={setText} collections={collections.data} view={view} setView={setView} />
          )}
        </div>
        <CollectionsPanel query={collections} openId={openId} onOpen={open} />
      </div>
    </div>
  )
}


type LibraryQuery = ReturnType<typeof useQuery<Awaited<ReturnType<typeof documentsApi.library.list>>>>
type CollectionsData = Awaited<ReturnType<typeof documentsApi.collections.list>>

function Library({ query, text, setText, collections, view, setView }: {
  query: LibraryQuery; text: string; setText: (t: string) => void; collections?: CollectionsData
  view: View; setView: (view: View) => void
}) {
  const t = useT()
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [adding, setAdding] = useState(false)
  const items = query.data?.items ?? []
  const counts = (v: View) => (v === 'all' ? items.length : items.filter((d) => d.scope === v).length)
  const views: View[] = ['all', ...LIBRARY_SCOPES]
  const rule = RULES[view]
  const rows = items.filter((d) => view === 'all' || d.scope === view).sort(rule.sort)
  const toggle = (key: string, on: boolean) => setSelected((s) => { const n = new Set(s); if (on) n.add(key); else n.delete(key); return n })
  const allOn = rows.length > 0 && rows.every((r) => selected.has(r.key))

  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex gap-1 rounded-[10px] bg-surface-2 p-1">
          {views.map((v) => (
            <button key={v} type="button" onClick={() => setView(v)} aria-pressed={view === v}
              className={cn('inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-[13px] text-strong hover:text-foreground', view === v && 'bg-card font-semibold text-foreground shadow-sm')}>
              {v !== 'all' && <i aria-hidden className={cn('size-1.5 rounded-full', SCOPE_DOT[v])} />}
              {v === 'all' ? t('전체') : t(LIBRARY_SCOPE_LABEL[v])} <span className="text-xs font-normal text-muted-foreground tabular-nums">{counts(v)}</span>
            </button>
          ))}
        </div>
        <div className="relative ml-auto">
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input className="h-9 w-64 bg-card pl-9" placeholder={t('문서 이름·부서·분류로 검색')} maxLength={200} value={text} onChange={(e) => setText(e.target.value)} />
        </div>
      </div>
      <div className="grid gap-2 rounded-[10px] bg-surface-2/60 px-3.5 py-2.5 text-xs text-strong">
        <p className="flex items-center gap-2"><SlidersHorizontal className="size-3.5 text-muted-foreground" aria-hidden />{t(rule.hint)}{view === 'all' && ` ${t('위에서 범위를 고르면 아래 규칙대로 정리돼요.')}`}</p>
        {view === 'all' && (
          <div className="flex flex-wrap gap-1.5">
            {(['mine', 'dept', 'company'] as const).map((v) => (
              <span key={v} className="inline-flex items-center gap-1.5 rounded-md border bg-card px-2 py-1">
                <i aria-hidden className={cn('size-1.5 rounded-full', SCOPE_DOT[v])} /><b className="font-semibold">{t(LIBRARY_SCOPE_LABEL[v])}</b>
                <span className="text-muted-foreground">{t(RULES[v].short!)}</span>
              </span>
            ))}
          </div>
        )}
      </div>

      <QueryStatus query={query} />
      {query.data && (
        <div className="overflow-hidden rounded-xl border bg-card">
          <div className="flex items-center gap-3 border-b bg-surface-2/60 px-4 py-2.5 text-xs text-muted-foreground">
            <Checkbox checked={allOn} onCheckedChange={(on) => setSelected(on ? new Set(rows.map((r) => r.key)) : new Set())} aria-label={t('모두 고르기')} />
            <span className="flex-1">{t('이름')}</span><span className="hidden w-20 sm:block">{t('범위')}</span><span className="w-24">{t('수정일')}</span>
            <span className="hidden w-32 lg:block">{t('담긴 묶음집')}</span><span className="w-24" />
          </div>
          <ul>
            {rows.map((d, i) => {
              const group = rule.group?.(d)
              const head = group !== undefined && (i === 0 || rule.group!(rows[i - 1]) !== group)
              return (
                <li key={d.key}>
                  {head && <div className="border-b bg-surface-2/40 px-4 py-1.5 text-xs font-semibold text-strong">{t(group)}</div>}
                  <Row item={d} checked={selected.has(d.key)} onCheck={(on) => toggle(d.key, on)} inside={collections?.filter((c) => c.item_keys.includes(d.key)).map((c) => c.name)} />
                </li>
              )
            })}
            {!rows.length && <li className="py-10 text-center text-sm text-muted-foreground">{text ? t('찾는 문서가 없어요.') : t('이 범위에는 문서가 없어요.')}</li>}
          </ul>
        </div>
      )}

      {selected.size > 0 && (
        <div className="sticky bottom-4 z-10 mx-auto flex w-fit items-center gap-3 rounded-xl border bg-popover py-2 pr-2 pl-4 shadow-lg">
          <span className="text-sm font-semibold">{t('{n}개 선택됨', { n: selected.size })}</span>
          <button type="button" className="text-[13px] text-muted-foreground hover:text-foreground" onClick={() => setSelected(new Set())}>{t('선택 해제')}</button>
          <Button size="sm" disabled={!collections} onClick={() => setAdding(true)}><ListPlus />{t('묶음집에 담기')}</Button>
        </div>
      )}
      <AddToCollection open={adding} onOpenChange={setAdding} keys={[...selected]} collections={collections ?? []} onDone={() => setSelected(new Set())} />
    </>
  )
}

function UploadDocumentDialog({ open, onOpenChange, onUploaded }: {
  open: boolean; onOpenChange: (open: boolean) => void; onUploaded: () => void
}) {
  const t = useT()
  const [file, setFile] = useState<File | null>(null)
  const qc = useQueryClient()
  const upload = useMutation({
    mutationFn: meApi.documentUploads.upload,
    onSuccess: () => {
      setFile(null)
      toast.success(t('문서를 올렸어요. 문서 읽기 상태는 내 문서에서 확인할 수 있어요.'))
      void qc.invalidateQueries({ queryKey: ['library'] })
      void qc.invalidateQueries({ queryKey: ['attachments'] })
      onUploaded()
    },
  })
  const fileError = file && (file.size === 0 || file.size > ATTACHMENT_LIMIT.maxBytes) ? t('비어 있지 않은 20MB 이하의 파일을 골라 주세요.') : null
  return <Dialog open={open} onOpenChange={(next) => {
    if (upload.isPending) return
    if (!next) { setFile(null); upload.reset() }
    onOpenChange(next)
  }}>
    <DialogContent>
      <DialogHeader>
        <DialogTitle>{t('문서 올리기')}</DialogTitle>
        <DialogDescription>{t('문서함에 개인 문서로 저장해요. 파일당 최대 20MB까지 올릴 수 있어요.')}</DialogDescription>
      </DialogHeader>
      <form className="grid gap-4" onSubmit={(event) => {
        event.preventDefault()
        if (file && !fileError && !upload.isPending) upload.mutate(file)
      }}>
        <div className="grid gap-2">
          <Label htmlFor="my-document-file">{t('파일')}</Label>
          <Input id="my-document-file" type="file" accept={ATTACHMENT_LIMIT.extensions.join(',')} disabled={upload.isPending}
            onChange={(event) => { setFile(event.target.files?.[0] ?? null); upload.reset() }} />
          {(fileError || upload.error) && <p role="alert" className="text-sm text-destructive">{fileError ?? errorMessage(upload.error)}</p>}
        </div>
        <DialogFooter>
          <Button type="button" variant="outline" disabled={upload.isPending} onClick={() => { setFile(null); upload.reset(); onOpenChange(false) }}>{t('취소')}</Button>
          <Button type="submit" disabled={!file || !!fileError || upload.isPending}>{upload.isPending ? t('올리는 중…') : t('올리기')}</Button>
        </DialogFooter>
      </form>
    </DialogContent>
  </Dialog>
}

function DepartmentDocumentsDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const t = useT()
  const qc = useQueryClient()
  const query = useQuery({ queryKey: ['dept-docs-managed'], queryFn: () => documentsApi.deptDocs.list() , enabled: open,
    refetchInterval: (q) => q.state.data?.items.some((d) => d.status === 'processing') ? 3000 : false })
  const setEnabled = useMutation({ mutationFn: ({ id, enabled }: { id: number; enabled: boolean }) => documentsApi.deptDocs.setEnabled(id, enabled),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ['dept-docs-managed'] }); void qc.invalidateQueries({ queryKey: ['library'] }) } })
  const retry = useMutation({ mutationFn: (id: number) => documentsApi.deptDocs.retry(id),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['dept-docs-managed'] }) })
  const requestDelete = useMutation({ mutationFn: (id: number) => documentsApi.deptDocs.requestDelete(id),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ['dept-docs-managed'] }); void qc.invalidateQueries({ queryKey: ['library'] }) } })
  return <Dialog open={open} onOpenChange={onOpenChange}><DialogContent className="sm:max-w-xl">
    <DialogHeader><DialogTitle>{t('부서 문서 관리')}</DialogTitle><DialogDescription>{t('관리하는 부서에 올라온 문서의 처리 상태와 공개 여부를 확인해요.')}</DialogDescription></DialogHeader>
    <QueryStatus query={query} />
    <ul className="max-h-[60vh] divide-y overflow-auto rounded-lg border">
      {query.data?.items.map((d: ManagedDoc) => <li key={d.id} className="grid gap-2.5 p-3">
        <div className="min-w-0"><p className="truncate text-sm font-semibold" title={d.title}>{d.title}</p><p className="text-xs text-muted-foreground">{d.owner_dept} · {UPLOAD_STATUS[d.status as keyof typeof UPLOAD_STATUS] ?? d.status} · {t('등급')} {d.security_grade}{d.delete_requested ? ` · ${t('관리자 삭제 확인 대기')}` : ''}{d.hidden_passages > 0 && ` · ${t('보안 검사로 {n}곳 숨김', { n: d.hidden_passages })}`}</p></div>
        <div className="flex flex-wrap items-center gap-2">
        <a className="mr-1 text-sm underline" href={documentsApi.deptDocs.fileUrl(d.id)} download>{t('원본 받기')}</a>
        {d.status === 'failed' || d.status === 'partial' ? <Button size="sm" variant="outline" disabled={retry.isPending} onClick={() => retry.mutate(d.id)}>{t('다시 읽기')}</Button> : null}
        {d.delete_requested ? <Button size="sm" variant="outline" disabled={setEnabled.isPending} onClick={() => setEnabled.mutate({ id: d.id, enabled: true })}>{t('삭제 요청 취소')}</Button> : <>
          <Button size="sm" variant="outline" disabled={setEnabled.isPending} onClick={() => setEnabled.mutate({ id: d.id, enabled: !d.enabled })}>{d.enabled ? t('검색에서 숨기기') : t('검색에 다시 공개')}</Button>
          <Button size="sm" variant="destructive" disabled={requestDelete.isPending} onClick={() => requestDelete.mutate(d.id)}>{t('관리자에게 삭제 요청')}</Button>
        </>}
        </div>
      </li>)}
      {query.data && !query.data.items.length && <li className="p-8 text-center text-sm text-muted-foreground">{t('관리할 부서 문서가 없어요.')}</li>}
    </ul>
    <DialogFooter><Button variant="outline" onClick={() => onOpenChange(false)}>{t('닫기')}</Button></DialogFooter>
  </DialogContent></Dialog>
}

const UPLOAD_STATUS = { processing: '문서 읽는 중', ready: '처리 완료', partial: '일부만 읽힘', failed: '문서 읽기 실패' }

function Row({ item: d, checked, onCheck, onRemove, inside }: { item: LibraryItem; checked?: boolean; onCheck?: (on: boolean) => void; onRemove?: () => void; inside?: string[] }) {
  const [ask, askDialog] = useConfirm()
  const t = useT()
  const qc = useQueryClient()
  const refreshUploads = () => { void qc.invalidateQueries({ queryKey: ['library'] }); void qc.invalidateQueries({ queryKey: ['attachments'] }) }
  const remove = useMutation({
    mutationFn: () => d.upload ? meApi.documentUploads.remove(d.upload.id) : documentsApi.library.remove(String(d.id)),
    onSuccess: () => { toast.success(t('문서를 지웠어요.')); refreshUploads(); void qc.invalidateQueries({ queryKey: ['collections'] }) },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const accept = useMutation({
    mutationFn: meApi.documentUploads.acceptPartial,
    onSuccess: refreshUploads,
    onError: (e) => toast.error(errorMessage(e)),
  })
  const [sharing, setSharing] = useState(false)
  const canShare = !!d.upload?.mine && d.upload.status === 'ready' // 서버: 내가 올린, 다 읽은 문서만 공유할 수 있다
  return (
    <div className={cn('flex items-center gap-3 border-b px-4 py-3 last:border-b-0 hover:bg-surface-2/50', checked && 'bg-accent/60 hover:bg-accent/60')}>
      {onCheck && <Checkbox checked={checked} onCheckedChange={(on) => onCheck(on === true)} aria-label={t('{title} 고르기', { title: d.title })} />}
      <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-surface-2"><FileText className="size-4 text-muted-foreground" /></span>
      <div className="min-w-0 flex-1">
        <div className="truncate text-sm font-semibold">{d.title}</div>
        <div className="truncate text-xs text-muted-foreground">
          {t(d.kind)}{d.owner ? ` · ${d.owner}` : ''}{d.has_customer_info ? ` · ${t('고객 정보 포함')}` : ''}
        </div>
        {d.upload && <div className="text-xs text-muted-foreground">
          {t(UPLOAD_STATUS[d.upload.status])}
          {d.upload.missing_pages.length > 0 && ` · ${t('누락 {pages}쪽', { pages: d.upload.missing_pages.join(', ') })}`}
          {d.upload.error && ` · ${d.upload.error}`}
          {d.upload.status === 'partial' && <Button size="sm" variant="link" disabled={accept.isPending}
            onClick={() => accept.mutate(d.upload!.id)}>{t('읽힌 부분 사용')}</Button>}
        </div>}
      </div>
      <span className="hidden w-20 sm:block"><ScopePill scope={d.scope} /></span>
      <span className="w-24 text-[13px] text-strong tabular-nums">{formatDate(d.updated_at)}</span>
      {inside !== undefined && (
        <span className="hidden w-32 truncate text-[13px] text-strong lg:block" title={inside.join(', ')}>
          {inside.length ? (inside.length > 1 ? t('{name} 외 {n}곳', { name: inside[0], n: inside.length - 1 }) : inside[0]) : <span className="text-muted-foreground">—</span>}
        </span>
      )}
      {inside === undefined && onCheck && <span className="hidden w-32 lg:block" />}
      <span className="flex w-24 justify-end gap-0.5">
        {canShare && !onRemove && (
          <Button size="icon-sm" variant="ghost" title={t('공유')} onClick={() => setSharing(true)}><Share2 /></Button>
        )}
        {(d.source === 'generated' || d.upload || (d.source === 'knowledge' && d.scope === 'dept')) && (
          <>
            <Button size="icon-sm" variant="ghost" asChild title={d.upload ? t('원본 내려받기') : d.file ? t('파일 내려받기') : t('PDF로 내려받기')}>
              <a href={d.upload ? meApi.documentUploads.downloadUrl(d.upload.id) : d.source === 'knowledge' && d.scope === 'dept' ? documentsApi.deptDocs.libraryFileUrl(Number(d.id)) : documentsApi.library.downloadUrl(String(d.id), 'pdf')} download><Download /></a>
            </Button>
            {!onRemove && d.source !== 'knowledge' && (
              <Button size="icon-sm" variant="ghost" title={t('지우기')} disabled={remove.isPending}
                onClick={async () => { if (await ask({ title: t("'{title}'을(를) 지울까요? 묶음집에서도 빠져요.", { title: d.title }) })) remove.mutate() }}><Trash2 /></Button>
            )}
          </>
        )}
        {onRemove && <Button size="icon-sm" variant="ghost" title={t('묶음집에서 빼기')} onClick={onRemove}><X /></Button>}
      </span>
      {askDialog}
      {canShare && <ShareDocDialog doc={sharing ? { id: d.upload!.id, title: d.title } : null} onOpenChange={setSharing} />}
    </div>
  )
}

function ScopePill({ scope }: { scope: LibraryScope | null }) {
  const t = useT()
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border bg-card px-2.5 py-0.5 text-xs text-strong">
      <i className={cn('size-1.5 rounded-full', scope ? SCOPE_DOT[scope] : 'bg-muted-foreground/50')} />
      {scope ? t(LIBRARY_SCOPE_LABEL[scope]) : t('사내')}
    </span>
  )
}

function useSaveCollection() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, ...b }: { id?: string; name: string; description: string | null; item_keys: string[] }) =>
      id ? documentsApi.collections.update(id, b) : documentsApi.collections.create(b),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['collections'] }),
    onError: (e) => toast.error(errorMessage(e)),
  })
}

function CollectionsPanel({ query, openId, onOpen }: { query: ReturnType<typeof useQuery<CollectionsData>>; openId: string | null; onOpen: (id: string | null) => void }) {
  const t = useT()
  const [creating, setCreating] = useState(false)
  const data = query.data
  return (
    <Panel className="grid gap-3 p-4 xl:sticky xl:top-4">
      <div className="flex items-center gap-2">
        <h2 className="text-base font-bold">{t('내 묶음집')}</h2>
        {data && <span className="text-xs text-muted-foreground tabular-nums">{data.length}</span>}
        <Button size="icon-sm" variant="outline" className="ml-auto" disabled={!data} onClick={() => setCreating(true)} title={t('새 묶음집')} aria-label={t('새 묶음집')}><Plus /></Button>
      </div>
      <p className="text-xs text-muted-foreground">{t('필요한 문서만 골라 재생목록처럼 모아 둬요.')}</p>
      <QueryStatus query={query} />
      {data && !data.length && <p className="text-xs text-muted-foreground">{t("문서를 고른 뒤 '묶음집에 담기'를 누르면 여기에 모여요.")}</p>}
      <ul className="grid gap-1">
        {data?.map((c, i) => (
          <li key={c.id}>
            <button type="button" onClick={() => onOpen(c.id)}
              className={cn('flex w-full items-center gap-3 rounded-[10px] px-2 py-2 text-left hover:bg-surface-2', openId === c.id && 'bg-surface-2')}>
              <span className={cn('grid size-10 shrink-0 place-items-center rounded-[10px] text-white', TILE[i % TILE.length])}><Layers className="size-[18px]" /></span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-semibold">{c.name}</span>
                <span className="block text-xs text-muted-foreground">{t('문서 {n}개', { n: c.item_keys.length })} · {formatDate(c.updated_at)}</span>
              </span>
            </button>
          </li>
        ))}
      </ul>
      <p className="flex gap-2 rounded-lg bg-surface-2/60 px-3 py-2.5 text-xs text-strong">
        <Info className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" aria-hidden />{t('묶음집은 문서를 복사하지 않고 연결만 해요. 문서를 지우거나 볼 권한이 없어지면 묶음집에서도 안 보여요.')}
      </p>
      <NameDialog open={creating} onOpenChange={setCreating} title="새 묶음집" withDocs onSave={(name, description, keys) => ({ name, description, item_keys: keys })}
        onSaved={(c) => onOpen(c.id)} />
    </Panel>
  )
}

function CollectionView({ collection: c, items, loading, onBack }: { collection: DocCollection; items: LibraryItem[]; loading: boolean; onBack: () => void }) {
  const [ask, askDialog] = useConfirm()
  const t = useT()
  const qc = useQueryClient()
  const save = useSaveCollection()
  const [renaming, setRenaming] = useState(false)
  const remove = useMutation({
    mutationFn: () => documentsApi.collections.remove(c.id),
    onSuccess: () => { toast.success(t('묶음집을 지웠어요. 문서는 그대로 있어요.')); qc.invalidateQueries({ queryKey: ['collections'] }); onBack() },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const byKey = new Map(items.map((d) => [d.key, d]))
  const missing = c.item_keys.filter((k) => !byKey.has(k)).length
  const pull = (key: string) => save.mutate({ id: c.id, name: c.name, description: c.description, item_keys: c.item_keys.filter((k) => k !== key) })

  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="ghost" onClick={onBack}><ArrowLeft />{t('전체 문서')}</Button>
        <div className="ml-auto flex gap-2">
          <Button size="sm" variant="outline" onClick={() => setRenaming(true)}>{t('이름 바꾸기')}</Button>
          <Button size="sm" variant="outline" disabled={remove.isPending}
            onClick={async () => { if (await ask({ title: t("'{name}' 묶음집을 지울까요? 안에 든 문서는 지워지지 않아요.", { name: c.name }) })) remove.mutate() }}><Trash2 />{t('묶음집 지우기')}</Button>
        </div>
      </div>
      <Panel className="flex items-center gap-4 p-4">
        <span className="grid size-12 shrink-0 place-items-center rounded-xl bg-primary/10 text-primary"><Layers className="size-6" /></span>
        <div className="min-w-0">
          <h2 className="truncate text-lg font-extrabold">{c.name}</h2>
          <div className="text-[13px] text-muted-foreground">{c.description ? `${c.description} · ` : ''}{t('문서 {n}개', { n: c.item_keys.length })} · {t('{date} 바뀜', { date: formatDate(c.updated_at) })}</div>
        </div>
      </Panel>
      {missing > 0 && !loading && (
        <p className="text-xs text-muted-foreground">{t('이제 볼 수 없는 문서 {n}개는 목록에서 빠졌어요 (지워졌거나 공개 범위·등급이 바뀐 문서).', { n: missing })}</p>
      )}
      <div className="overflow-hidden rounded-xl border bg-card">
        {loading && <div className="p-6 text-center text-sm text-muted-foreground">{t('불러오는 중…')}</div>}
        {!loading && c.item_keys.filter((k) => byKey.has(k)).map((k) => <Row key={k} item={byKey.get(k)!} onRemove={() => pull(k)} />)}
        {!loading && !c.item_keys.length && <div className="py-10 text-center text-sm text-muted-foreground">{t('아직 담긴 문서가 없어요. 전체 문서에서 골라 담아 보세요.')}</div>}
      </div>
      {askDialog}
      <NameDialog open={renaming} onOpenChange={setRenaming} title="묶음집 이름 바꾸기" initial={c}
        onSave={(name, description) => ({ id: c.id, name, description, item_keys: c.item_keys })} />
    </>
  )
}

type NameProps = {
  title: string; initial?: DocCollection
  withDocs?: boolean // 만들 때 담을 문서도 같이 고른다
  onSave: (name: string, description: string | null, keys: string[]) => { id?: string; name: string; description: string | null; item_keys: string[] }
  onSaved?: (c: DocCollection) => void
}

function NameDialog({ open, onOpenChange, ...props }: NameProps & { open: boolean; onOpenChange: (o: boolean) => void }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className={props.withDocs ? 'sm:max-w-2xl' : undefined}>{open && <NameForm {...props} onClose={() => onOpenChange(false)} />}</DialogContent>
    </Dialog>
  )
}

// 열릴 때마다 새로 그려서 처음 값으로 시작한다
function NameForm({ title, initial, withDocs, onSave, onSaved, onClose }: NameProps & { onClose: () => void }) {
  const t = useT()
  const save = useSaveCollection()
  const [name, setName] = useState(initial?.name ?? '')
  const [description, setDescription] = useState(initial?.description ?? '')
  const [keys, setKeys] = useState<string[]>([])
  return (
    <form className="grid gap-4" onSubmit={(e) => {
      e.preventDefault()
      if (!name.trim()) return
      save.mutate(onSave(name.trim(), description.trim() || null, keys), { onSuccess: (c) => { onClose(); onSaved?.(c) } })
    }}>
      <DialogHeader><DialogTitle>{t(title)}</DialogTitle><DialogDescription>{t('나만 보는 묶음이에요. 문서 권한은 바뀌지 않아요.')}</DialogDescription></DialogHeader>
      <div className="grid gap-1.5"><Label htmlFor="collection-name">{t('이름')}</Label><Input id="collection-name" value={name} maxLength={60} onChange={(e) => setName(e.target.value)} autoFocus /></div>
      <div className="grid gap-1.5"><Label htmlFor="collection-desc">{t('설명 (선택)')}</Label><Input id="collection-desc" value={description} maxLength={120} onChange={(e) => setDescription(e.target.value)} /></div>
      {withDocs && <DocPicker keys={keys} setKeys={setKeys} />}
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onClose}>{t('취소')}</Button>
        <Button type="submit" disabled={!name.trim() || save.isPending}>{t('저장')}</Button>
      </DialogFooter>
    </form>
  )
}

// 새 묶음집에 담을 문서 고르기: 범위(내 문서·부서·전사)로 거르고, 검색어는 고른 범위 안에서 제목·분류·부서를 찾는다
function DocPicker({ keys, setKeys }: { keys: string[]; setKeys: (k: string[]) => void }) {
  const t = useT()
  const [scope, setScope] = useState<View>('all')
  const [text, setText] = useState('')
  const library = useQuery({ queryKey: ['library', ''], queryFn: () => documentsApi.library.list('') })
  const items = library.data?.items ?? []
  const q = text.trim().toLowerCase()
  const shown = items.filter((d) => (scope === 'all' || d.scope === scope)
    && (!q || [d.title, d.kind, d.owner].some((x) => x?.toLowerCase().includes(q))))
    .sort(RULES[scope].sort)
  const toggle = (key: string, on: boolean) => setKeys(on ? [...keys, key] : keys.filter((k) => k !== key))
  return (
    <div className="grid gap-2">
      <div className="flex items-center justify-between">
        <Label>{t('담을 문서 (선택)')}</Label>
        <span className="text-xs text-muted-foreground">{keys.length ? t('{n}개 골랐어요', { n: keys.length }) : t('나중에 담아도 돼요')}</span>
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        {(['all', ...LIBRARY_SCOPES] as View[]).map((x) => (
          <button key={x} type="button" onClick={() => setScope(x)}
            className={cn('rounded-full border px-3 py-1 text-xs font-medium text-muted-foreground transition',
              scope === x && 'border-primary bg-accent/60 text-foreground')}>
            {x === 'all' ? t('전체') : t(LIBRARY_SCOPE_LABEL[x])}
            <span className="ml-1 tabular-nums opacity-70">{x === 'all' ? items.length : items.filter((d) => d.scope === x).length}</span>
          </button>
        ))}
        <div className="relative ml-auto w-52">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input className="h-8 pl-8 text-xs" placeholder={t('제목·분류·부서로 검색')} value={text} onChange={(e) => setText(e.target.value)} />
        </div>
      </div>
      <QueryStatus query={library} />
      {library.data && (
        <ul className="h-64 divide-y overflow-y-auto rounded-xl border">
          {shown.map((d) => (
            <li key={d.key}>
              <label className="flex cursor-pointer items-center gap-3 px-3 py-2 hover:bg-muted/40">
                <Checkbox checked={keys.includes(d.key)} onCheckedChange={(v) => toggle(d.key, v === true)} />
                <span className={cn('size-2 shrink-0 rounded-full', d.scope ? SCOPE_DOT[d.scope] : 'bg-muted')} />
                <span className="min-w-0 flex-1 truncate text-sm">{d.title}</span>
                <span className="shrink-0 text-xs text-muted-foreground">{[d.kind, d.owner].filter(Boolean).join(' · ')}</span>
              </label>
            </li>
          ))}
          {!shown.length && <li className="px-3 py-24 text-center text-sm text-muted-foreground">
            {q || scope === 'all' ? t('맞는 문서가 없어요.') : t(EMPTY_SCOPE[scope])}
          </li>}
        </ul>
      )}
    </div>
  )
}

const EMPTY_SCOPE: Record<LibraryScope, string> = {
  mine: '직접 올린 문서나 에이전트가 만든 문서가 아직 없어요.', company: '볼 수 있는 전사 문서가 없어요.',
  dept: '우리 부서에 올라온 문서가 아직 없어요.',
}

type AddProps = { keys: string[]; collections: DocCollection[]; onDone: () => void }

function AddToCollection({ open, onOpenChange, ...props }: AddProps & { open: boolean; onOpenChange: (o: boolean) => void }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>{open && <AddForm {...props} onClose={() => onOpenChange(false)} />}</DialogContent>
    </Dialog>
  )
}

function AddForm({ keys, collections, onDone, onClose }: AddProps & { onClose: () => void }) {
  const t = useT()
  const save = useSaveCollection()
  const [newName, setNewName] = useState('')
  const finish = (c: DocCollection, added: number) => {
    toast.success(added ? t("'{name}'에 {n}개를 담았어요.", { name: c.name, n: added }) : t("이미 '{name}'에 다 들어 있어요.", { name: c.name }))
    onClose()
    onDone()
  }
  const addTo = (c: DocCollection) => {
    const fresh = keys.filter((k) => !c.item_keys.includes(k))
    save.mutate({ id: c.id, name: c.name, description: c.description, item_keys: [...c.item_keys, ...fresh] }, { onSuccess: (saved) => finish(saved, fresh.length) })
  }
  return (
    <>
      <DialogHeader>
        <DialogTitle>{t('묶음집에 담기')}</DialogTitle>
        <DialogDescription>{t('고른 문서 {n}개를 담을 곳을 골라요. 이미 담긴 문서는 건너뛰어요.', { n: keys.length })}</DialogDescription>
      </DialogHeader>
      <ul className="grid max-h-64 gap-1 overflow-auto">
        {collections.map((c) => {
          const fresh = keys.filter((k) => !c.item_keys.includes(k)).length
          return (
            <li key={c.id}>
              <button type="button" disabled={save.isPending} onClick={() => addTo(c)}
                className="flex w-full items-center gap-3 rounded-lg border px-3 py-2 text-left hover:bg-muted disabled:opacity-50">
                <Layers className="size-4 text-primary" />
                <span className="min-w-0 flex-1 truncate text-sm font-semibold">{c.name}</span>
                <span className="text-xs text-muted-foreground tabular-nums">{c.item_keys.length} → {c.item_keys.length + fresh}</span>
              </button>
            </li>
          )
        })}
      </ul>
      <form className="flex gap-2" onSubmit={(e) => {
        e.preventDefault()
        if (newName.trim()) save.mutate({ name: newName.trim(), description: null, item_keys: keys }, { onSuccess: (c) => finish(c, keys.length) })
      }}>
        <Input placeholder={t('새 묶음집 이름')} value={newName} maxLength={60} onChange={(e) => setNewName(e.target.value)} />
        <Button type="submit" variant="outline" disabled={!newName.trim() || save.isPending}><Plus />{t('새로 만들어 담기')}</Button>
      </form>
      <DialogFooter><Button variant="ghost" onClick={onClose}>{t('닫기')}</Button></DialogFooter>
    </>
  )
}
