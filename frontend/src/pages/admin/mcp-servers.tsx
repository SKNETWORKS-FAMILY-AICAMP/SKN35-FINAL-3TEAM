// 관리자: MCP 서버. 등록하면 서버가 연결해 도구 목록을 받아 오고, 켠 서버의 켠 도구만 빌더 '도구' 단계에 보인다.
// 주소·토큰은 화면에서 넣지 않는다. 운영자가 서버 환경변수(ARGUS_MCP_PROFILES)로 정해 둔 프로필 중에서 고른다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { api } from '@/api/client'
import type { McpServer, McpServerSaveRequest, McpStatus, ToolEffect } from '@/api/types'
import { PageHeader, QueryStatus } from '@/components/layout'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Sheet, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Switch } from '@/components/ui/switch'
import { cn, errorMessage, formatTime } from '@/lib/utils'

const STATUS: Record<McpStatus, { label: string; variant: 'outline' | 'destructive' | 'secondary' }> = {
  connected: { label: '연결됨', variant: 'outline' },
  unreachable: { label: '연결 안 됨', variant: 'destructive' },
  unconfigured: { label: '설정 없음', variant: 'destructive' },
  error: { label: '오류', variant: 'destructive' },
  disabled: { label: '꺼짐', variant: 'secondary' },
}
const EFFECTS: { value: ToolEffect; label: string }[] = [
  { value: 'read', label: '읽기' }, { value: 'write', label: '쓰기 · 승인' }, { value: 'send', label: '발송 · 승인' },
]
const blank: McpServerSaveRequest = { id: '', label: '', profile: null, enabled: true, tools: [] }
const failed = (s: McpServer) => s.enabled && s.status !== 'connected'
const toSave = (s: McpServer): McpServerSaveRequest => ({
  id: s.id, label: s.label, profile: s.profile, enabled: s.enabled,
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
  const invalidate = useInvalidate()
  const [form, setForm] = useState<McpServerSaveRequest>(server ? toSave(server) : blank)
  const isNew = !server
  const profiles = useQuery({ queryKey: ['admin-mcp-profiles'], queryFn: api.admin.mcpProfiles, enabled: !server?.builtin })
  const tool = (id: string) => form.tools?.find((t) => t.id === id)
  const setTool = (id: string, patch: { effect?: ToolEffect; enabled?: boolean }) =>
    setForm({ ...form, tools: form.tools?.map((t) => (t.id === id ? { ...t, ...patch } : t)) })
  const save = useMutation({
    mutationFn: () => (isNew ? api.admin.createMcpServer(form) : api.admin.updateMcpServer(server.id, form)),
    onSuccess: (s) => {
      invalidate()
      toast.success(failed(s) ? `'${s.label}' 을 저장했어요. 연결은 실패했어요: ${s.error}` : `'${s.label}' 을 저장했어요.`)
      onClose()
    },
    onError: (e) => toast.error(errorMessage(e)),
  })

  return (
    <Sheet open onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-2xl">
        <SheetHeader className="border-b">
          <SheetTitle>{isNew ? 'MCP 서버 등록' : `${server.label} 설정`}</SheetTitle>
          <SheetDescription>운영자가 정해 둔 프로필로 붙어요. 저장하면 서버에 연결해 도구 목록을 받아 와요.</SheetDescription>
        </SheetHeader>
        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-5">
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label>서버 id</Label>
              <Input value={form.id} disabled={!isNew} placeholder="예: excel" onChange={(e) => setForm({ ...form, id: e.target.value.trim() })} />
              <p className="text-xs text-muted-foreground">도구 이름 앞에 붙어요 (excel__write_range). 등록 뒤에는 못 바꿔요.</p>
            </div>
            <div className="space-y-1.5">
              <Label>이름</Label>
              <Input value={form.label} placeholder="예: 엑셀" onChange={(e) => setForm({ ...form, label: e.target.value })} />
            </div>
            <div className="space-y-1.5 sm:col-span-2">
              <Label>연결 프로필</Label>
              {server?.builtin ? (
                <p className="text-sm text-muted-foreground">기본 서버의 주소·토큰은 서버 환경변수로 정해요.</p>
              ) : (
                <>
                  <Select value={form.profile ?? ''} onValueChange={(v) => setForm({ ...form, profile: v })}>
                    <SelectTrigger className="w-full"><SelectValue placeholder="프로필 고르기" /></SelectTrigger>
                    <SelectContent>{profiles.data?.profiles.map((p) => <SelectItem key={p} value={p}>{p}</SelectItem>)}</SelectContent>
                  </Select>
                  <p className="text-xs text-muted-foreground">
                    {profiles.data && !profiles.data.profiles.length ? '고를 수 있는 프로필이 없어요. 운영자에게 ARGUS_MCP_PROFILES 설정을 요청하세요.' : '주소·토큰은 운영자가 서버 환경변수에 둔 값을 써요.'}
                  </p>
                </>
              )}
            </div>
          </div>
          <label className="flex items-center gap-3 rounded-xl border p-4">
            <Switch checked={form.enabled} onCheckedChange={(on) => setForm({ ...form, enabled: on })} />
            <span className="text-sm"><b>켜기</b><br /><span className="text-muted-foreground">끄면 이 서버의 도구가 빌더에서 빠지고, 이 도구를 넣은 에이전트는 다시 켤 때까지 실행되지 않아요.</span></span>
          </label>

          {server && (
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <div className="font-semibold">도구 {server.tools.length}개</div>
                {server.error && <span className="text-xs text-destructive">{server.error}</span>}
              </div>
              <p className="text-xs text-muted-foreground">효과는 도구 이름으로 짐작한 값이에요. 쓰기·발송이면 실행 전에 항상 승인을 받아요. 모르면 쓰기로 두세요.</p>
              <div className="overflow-hidden rounded-xl border">
                <ul className="divide-y">
                  {server.tools.map((t) => (
                    <li key={t.id} className={cn('flex items-center gap-3 px-4 py-2.5', !tool(t.id)?.enabled && 'opacity-55')}>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-semibold">{t.display_name} <code className="text-xs font-normal text-muted-foreground">{t.id}</code></span>
                        {t.description && <span className="block truncate text-xs text-muted-foreground">{t.description}</span>}
                      </span>
                      <Select value={tool(t.id)?.effect} disabled={server.builtin} onValueChange={(v) => setTool(t.id, { effect: v as ToolEffect })}>
                        <SelectTrigger className="w-32"><SelectValue /></SelectTrigger>
                        <SelectContent>{EFFECTS.map((e) => <SelectItem key={e.value} value={e.value}>{e.label}</SelectItem>)}</SelectContent>
                      </Select>
                      <Switch aria-label={`${t.display_name} 켜기`} checked={!!tool(t.id)?.enabled} onCheckedChange={(on) => setTool(t.id, { enabled: on })} />
                    </li>
                  ))}
                  {!server.tools.length && <li className="px-4 py-6 text-center text-sm text-muted-foreground">받은 도구가 없어요. 연결을 확인한 뒤 '다시 연결'을 눌러 주세요.</li>}
                </ul>
              </div>
            </div>
          )}
        </div>
        <SheetFooter className="flex-row justify-end border-t">
          <Button variant="outline" onClick={onClose}>닫기</Button>
          <Button disabled={!form.id || !form.label.trim() || (!form.profile && !server?.builtin) || save.isPending} onClick={() => save.mutate()}>{isNew ? '등록' : '저장'}</Button>
        </SheetFooter>
      </SheetContent>
    </Sheet>
  )
}

export default function McpServersPage() {
  const invalidate = useInvalidate()
  const q = useQuery({ queryKey: ['admin-mcp-servers'], queryFn: api.admin.mcpServers })
  const [editing, setEditing] = useState<{ server: McpServer | null } | null>(null)
  const toggle = useMutation({
    mutationFn: (s: McpServer) => api.admin.updateMcpServer(s.id, { ...toSave(s), enabled: !s.enabled }),
    onSuccess: invalidate,
    onError: (e) => toast.error(errorMessage(e)),
  })
  const refresh = useMutation({
    mutationFn: (id: string) => api.admin.refreshMcpServer(id),
    onSuccess: (s) => { invalidate(); toast[failed(s) ? 'error' : 'success'](failed(s) ? `${s.label}: ${s.error}` : `${s.label} 도구 ${s.tools.length}개를 받았어요.`) },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const remove = useMutation({
    mutationFn: (id: string) => api.admin.deleteMcpServer(id),
    onSuccess: () => { invalidate(); toast.success('지웠어요.') },
    onError: (e) => toast.error(errorMessage(e)),
  })

  return (
    <div>
      <PageHeader title="MCP 서버" description="에이전트가 쓸 외부 도구 서버를 등록해요. 켠 서버의 켠 도구만 빌더 '도구' 단계에 MCP 로 보여요.">
        <Button onClick={() => setEditing({ server: null })}><Plus /> 서버 등록</Button>
      </PageHeader>
      <div className="px-8 pb-8">
        <QueryStatus query={q} kind="cards" />
        <div className="grid grid-cols-[repeat(auto-fill,minmax(320px,1fr))] gap-3">
          {q.data?.map((s) => (
            <div key={s.id} className={cn('flex flex-col rounded-xl border bg-card p-4', !s.enabled && 'opacity-60')}>
              <div className="flex items-start gap-2">
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2 text-[15px] font-bold">{s.label}<Badge variant={STATUS[s.status].variant}>{STATUS[s.status].label}</Badge></div>
                  <div className="mt-0.5 truncate font-mono text-xs text-muted-foreground">{s.id}{s.profile && ` · 프로필 ${s.profile}`}</div>
                </div>
                <Switch aria-label={`${s.label} 켜기`} checked={s.enabled} onCheckedChange={() => toggle.mutate(s)} />
              </div>
              {s.error && <p className="mt-2 rounded-md bg-destructive/10 px-2 py-1 text-xs text-destructive">{s.error}</p>}
              <div className="mt-3 flex flex-wrap gap-1">
                {s.tools.slice(0, 6).map((t) => <span key={t.id} className={cn('rounded bg-muted px-1.5 py-0.5 text-xs', !t.enabled && 'line-through opacity-60')}>{t.display_name}</span>)}
                {s.tools.length > 6 && <span className="px-1 text-xs text-muted-foreground">+{s.tools.length - 6}</span>}
              </div>
              <div className="mt-auto flex items-center gap-1 pt-4 text-xs text-muted-foreground">
                <span className="flex-1">도구 {s.tools.filter((t) => t.enabled).length}/{s.tools.length} · {s.latency_ms != null && ` · ${s.latency_ms}ms`}{s.checked_at && ` · ${formatTime(s.checked_at)} 확인`}</span>
                <Button size="icon-sm" variant="ghost" title="다시 연결" disabled={refresh.isPending} onClick={() => refresh.mutate(s.id)}><RefreshCw /></Button>
                <Button size="sm" variant="outline" onClick={() => setEditing({ server: s })}>설정</Button>
                {!s.builtin && <Button size="sm" variant="ghost" onClick={() => confirm(`'${s.label}' 서버를 지울까요? 이 서버 도구를 넣은 에이전트는 실행되지 않아요.`) && remove.mutate(s.id)}>지우기</Button>}
              </div>
            </div>
          ))}
          {q.isSuccess && !q.data.length && <p className="col-span-full rounded-xl border bg-card py-12 text-center text-muted-foreground">등록한 MCP 서버가 없어요.</p>}
        </div>
      </div>
      {editing && <ServerSheet server={editing.server} onClose={() => setEditing(null)} />}
    </div>
  )
}
