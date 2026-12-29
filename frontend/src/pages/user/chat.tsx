// 채팅 (피그마 시안 U03): 왼쪽 대화 목록(검색·날짜 묶음), 오른쪽 배포된 에이전트와의 대화
// 자리가 좁으면(@2xl 미만) 둘 중 하나만 보인다: 고른 대화가 없으면 목록, 있으면 대화와 '뒤로'.
// 목록 위 '선택'을 누르면 대화마다 체크칸이 생기고, 고른 대화를 한 번에 지운다 (POST /api/chat/sessions/delete).
// 대화 줄의 휴지통은 목록에서 바로 빼고 '되돌리기' 알림을 띄운 뒤, UNDO_MS 가 지나면 서버에서 지운다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, Plus, Search, Trash2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCan } from '@/api/hooks'
import type { ChatSession } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { QueryStatus } from '@/components/layout'
import { useCrumb } from '@/components/shell'
import { AgentIcon } from '@/features/chat/agent-icon'
import { ChatPanel } from '@/features/chat/chat-panel'
import { cn, errorMessage } from '@/lib/utils'
import { useConfirm } from '@/components/confirm-dialog'

const UNDO_MS = 5000 // 줄의 휴지통으로 지운 뒤 되돌릴 수 있는 시간

const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()

// 오늘 / 어제 / 이번 주(7일 안) / 이전
function dayGroup(iso: string, now: Date) {
  const days = Math.round((startOfDay(now) - startOfDay(new Date(iso))) / 86_400_000)
  if (days <= 0) return '오늘'
  if (days === 1) return '어제'
  if (days < 7) return '이번 주'
  return '이전'
}

// 오늘이면 시:분, 어제면 '어제', 이번 주면 요일, 그 전이면 월.일
function shortTime(iso: string, now: Date) {
  const d = new Date(iso)
  const g = dayGroup(iso, now)
  if (g === '오늘') return d.toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit', hour12: false })
  if (g === '어제') return '어제'
  if (g === '이번 주') return d.toLocaleDateString('ko-KR', { weekday: 'short' })
  return d.toLocaleDateString('ko-KR', { month: 'numeric', day: 'numeric' })
}

const without = (set: Set<string>, id: string) => {
  const next = new Set(set)
  next.delete(id)
  return next
}

function groupSessions(list: ChatSession[], now: Date) {
  const groups: { title: string; items: ChatSession[] }[] = []
  for (const s of [...list].sort((a, b) => b.updated_at.localeCompare(a.updated_at))) {
    const title = dayGroup(s.updated_at, now)
    const last = groups.at(-1)
    if (last?.title === title) last.items.push(s)
    else groups.push({ title, items: [s] })
  }
  return groups
}

export default function ChatPage() {
  const [ask, askDialog] = useConfirm()
  const { sessionId } = useParams()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [picking, setPicking] = useState(false)
  const [search, setSearch] = useState('')
  const [now] = useState(() => new Date()) // 날짜 묶음 기준 (화면을 열 때)
  const sessionsQuery = useQuery({ queryKey: ['chat-sessions'], queryFn: api.chat.sessions })
  const sessions = sessionsQuery.data ?? []
  const agents = useQuery({ queryKey: ['agents', 'usable'], queryFn: () => api.agents.usable(), enabled: picking }).data ?? []
  // 기본 에이전트는 에이전트 목록에 안 나오고 '새 대화' 맨 위에 고정한다
  const helper = useQuery({ queryKey: ['agents', 'default'], queryFn: api.agents.default, enabled: picking }).data
  const choices = helper ? [{ ...helper, pinned: true }, ...agents] : agents
  // 홈 입력칸에서 넘어온 첫 질문: 한 번만 보내고 주소 state 는 바로 지운다 (새로고침해도 다시 안 보낸다)
  const location = useLocation()
  const [opening, setOpening] = useState(() => {
    const text = (location.state as { firstMessage?: string } | null)?.firstMessage
    return text && sessionId ? { sessionId, text } : null
  })
  useEffect(() => {
    if ((location.state as { firstMessage?: string } | null)?.firstMessage) navigate(location.pathname, { replace: true, state: null })
  }, [location.state, location.pathname, navigate])
  // gcTime 0: 대화 칸은 열릴 때 받은 내용을 한 번만 읽는다. 지난번에 받은 것을 남겨 두면 다른 화면에 갔다 왔을 때 그 뒤의 질문·답이 빠져 보인다
  const messages = useQuery({ queryKey: ['chat-messages', sessionId], queryFn: () => api.chat.messages(sessionId!), enabled: !!sessionId, gcTime: 0 })
  const session = sessions.find((s) => s.id === sessionId)
  const { can } = useCan()
  useCrumb(session && (session.title ?? '새 대화'))

  const create = useMutation({
    mutationFn: (agentId: number) => api.chat.create({ agent_id: agentId }),
    onSuccess: (s) => {
      qc.invalidateQueries({ queryKey: ['chat-sessions'] })
      setPicking(false)
      navigate(`/chat/${s.id}`)
    },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const remove = useMutation({
    mutationFn: api.chat.remove,
    onSuccess: (_, id) => {
      if (sessionId === id) navigate('/chat', { replace: true })
      qc.setQueryData<ChatSession[]>(['chat-sessions'], (items) => items?.filter((item) => item.id !== id))
      qc.removeQueries({ queryKey: ['chat-messages', id] })
      void qc.invalidateQueries({ queryKey: ['chat-sessions'] })
      void qc.invalidateQueries({ queryKey: ['approvals'] })
    },
    onError: (error, id) => {
      setHidden((cur) => without(cur, id)) // 답을 만드는 중(409) 등으로 못 지우면 목록에 되살린다
      toast.error(errorMessage(error))
    },
  })

  // 줄의 휴지통: 목록에서 바로 빼고, 되돌리기 시간이 지나면 지운다. 화면을 떠나면 남은 것을 그때 지운다
  const [hidden, setHidden] = useState<Set<string>>(new Set())
  const timers = useRef(new Map<string, ReturnType<typeof setTimeout>>())
  const removeNow = remove.mutate
  const removeLater = (s: ChatSession) => {
    setHidden((cur) => new Set(cur).add(s.id))
    if (sessionId === s.id) navigate('/chat', { replace: true })
    timers.current.set(s.id, setTimeout(() => { timers.current.delete(s.id); removeNow(s.id) }, UNDO_MS))
    toast.success(`‘${s.title ?? '새 대화'}’ 대화를 삭제했어요.`, {
      duration: UNDO_MS,
      action: {
        label: '되돌리기', onClick: () => {
          clearTimeout(timers.current.get(s.id))
          timers.current.delete(s.id)
          setHidden((cur) => without(cur, s.id))
        },
      },
    })
  }
  useEffect(() => () => {
    for (const [id, timer] of timers.current) {
      clearTimeout(timer)
      void api.chat.remove(id).finally(() => qc.invalidateQueries({ queryKey: ['chat-sessions'] }))
    }
  }, [qc])

  const q = search.trim()
  const kept = sessions.filter((s) => !hidden.has(s.id))
  const shown = q ? kept.filter((s) => (s.title ?? '').includes(q) || (s.agent_name ?? '').includes(q)) : kept

  // 선택 삭제: 지금 목록에 보이는 대화 중 고른 것만 지운다 (검색으로 가려진 대화는 고른 적이 있어도 안 지운다)
  const [selecting, setSelecting] = useState(false)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const picked = shown.filter((s) => selected.has(s.id))
  const allOn = shown.length > 0 && picked.length === shown.length
  const toggle = (id: string) => setSelected((cur) => {
    const next = new Set(cur)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    return next
  })
  const stopSelecting = () => { setSelecting(false); setSelected(new Set()) }
  const removeMany = useMutation({
    mutationFn: api.chat.removeMany,
    onSuccess: ({ deleted, running }) => {
      const gone = new Set(deleted)
      if (sessionId && gone.has(sessionId)) navigate('/chat', { replace: true })
      qc.setQueryData<ChatSession[]>(['chat-sessions'], (items) => items?.filter((item) => !gone.has(item.id)))
      for (const id of deleted) qc.removeQueries({ queryKey: ['chat-messages', id] })
      void qc.invalidateQueries({ queryKey: ['chat-sessions'] })
      void qc.invalidateQueries({ queryKey: ['approvals'] })
      if (deleted.length) toast.success(`대화 ${deleted.length}개를 삭제했어요.`)
      if (running.length) {
        toast.info(`답을 만드는 중인 대화 ${running.length}개는 남겼어요. 멈춘 뒤 지워 주세요.`)
        setSelected(new Set(running))
      } else stopSelecting()
    },
    onError: (error) => toast.error(errorMessage(error)),
  })

  const canRemoveRow = can('chat.delete') && !selecting

  return (
    <div className="@container h-full">
    <div className="grid h-full grid-cols-[minmax(0,1fr)] @2xl:grid-cols-[284px_minmax(0,1fr)]">
      <div className={cn('min-h-0 flex-col bg-sidebar @2xl:flex @2xl:border-r', sessionId ? 'hidden' : 'flex')}>
        <div className="flex items-center justify-between gap-2 px-3.5 pt-4 pb-3">
          <h1 className="text-base font-bold tracking-tight">대화</h1>
          <div className="flex items-center gap-1">
            {can('chat.delete') && (selecting || kept.length > 0) && (
              <Button size="sm" variant="ghost" aria-pressed={selecting} onClick={() => (selecting ? stopSelecting() : setSelecting(true))}>
                {selecting ? '취소' : '선택'}
              </Button>
            )}
            <Button size="sm" variant="secondary" onClick={() => setPicking(true)}><Plus /> 새 대화</Button>
          </div>
        </div>
        <div className="relative mx-3.5 mb-2">
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="대화 검색" aria-label="대화 검색"
            className="h-9 w-full rounded-[10px] border bg-surface-2 pr-3 pl-9 text-[13px] outline-none placeholder:text-muted-foreground focus:border-ring" />
        </div>
        {selecting && (
          <label className="mx-3.5 flex cursor-pointer items-center gap-2.5 px-2.5 py-1.5 text-xs text-muted-foreground">
            <Checkbox checked={allOn} disabled={!shown.length}
              onCheckedChange={(on) => setSelected(on ? new Set(shown.map((s) => s.id)) : new Set())} />
            <span className="flex-1">{q ? '검색된 대화 모두 고르기' : '모두 고르기'}</span>
            <span className="tabular-nums">{picked.length}개 선택됨</span>
          </label>
        )}
        <div className="flex-1 overflow-x-hidden overflow-y-auto px-3.5 pb-4">
          {sessionsQuery.isSuccess && !shown.length && (
            <p className="px-1 pt-6 text-center text-[13px] text-muted-foreground">{q ? '맞는 대화가 없어요.' : '아직 대화가 없어요.'}</p>
          )}
          {groupSessions(shown, now).map((g) => (
            <section key={g.title}>
              <h2 className="px-2 pt-3 pb-1.5 text-xs text-muted-foreground">{g.title}</h2>
              <ul className="grid grid-cols-[minmax(0,1fr)] gap-1">
                {g.items.map((s) => {
                  const body = (
                    <>
                      <AgentIcon agentId={s.agent_id} name={s.agent_name} />
                      <span className="grid min-w-0 flex-1 grid-cols-[minmax(0,1fr)] gap-0.5">
                        <span className="flex min-w-0 items-baseline gap-2">
                          <strong className="min-w-0 flex-1 truncate text-sm font-semibold" title={s.title ?? undefined}>{s.title ?? '새 대화'}</strong>
                          <small className={cn('shrink-0 text-xs text-muted-foreground tabular-nums', canRemoveRow && 'group-hover:invisible group-focus-within:invisible')}>{shortTime(s.updated_at, now)}</small>
                        </span>
                        <span className="truncate text-xs text-muted-foreground">
                          {s.agent_name ?? '삭제된 에이전트'}
                        </span>
                      </span>
                    </>
                  )
                  const row = 'flex items-start gap-2.5 rounded-[10px] border border-transparent px-2.5 py-2.5 hover:bg-surface-2'
                  return (
                    <li key={s.id} className="group relative">
                      {selecting ? (
                        <label className={cn(row, 'cursor-pointer', selected.has(s.id) && 'border-border bg-card shadow-xs hover:bg-card')}>
                          <Checkbox className="mt-2.5" checked={selected.has(s.id)} onCheckedChange={() => toggle(s.id)} />
                          {body}
                        </label>
                      ) : (
                        <Link to={`/chat/${s.id}`} className={cn(row, s.id === sessionId && 'border-border bg-card shadow-xs hover:bg-card')}>
                          {body}
                        </Link>
                      )}
                      {canRemoveRow && (
                        <Button type="button" variant="ghost" size="icon-sm" aria-label="대화 삭제" title="대화 삭제"
                          className="absolute top-1.5 right-1.5 opacity-0 group-hover:opacity-100 focus-visible:opacity-100"
                          onClick={() => removeLater(s)}><Trash2 /></Button>
                      )}
                    </li>
                  )
                })}
              </ul>
            </section>
          ))}
        </div>
        {selecting && (
          <div className="border-t px-3.5 py-3">
            <Button variant="destructive" size="sm" className="w-full" disabled={!picked.length || removeMany.isPending}
              onClick={async () => {
                if (await ask({ title: `대화 ${picked.length}개를 삭제할까요?`, description: '지운 대화 기록은 되돌릴 수 없어요.' })) {
                  removeMany.mutate(picked.map((s) => s.id))
                }
              }}>
              <Trash2 /> 선택한 대화 삭제{picked.length > 0 && ` (${picked.length})`}
            </Button>
          </div>
        )}
      </div>

      {session ? (
        <div className="flex min-h-0 min-w-0 flex-col">
          <div className="flex min-h-14 items-center gap-3 border-b px-4 py-2 @2xl:px-6">
            <Button asChild variant="ghost" size="icon" className="-mr-1 @2xl:hidden">
              <Link to="/chat" aria-label="대화 목록으로" title="대화 목록으로"><ArrowLeft /></Link>
            </Button>
            <AgentIcon agentId={session.agent_id} name={session.agent_name} />
            <div className="min-w-0 flex-1">
              <div className="truncate text-[15px] font-semibold">{session.title ?? '새 대화'}</div>
              <div className="truncate text-xs text-muted-foreground">
                {session.agent_removed
                  ? '삭제된 에이전트 · 기록만 볼 수 있어요'
                  : session.agent_name}
              </div>
            </div>
            {can('chat.delete') && <Button type="button" variant="ghost" size="icon" aria-label="대화 삭제"
              title="대화 삭제" disabled={remove.isPending} onClick={async () => {
                if (await ask({ title: `‘${session.title ?? '새 대화'}’의 대화 기록을 삭제할까요?` })) {
                  remove.mutate(session.id, { onSuccess: () => toast.success('대화를 삭제했어요.') })
                }
              }}><Trash2 /></Button>}
          </div>
          <div className="min-h-0 flex-1">
            {messages.isPending && <div className="p-6"><QueryStatus query={messages} kind="page" /></div>}
            {messages.isError && <div className="p-6"><QueryStatus query={messages} /></div>}
            {messages.data && <ChatPanel
              key={session.id}
              threadId={session.id}
              initialMessages={messages.data}
              agentId={session.agent_id}
              agentName={session.agent_name}
              disabled={session.agent_removed || !can('chat.send')}
              placeholder={session.agent_removed
                ? '에이전트가 삭제되어 더 이상 대화할 수 없어요. 지난 기록만 볼 수 있어요.'
                : can('chat.send')
                  ? (session.agent_name ? `${session.agent_name}에게 이어서 요청하기…` : undefined)
                  : '메시지를 보낼 권한이 없어요.'}
              attachments={can('chat.send') && !session.agent_removed}
              tools={session.tools}
              initialText={opening?.sessionId === session.id ? opening.text : undefined}
              onInitialSent={() => setOpening(null)}
              stop={can('chat.send') ? () => api.chat.stop(session.id) : undefined}
              send={(text, _thread, attachmentIds) => {
                const r = api.chat.send(session.id, { text, ...(attachmentIds.length ? { attachment_ids: attachmentIds } : {}) })
                r.then(() => qc.invalidateQueries({ queryKey: ['chat-sessions'] }))
                return r
              }}
            />}
          </div>
        </div>
      ) : (
        <div className={cn('place-items-center text-sm text-muted-foreground @2xl:grid', sessionId ? 'grid' : 'hidden')}>대화를 고르거나 새 대화를 시작하세요.</div>
      )}

      <Dialog open={picking} onOpenChange={setPicking}>
        <DialogContent>
          <DialogHeader><DialogTitle>어느 에이전트와 대화할까요?</DialogTitle></DialogHeader>
          <ul className="max-h-96 space-y-1.5 overflow-auto">
            {choices.map((a) => (
              <li key={a.id}>
                <button className="flex w-full items-start gap-3 rounded-[10px] border bg-card p-3 text-left text-sm hover:border-input hover:bg-surface-2"
                  onClick={() => create.mutate(a.id)} disabled={create.isPending}>
                  <AgentIcon agentId={a.id} name={a.name} />
                  <span className="grid min-w-0 gap-0.5">
                    <span className="flex items-center gap-1.5 font-semibold">
                      {a.name}
                      {'pinned' in a && <span className="rounded bg-accent px-1.5 py-0.5 text-[11px] font-medium text-accent-foreground">기본</span>}
                    </span>
                    {a.description && <span className="text-xs text-muted-foreground">{a.description}</span>}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </DialogContent>
      </Dialog>
      {askDialog}
    </div>
    </div>
  )
}
