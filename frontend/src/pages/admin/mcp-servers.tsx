// 관리자: MCP 서버. 등록하면 서버가 연결해 도구 목록을 받아 오고, 켠 서버의 켠 도구만 빌더 '도구' 단계에 보인다.
// 주소·토큰은 화면에서 넣지 않는다. 운영자가 서버 환경변수(ARGUS_MCP_PROFILES)로 정해 둔 프로필 중에서 고른다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Clock, History, KeyRound, Pencil, Plug, Plus, RefreshCw, Settings2, Trash2, Zap } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { api } from '@/api/client'
import type { McpServer, McpServerSaveRequest, McpStatus, ToolEffect } from '@/api/types'
import { PageHeader, QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Sheet, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Switch } from '@/components/ui/switch'
import { McpHistoryDialog } from '@/features/admin/mcp-history-dialog'
import { useT } from '@/lib/i18n'
import { cn, errorMessage, formatTime, GRADES } from '@/lib/utils'
import { useConfirm } from '@/components/confirm-dialog'

const STATUS: Record<McpStatus, { label: string }> = {
  connected: { label: '연결됨' },
  unreachable: { label: '연결 안 됨' },
  unconfigured: { label: '설정 없음' },
  error: { label: '오류' },
  disabled: { label: '꺼짐' },
}
const TONE: Record<McpStatus, string> = {
  connected: 'bg-success/10 text-success',
  unreachable: 'bg-warning/10 text-warning',
  unconfigured: 'bg-destructive/10 text-destructive',
  error: 'bg-destructive/10 text-destructive',
  disabled: 'border bg-surface-2 text-muted-foreground',
}
const TILES = ['bg-tile-pink', 'bg-tile-yellow', 'bg-tile-orange', 'bg-tile-violet', 'bg-tile-blue', 'bg-tile-cyan', 'bg-tile-green']
const EFFECTS: { value: ToolEffect; label: string }[] = [
  { value: 'read', label: '읽기' }, { value: 'write', label: '쓰기 · 승인' }, { value: 'send', label: '발송 · 승인' },
]
const blank: McpServerSaveRequest = { id: '', label: '', profile: null, enabled: true, external: true, max_doc_grade: null, tools: [] }
const NO_DOCS = 'none' // max_doc_grade null
const failed = (s: McpServer) => s.enabled && s.status !== 'connected'
const toSave = (s: McpServer): McpServerSaveRequest => ({
  id: s.id, label: s.label, profile: s.profile, enabled: s.enabled, external: s.external, max_doc_grade: s.max_doc_grade,
  tools: s.tools.map(({ id, effect, enabled }) => ({ id, effect, enabled })),
})

function useInvalidate() {
  const qc = useQueryClient()
  return () => {
    qc.invalidateQueries({ queryKey: ['admin-mcp-servers'] })
    qc.invalidateQueries({ queryKey: ['catalog'] }) // 빌더 도구 목록이 바뀐다
  }
}

function ServerSheet({ server, onClose }: { server: McpServer | null; onClose: () => void }) {
  const t = useT()
  const invalidate = useInvalidate()
  const [form, setForm] = useState<McpServerSaveRequest>(server ? toSave(server) : blank)
  const isNew = !server
  const profiles = useQuery({ queryKey: ['admin-mcp-profiles'], queryFn: api.admin.mcpProfiles, enabled: !server?.builtin })
  const tool = (id: string) => form.tools?.find((x) => x.id === id)
  const [naming, setNaming] = useState<string | null>(null) // 이름·설명 칸을 펼친 도구
  const setTool = (id: string, patch: { effect?: ToolEffect; enabled?: boolean; display_name?: string; summary?: string }) =>
    setForm({ ...form, tools: form.tools?.map((x) => (x.id === id ? { ...x, ...patch } : x)) })
  const save = useMutation({
    mutationFn: () => (isNew ? api.admin.createMcpServer(form) : api.admin.updateMcpServer(server.id, form)),
    onSuccess: (s) => {
      invalidate()
      toast.success(failed(s) ? t("'{label}' 을 저장했어요. 연결은 실패했어요: {error}", { label: s.label, error: s.error ?? '' }) : t("'{label}' 을 저장했어요.", { label: s.label }))
      onClose()
    },
    onError: (e) => toast.error(errorMessage(e)),
  })

  return (
    <Sheet open onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-2xl">
        <SheetHeader className="border-b">
          <SheetTitle>{isNew ? t('MCP 서버 등록') : t('{label} 설정', { label: server.label })}</SheetTitle>
          <SheetDescription>{t('운영자가 정해 둔 프로필로 붙어요. 저장하면 서버에 연결해 도구 목록을 받아 와요.')}</SheetDescription>
        </SheetHeader>
        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-5">
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label>{t('서버 id')}</Label>
              <Input value={form.id} disabled={!isNew} placeholder={t('예: excel')} onChange={(e) => setForm({ ...form, id: e.target.value.trim() })} />
              <p className="text-xs text-muted-foreground">{t('도구 이름 앞에 붙어요 (excel__write_range). 등록 뒤에는 못 바꿔요.')}</p>
            </div>
            <div className="space-y-1.5">
              <Label>{t('이름')}</Label>
              <Input value={form.label} placeholder={t('예: 엑셀')} onChange={(e) => setForm({ ...form, label: e.target.value })} />
            </div>
            <div className="space-y-1.5 sm:col-span-2">
              <Label>{t('연결 프로필')}</Label>
              {server?.builtin ? (
                <p className="text-sm text-muted-foreground">{t('기본 서버의 주소·토큰은 서버 환경변수로 정해요.')}</p>
              ) : (
                <>
                  <Select value={form.profile ?? ''} onValueChange={(v) => setForm({ ...form, profile: v })}>
                    <SelectTrigger className="w-full"><SelectValue placeholder={t('프로필 고르기')} /></SelectTrigger>
                    <SelectContent>{profiles.data?.profiles.map((p) => <SelectItem key={p} value={p}>{p}</SelectItem>)}</SelectContent>
                  </Select>
                  <p className="text-xs text-muted-foreground">
                    {profiles.data && !profiles.data.profiles.length ? t('고를 수 있는 프로필이 없어요. 운영자에게 ARGUS_MCP_PROFILES 설정을 요청하세요.') : t('주소·토큰은 운영자가 서버 환경변수에 둔 값을 써요.')}
                  </p>
                </>
              )}
            </div>
          </div>
          <label className="flex items-center gap-3 rounded-xl border p-4">
            <Switch checked={form.enabled} onCheckedChange={(on) => setForm({ ...form, enabled: on })} />
            <span className="text-sm"><b>{t('켜기')}</b><br /><span className="text-muted-foreground">{t('끄면 이 서버의 도구가 빌더에서 빠지고, 이 도구를 넣은 에이전트는 다시 켤 때까지 실행되지 않아요.')}</span></span>
          </label>

          <div className="space-y-3 rounded-xl border p-4">
            <label className="flex items-center gap-3">
              <Switch checked={form.external} disabled={server?.builtin} onCheckedChange={(external) => setForm({ ...form, external })} />
              <span className="text-sm"><b>{t('회사 밖 서버')}</b><br /><span className="text-muted-foreground">
                {form.external ? t('도구로 보내는 내용에 사내 문서가 섞였는지 검사해요.') : t('사내 서버로 보고 문서 등급을 검사하지 않아요. 정말 사내에 있는 서버일 때만 끄세요.')}</span></span>
            </label>
            {form.external && (
              <div className="space-y-1.5">
                <Label>{t('보낼 수 있는 최고 문서 등급')}</Label>
                <Select value={form.max_doc_grade ? String(form.max_doc_grade) : NO_DOCS} disabled={server?.builtin}
                  onValueChange={(v) => setForm({ ...form, max_doc_grade: v === NO_DOCS ? null : Number(v) })}>
                  <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value={NO_DOCS}>{t('문서를 읽은 실행에서는 못 씀')}</SelectItem>
                    {GRADES.map((n) => <SelectItem key={n} value={String(n)}>{t('{n}등급 문서까지', { n })}</SelectItem>)}
                  </SelectContent>
                </Select>
              </div>
            )}
            {server?.builtin && <p className="text-xs text-muted-foreground">{t('기본 서버의 이 값은 배포 설정에서만 바꿔요.')}</p>}
          </div>

          {server && (
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <div className="font-semibold">{t('도구 {n}개', { n: server.tools.length })}</div>
                {server.error && <span className="text-xs text-destructive">{server.error}</span>}
              </div>
              <p className="text-xs text-muted-foreground">{t('효과는 도구 이름으로 짐작한 값이에요. 쓰기·발송이면 실행 전에 항상 승인을 받아요. 모르면 쓰기로 두세요.')}</p>
              <div className="overflow-hidden rounded-xl border">
                <ul className="divide-y">
                  {server.tools.map((tl) => (
                    <li key={tl.id} className={cn('flex flex-wrap items-center gap-3 px-4 py-2.5', !tool(tl.id)?.enabled && 'opacity-55')}>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-semibold">{tool(tl.id)?.display_name || tl.display_name} <code className="text-xs font-normal text-muted-foreground">{tl.id}</code></span>
                        <span className="block truncate text-xs text-muted-foreground">{tool(tl.id)?.summary || tl.summary || tl.description}</span>
                      </span>
                      {!server.builtin && (
                        <Button size="icon-sm" variant="ghost" aria-expanded={naming === tl.id} title={t('이름·설명 고치기')} aria-label={t('{name} 이름·설명 고치기', { name: tl.display_name })}
                          onClick={() => setNaming(naming === tl.id ? null : tl.id)}><Pencil /></Button>
                      )}
                      <Select value={tool(tl.id)?.effect} disabled={server.builtin} onValueChange={(v) => setTool(tl.id, { effect: v as ToolEffect })}>
                        <SelectTrigger className="w-32"><SelectValue /></SelectTrigger>
                        <SelectContent>{EFFECTS.map((e) => <SelectItem key={e.value} value={e.value}>{t(e.label)}</SelectItem>)}</SelectContent>
                      </Select>
                      <Switch aria-label={t('{name} 켜기', { name: tl.display_name })} checked={!!tool(tl.id)?.enabled} onCheckedChange={(on) => setTool(tl.id, { enabled: on })} />
                      {naming === tl.id && (
                        <div className="grid w-full gap-2 rounded-lg bg-surface-2 p-3">
                          <Input aria-label={t('직원에게 보일 이름')} placeholder={t('직원에게 보일 이름')} maxLength={100}
                            value={tool(tl.id)?.display_name ?? tl.display_name} onChange={(e) => setTool(tl.id, { display_name: e.target.value })} />
                          <Input aria-label={t('직원에게 보일 한 줄 설명')} placeholder={t('직원에게 보일 한 줄 설명')} maxLength={200}
                            value={tool(tl.id)?.summary ?? tl.summary ?? ''} onChange={(e) => setTool(tl.id, { summary: e.target.value })} />
                          <p className="text-xs text-muted-foreground">{t('도구를 고르는 화면과 실행 기록에 이 이름과 설명이 보여요. 비우고 저장하면 서버가 준 것으로 돌아가요.')}</p>
                        </div>
                      )}
                    </li>
                  ))}
                  {!server.tools.length && <li className="px-4 py-6 text-center text-sm text-muted-foreground">{t("받은 도구가 없어요. 연결을 확인한 뒤 '다시 연결'을 눌러 주세요.")}</li>}
                </ul>
              </div>
            </div>
          )}
        </div>
        <SheetFooter className="flex-row justify-end border-t">
          <Button variant="outline" onClick={onClose}>{t('닫기')}</Button>
          <Button disabled={!form.id || !form.label.trim() || (!form.profile && !server?.builtin) || save.isPending} onClick={() => save.mutate()}>{isNew ? t('등록') : t('저장')}</Button>
        </SheetFooter>
      </SheetContent>
    </Sheet>
  )
}

export default function McpServersPage() {
  const [ask, askDialog] = useConfirm()
  const t = useT()
  const invalidate = useInvalidate()
  const q = useQuery({ queryKey: ['admin-mcp-servers'], queryFn: api.admin.mcpServers })
  const [editing, setEditing] = useState<{ server: McpServer | null } | null>(null)
  const [history, setHistory] = useState<McpServer | null>(null)
  const toggle = useMutation({
    mutationFn: (s: McpServer) => api.admin.updateMcpServer(s.id, { ...toSave(s), enabled: !s.enabled }),
    onSuccess: invalidate,
    onError: (e) => toast.error(errorMessage(e)),
  })
  const refresh = useMutation({
    mutationFn: (id: string) => api.admin.refreshMcpServer(id),
    onSuccess: (s) => { invalidate(); toast[failed(s) ? 'error' : 'success'](failed(s) ? `${s.label}: ${s.error}` : t('{label} 도구 {n}개를 받았어요.', { label: s.label, n: s.tools.length })) },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const remove = useMutation({
    mutationFn: (id: string) => api.admin.deleteMcpServer(id),
    onSuccess: () => { invalidate(); toast.success(t('지웠어요.')) },
    onError: (e) => toast.error(errorMessage(e)),
  })

  const servers = q.data ?? []
  const broken = servers.filter(failed)
  const checkAll = useMutation({
    mutationFn: async () => {
      let bad = 0
      for (const s of servers.filter((x) => x.enabled)) {
        const r = await api.admin.refreshMcpServer(s.id)
        if (failed(r)) bad += 1
      }
      return bad
    },
    onSuccess: (bad) => { invalidate(); toast[bad ? 'error' : 'success'](bad ? t('서버 {n}개가 연결되지 않았어요.', { n: bad }) : t('켠 서버가 모두 연결됐어요.')) },
    onError: (e) => { invalidate(); toast.error(errorMessage(e)) },
  })

  return (
    <div className="pb-10">
      <PageHeader title={t('MCP 서버')} description={t("에이전트가 쓸 외부 도구 서버를 등록해요. 켠 서버의 켠 도구만 빌더 '도구' 단계에 MCP 로 보여요.")}>
        <Button variant="secondary" disabled={!servers.some((x) => x.enabled) || checkAll.isPending} onClick={() => checkAll.mutate()}>
          <RefreshCw className={cn(checkAll.isPending && 'animate-spin')} /> {t('전체 상태 확인')}
        </Button>
        <Button onClick={() => setEditing({ server: null })}><Plus /> {t('서버 연결')}</Button>
      </PageHeader>
      <div className="grid gap-3 px-8">
        {broken.map((s) => (
          <div key={s.id} role="alert" className="flex items-center gap-3 rounded-xl border border-destructive/60 bg-card px-5 py-3.5 text-sm">
            <Zap aria-hidden className="size-5 shrink-0 text-destructive" />
            <span className="min-w-0 flex-1"><b className="font-semibold">{s.label}</b> {t(STATUS[s.status].label)}{s.error && ` · ${s.error}`}</span>
            <Button variant="secondary" size="sm" disabled={refresh.isPending} onClick={() => refresh.mutate(s.id)}>{t('다시 연결')}</Button>
          </div>
        ))}
        <QueryStatus query={q} kind="rows" />
        {servers.map((s) => {
          const on = s.tools.filter((x) => x.enabled)
          const gated = on.filter((x) => x.effect !== 'read').length
          return (
            <article key={s.id} className={cn('flex flex-wrap items-center gap-4 rounded-xl border bg-card px-5 py-4', failed(s) && 'border-warning/70', !s.enabled && 'opacity-60')}>
              <span aria-hidden className={cn('grid size-11 shrink-0 place-items-center rounded-[10px] text-white', TILES[[...s.id].reduce((n, c) => n + c.charCodeAt(0), 0) % TILES.length])}><Plug className="size-5" /></span>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-base font-bold">{s.label}</h2>
                  <span className={cn('inline-flex h-6 items-center gap-1.5 rounded-full px-2.5 text-xs font-medium', TONE[s.status])}>
                    <i aria-hidden className="size-1.5 rounded-full bg-current" />{t(STATUS[s.status].label)}
                  </span>
                  <span className="text-xs text-muted-foreground">{t('도구 {on}/{total}', { on: on.length, total: s.tools.length })}{gated > 0 && ` · ${t('승인 필요 {n}', { n: gated })}`}</span>
                </div>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {s.tools.slice(0, 6).map((x) => (
                    <span key={x.id} title={x.display_name} className={cn('rounded-full border bg-surface-2 px-2.5 py-0.5 text-xs', !x.enabled && 'line-through opacity-60')}>{x.display_name}</span>
                  ))}
                  {s.tools.length > 6 && <span className="px-1 text-xs text-muted-foreground">+{s.tools.length - 6}</span>}
                  {!s.tools.length && <span className="text-xs text-muted-foreground">{t('받은 도구가 없어요.')}</span>}
                </div>
              </div>
              <div className="grid justify-items-end gap-1 text-xs text-muted-foreground">
                <span className="flex items-center gap-1.5"><Clock aria-hidden className="size-3.5" />
                  {s.latency_ms != null ? t('응답 {ms}ms', { ms: s.latency_ms }) : t('응답 기록 없음')}{s.checked_at && ` · ${t('{time} 확인', { time: formatTime(s.checked_at) })}`}
                </span>
                <span className="flex items-center gap-1.5"><KeyRound aria-hidden className="size-3.5" />{s.builtin ? t('기본 서버 (서버 환경변수)') : s.profile ? t('프로필 {name}', { name: s.profile }) : t('프로필 없음')}</span>
              </div>
              <Switch aria-label={t('{name} 켜기', { name: s.label })} checked={s.enabled} onCheckedChange={() => toggle.mutate(s)} />
              <div className="flex items-center">
                <Button size="icon-sm" variant="ghost" title={t('다시 연결')} aria-label={t('{name} 다시 연결', { name: s.label })} disabled={refresh.isPending} onClick={() => refresh.mutate(s.id)}><RefreshCw /></Button>
                <Button size="icon-sm" variant="ghost" title={t('연결 기록')} aria-label={t('{name} 연결 기록', { name: s.label })} onClick={() => setHistory(s)}><History /></Button>
                <Button size="icon-sm" variant="ghost" title={t('설정')} aria-label={t('{name} 설정', { name: s.label })} onClick={() => setEditing({ server: s })}><Settings2 /></Button>
                {!s.builtin && (
                  <Button size="icon-sm" variant="ghost" title={t('지우기')} aria-label={t('{name} 지우기', { name: s.label })}
                    onClick={async () => { if (await ask({ title: t("'{label}' 서버를 지울까요? 이 서버 도구를 넣은 에이전트는 실행되지 않아요.", { label: s.label }) })) remove.mutate(s.id) }}><Trash2 /></Button>
                )}
              </div>
            </article>
          )
        })}
        {q.isSuccess && !servers.length && <p className="rounded-xl border bg-card py-12 text-center text-muted-foreground">{t('등록한 MCP 서버가 없어요.')}</p>}
      </div>
      {editing && <ServerSheet server={editing.server} onClose={() => setEditing(null)} />}
      {askDialog}
      {history && <McpHistoryDialog server={history} onClose={() => setHistory(null)} />}
    </div>
  )
}
