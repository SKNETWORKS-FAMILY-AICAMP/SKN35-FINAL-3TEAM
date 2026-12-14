// 채팅: 왼쪽 대화 목록, 오른쪽 게시된 에이전트와의 대화
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCan } from '@/api/hooks'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { useCrumb } from '@/components/shell'
import { ChatPanel } from '@/features/chat/chat-panel'
import { cn, errorMessage, formatTime } from '@/lib/utils'

export default function ChatPage() {
  const { sessionId } = useParams()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [picking, setPicking] = useState(false)
  const sessions = useQuery({ queryKey: ['chat-sessions'], queryFn: api.chat.sessions }).data ?? []
  const agents = useQuery({ queryKey: ['agents', 'usable'], queryFn: () => api.agents.list('usable'), enabled: picking }).data ?? []
  const messages = useQuery({ queryKey: ['chat-messages', sessionId], queryFn: () => api.chat.messages(sessionId!), enabled: !!sessionId })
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

  return (
    <div className="grid h-full grid-cols-[280px_minmax(0,1fr)]">
      <div className="flex min-h-0 flex-col border-r bg-sidebar">
        <div className="p-3"><Button className="w-full" onClick={() => setPicking(true)}><Plus /> 새 대화</Button></div>
        <ul className="flex-1 overflow-auto px-2">
          {sessions.map((s) => (
            <li key={s.id}>
              <Link to={`/chat/${s.id}`} className={cn('block rounded-lg px-2.5 py-2 text-sm hover:bg-muted', s.id === sessionId && 'bg-accent text-accent-foreground hover:bg-accent')}>
                <div className="truncate font-semibold">{s.title ?? '새 대화'}</div>
                <div className="truncate text-xs text-muted-foreground">{s.agent_name} v{s.agent_version_no} · {formatTime(s.updated_at)}</div>
              </Link>
            </li>
          ))}
        </ul>
      </div>

      {session ? (
        <div className="flex min-h-0 flex-col bg-card">
          <div className="flex min-h-[52px] flex-col justify-center border-b px-5 py-2">
            <div className="font-bold">{session.title ?? '새 대화'}</div>
            <div className="text-xs text-muted-foreground">
              {session.agent_name} v{session.agent_version_no}{session.agent_removed && ' · 에이전트가 삭제되어 더 보낼 수 없어요'}
            </div>
          </div>
          <div className="min-h-0 flex-1">
            {messages.data && <ChatPanel
              key={session.id}
              threadId={session.id}
              initialMessages={messages.data}
              disabled={session.agent_removed || !can('chat.send')}
              placeholder={can('chat.send') ? undefined : '메시지를 보낼 권한이 없어요.'}
              send={(text) => {
                const r = api.chat.send(session.id, { text })
                r.then(() => qc.invalidateQueries({ queryKey: ['chat-sessions'] }))
                return r
              }}
            />}
          </div>
        </div>
      ) : (
        <div className="grid place-items-center text-sm text-muted-foreground">대화를 고르거나 새 대화를 시작하세요.</div>
      )}

      <Dialog open={picking} onOpenChange={setPicking}>
        <DialogContent>
          <DialogHeader><DialogTitle>어느 에이전트와 대화할까요?</DialogTitle></DialogHeader>
          <ul className="max-h-96 space-y-1 overflow-auto">
            {agents.map((a) => (
              <li key={a.id}>
                <button className="w-full rounded-lg border p-3 text-left text-sm hover:border-input hover:bg-muted/50" onClick={() => create.mutate(a.id)} disabled={create.isPending}>
                  <div className="font-medium">{a.name} <span className="text-xs text-muted-foreground">v{a.latest_version_no}</span></div>
                  <div className="text-xs text-muted-foreground">{a.description}</div>
                </button>
              </li>
            ))}
          </ul>
        </DialogContent>
      </Dialog>
    </div>
  )
}
