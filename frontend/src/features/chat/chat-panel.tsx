// 대화 패널: 채팅 화면과 빌더의 테스트 채팅이 같이 쓴다.
// 메시지를 보내면 실행이 시작되고, 진행은 스레드 이벤트(SSE)로 받아 그린다.
import { useQueryClient } from '@tanstack/react-query'
import { ArrowUp, Brain, Square, XCircle } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import { toast } from 'sonner'
import type { Approval, ChatMessage, RunStarted, StreamEvent } from '@/api/types'
import type { MessageAttachment } from '@/api/me'
import { Button } from '@/components/ui/button'
import { ApprovalCard, ApprovalCardById } from '@/features/approvals/approval-card'
import { AgentIcon } from '@/features/chat/agent-icon'
import { useAttachmentTray } from '@/features/chat/attachment-tray'
import { AttachButtons, AttachmentChips, SentAttachments } from '@/features/chat/attachments'
import { FormFillCard } from '@/features/chat/form-fill-card'
import { Markdown } from '@/features/chat/markdown'
import { addStep, formatSeconds, hasWork, RunProgress, StepsSummary, type TimedStep } from '@/features/chat/run-steps'
import { ConnectionNotice } from '@/features/connections/connection-notice'
import { DocumentCard } from '@/features/documents/document-card'
import { cn, errorMessage } from '@/lib/utils'
import { useThreadEvents } from '@/providers/stream'

const NO_MESSAGES: ChatMessage[] = []
const NO_TOOLS: string[] = []

// 대화 기록의 사용자 메시지에는 붙인 파일 목록이 같이 온다 (서버 live_runs.py 의 attachments)
// seconds: 이 화면에서 보낸 질문에 답이 오기까지 걸린 시간 (보낸 순간 → 답 도착). 지난 대화 기록에는 없다.
type Shown = Omit<ChatMessage, 'steps'> & { steps?: TimedStep[]; attachments?: MessageAttachment[]; seconds?: number }

const clock = (iso: string) => {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit' })
}

export function ChatPanel({ threadId: initialThreadId, initialMessages = NO_MESSAGES, send, stop, placeholder, disabled, agentId, agentName, attachments = false, tools = NO_TOOLS, initialText, onInitialSent }: {
  threadId?: string | null // 없으면 첫 send 가 돌려준 thread_id 를 쓴다 (테스트 채팅)
  initialMessages?: ChatMessage[] // 처음 한 번만 읽는다. 대화가 바뀌면 key 로 새로 그린다
  send: (text: string, threadId: string | null, attachmentIds: number[]) => Promise<RunStarted> // attachmentIds: 다 읽은 첨부 (attachments 를 켤 때만 찬다)
  stop?: () => Promise<void>
  placeholder?: string
  disabled?: boolean
  agentId?: number | null // 답 옆 아이콘 색 (채팅 목록과 같은 색)
  agentName?: string | null // 답 말풍선 위에 붙는 이름
  attachments?: boolean // 파일 붙이기 (대화만. 빌더 시험 대화는 서버가 첨부를 안 받는다)
  tools?: string[] // 이 에이전트가 쓰는 도구 id. 연결하지 않은 계정이 필요하면 입력칸 위에 알려 준다
  initialText?: string // 열자마자 한 번 보낼 글 (홈 입력칸에서 넘어온 첫 질문)
  onInitialSent?: () => void // initialText 를 보냈다 (다시 열어도 또 보내지 않게 부모가 지운다)
}) {
  const qc = useQueryClient()
  const [threadId, setThreadId] = useState(initialThreadId ?? null)
  const [messages, setMessages] = useState<Shown[]>(initialMessages)
  const tray = useAttachmentTray()
  const [approvals, setApprovals] = useState<Record<number, Approval>>({})
  const [running, setRunning] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [sending, setSending] = useState(false)
  const [failure, setFailure] = useState<string | null>(null) // 마지막 실행이 실패했으면 그 이유
  const [text, setText] = useState('')
  const [answered, setAnswered] = useState(false) // 이번 실행의 답이 왔다 (실행이 끝났다는 소식은 조금 뒤에 온다)
  const [sentAt, setSentAt] = useState<number | null>(null) // 이 화면에서 질문을 보낸 시각 (답 시간 재기)
  const sentAtRef = useRef<number | null>(null)
  const bottom = useRef<HTMLDivElement>(null)

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, approvals])

  // savedId: 답이 이미 저장된 번호. 그 답이 화면에 있으면(끝나는 순간 연 대화) 거기에 붙이고, 진행 단계로 만든 말풍선은 지운다
  const updateAssistant = (id: string, fn: (m: Shown) => Shown, savedId?: string | null) =>
    setMessages((ms) => {
      if (savedId && ms.some((m) => m.id === savedId)) return ms.filter((m) => m.id !== id).map((m) => (m.id === savedId ? fn(m) : m))
      const found = ms.some((m) => m.id === id)
      const base: Shown = { id, role: 'assistant', content: '', steps: [], created_at: new Date().toISOString() }
      return found ? ms.map((m) => (m.id === id ? fn(m) : m)) : [...ms, fn(base)]
    })

  useThreadEvents(threadId, (e: StreamEvent) => {
    switch (e.type) {
      case 'run_started':
        setFailure(null)
        setAnswered(false)
        return setRunning(true)
      case 'run_finished':
        setRunning(false)
        sentAtRef.current = null
        setSentAt(null)
        if (e.status === 'failed') setFailure(e.error ?? '실행이 실패했어요.')
        return
      case 'message_delta':
        setAnswered(true)
        return updateAssistant(e.message_id, (m) => (m.id === e.saved_id ? m : { ...m, content: m.content + e.text,
          seconds: m.seconds ?? (sentAtRef.current ? (Date.now() - sentAtRef.current) / 1000 : undefined) }), e.saved_id)
      case 'step': {
        const now = Date.now()
        const askedAt = sentAtRef.current
        return updateAssistant(e.message_id, (m) => ({ ...m, steps: addStep(m.steps ?? [], e.step, askedAt, now) }))
      }
      case 'memory_updated':
        qc.invalidateQueries({ queryKey: ['memories'] })
        return updateAssistant(e.message_id, (m) => ({ ...m, memory: { saved: e.saved, reason: e.reason } }), e.saved_id)
      case 'documents':
        qc.invalidateQueries({ queryKey: ['library'] }) // 문서함 목록
        qc.invalidateQueries({ queryKey: ['form-fill'] }) // 채우는 중인 양식 카드
        return updateAssistant(e.message_id, (m) => ({ ...m, documents: e.documents }), e.saved_id)
      case 'approval_required':
        qc.invalidateQueries({ queryKey: ['approvals'] })
        setApprovals((a) => ({ ...a, [e.approval.id]: e.approval }))
        if (e.message_id)
          updateAssistant(e.message_id, (m) => ({ ...m, approval_ids: [...(m.approval_ids ?? []), e.approval.id] }))
        return
    }
  })

  const submit = async (value: string = text) => {
    const t = value.trim()
    if (!t || disabled || running || sending || stopping || tray.blocked) return
    const files = tray.ready
    if (value === text) setText('')
    setMessages((ms) => [...ms, { id: `local-${Date.now()}`, role: 'user', content: t, created_at: new Date().toISOString(),
      attachments: files.map((f) => ({ file_id: String(f.id), filename: f.filename })) }])
    setRunning(true)
    setAnswered(false)
    setSending(true)
    setFailure(null)
    const now = Date.now()
    sentAtRef.current = now
    setSentAt(now)
    try {
      const r = await send(t, threadId, files.map((f) => f.id))
      tray.clear()
      setThreadId(r.thread_id)
    } catch (e) {
      setRunning(false)
      setSentAt(null)
      sentAtRef.current = null
      toast.error(errorMessage(e))
    } finally {
      setSending(false)
    }
  }

  const initialSent = useRef(false)
  useEffect(() => {
    if (!initialText || initialSent.current) return
    initialSent.current = true
    onInitialSent?.()
    void submit(initialText)
    // 처음 한 번만 (initialText 는 열 때 정해진다)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const stopRun = async () => {
    if (!stop || stopping) return
    setStopping(true)
    try {
      await stop()
      setRunning(false)
      sentAtRef.current = null
      setSentAt(null)
      toast.success('실행을 멈췄어요.')
    } catch (error) {
      toast.error(errorMessage(error))
    } finally {
      setStopping(false)
    }
  }

  // 같은 양식을 여러 번에 걸쳐 채워도 카드는 마지막 답 아래에 하나만 둔다
  const lastFormMessage: Record<string, string> = {}
  for (const m of messages) for (const doc of m.documents ?? []) if (doc.fillable_form) lastFormMessage[doc.document_id] = m.id

  // 도는 중에 진행 단계가 먼저 온 답: 그 말풍선 자리에 하고 있는 일을 쌓는다
  const last = messages[messages.length - 1]
  const pendingId = running && last?.role === 'assistant' && !last.content ? last.id : null

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex-1 overflow-auto">
       <div className="mx-auto grid w-full max-w-[860px] gap-5 px-6 pt-7 pb-4">
        {!messages.length && <p className="pt-10 text-center text-sm text-muted-foreground">메시지를 보내 대화를 시작하세요.</p>}
        {messages.map((m) => m.role === 'user' ? (
          // 내 메시지: 오른쪽 파란 말풍선 (메신저처럼)
          <div key={m.id} className="grid max-w-[min(640px,80%)] justify-items-end gap-1 justify-self-end">
            {!!m.attachments?.length && <SentAttachments files={m.attachments} />}
            <div className="rounded-2xl rounded-br-md bg-primary px-4 py-2.5 leading-relaxed whitespace-pre-wrap text-primary-foreground shadow-xs">{m.content}</div>
            <span className="px-1 text-[11px] text-muted-foreground">{clock(m.created_at)}</span>
          </div>
        ) : (
          // 에이전트 답: 왼쪽 아이콘 + 이름 + 흰 말풍선
          <div key={m.id} className="grid grid-cols-[32px_minmax(0,1fr)] items-start gap-3 pr-[6%]">
            <AgentIcon agentId={agentId} name={agentName} />
            <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] justify-items-start gap-1.5">
              <span className="text-xs font-semibold text-strong">{agentName ?? '에이전트'}</span>
              {m.id === pendingId ? <RunProgress steps={m.steps ?? []} askedAt={sentAt} />
                : !!m.steps?.length && (hasWork(m.steps) || !m.content) && <StepsSummary steps={m.steps} seconds={m.seconds} />}
              {m.approval_ids?.map((id) =>
                <div key={id} className="w-full">
                  {approvals[id] ? <ApprovalCard approval={approvals[id]} compact /> : <ApprovalCardById id={id} compact />}
                </div>)}
              {m.content && (
                <div className="max-w-full rounded-2xl rounded-tl-md border bg-card px-4 py-3 shadow-xs">
                  <Markdown text={m.content} />
                </div>
              )}
              {m.documents?.map((doc) => !doc.fillable_form ? <DocumentCard key={doc.document_id} doc={doc} />
                : lastFormMessage[doc.document_id] === m.id && <FormFillCard key={doc.document_id} documentId={doc.document_id} busy={running || !!disabled} />)}
              {m.memory && (
                <Link to="/memories" className="inline-flex w-fit items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground">
                  <Brain className="size-3.5" /> {m.memory.saved ? '기억했어요 · 보기' : `기억하지 못했어요 · ${m.memory.reason}`}
                </Link>
              )}
              {m.id !== pendingId && (
                <span className="px-1 text-[11px] text-muted-foreground" title={m.seconds != null ? '질문을 보낸 뒤 답이 올 때까지 걸린 시간' : undefined}>
                  {clock(m.created_at)}{m.seconds != null && !hasWork(m.steps) && ` · ${formatSeconds(m.seconds)} 걸림`}
                </span>
              )}
            </div>
          </div>
        ))}
        {failure && !running && (
          <div role="alert" className="flex items-center gap-2 rounded-lg border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive">
            <XCircle className="size-4 shrink-0" /> {failure} 다시 보내 보세요.
          </div>
        )}
        {running && !pendingId && !answered && (
          <div className="grid grid-cols-[32px_minmax(0,1fr)] items-start gap-3">
            <AgentIcon agentId={agentId} name={agentName} />
            <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] justify-items-start gap-1.5">
              <span className="text-xs font-semibold text-strong">{agentName ?? '에이전트'}</span>
              <RunProgress steps={[]} askedAt={sentAt} />
            </div>
          </div>
        )}
        <div ref={bottom} />
       </div>
      </div>
      <form className="mx-auto w-full max-w-[860px] px-6 pt-2 pb-5" onSubmit={(e) => { e.preventDefault(); void submit() }}>
        {!disabled && <ConnectionNotice tools={tools} className="mb-2" />}
        <div className={cn('rounded-2xl border bg-card px-4 pt-3 pb-2.5 shadow-xs focus-within:border-ring', disabled && 'opacity-60')}>
          {attachments && <AttachmentChips tray={tray} />}
          <textarea
            className="block max-h-48 min-h-10 w-full resize-none bg-transparent text-sm leading-relaxed outline-none placeholder:text-muted-foreground disabled:cursor-not-allowed"
            autoFocus
            rows={2}
            aria-label="메시지"
            placeholder={placeholder ?? '메시지 입력 (Enter 보내기, Shift+Enter 줄바꿈)'}
            value={text}
            disabled={disabled}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                void submit()
              }
            }}
          />
          <div className="flex items-center justify-end gap-2">
            {attachments && <div className="mr-auto flex items-center gap-0.5"><AttachButtons tray={tray} disabled={disabled} /></div>}
            <span className="min-w-0 truncate text-xs text-muted-foreground">{attachments && tray.blocked ? tray.blocked : 'Enter 보내기 · Shift+Enter 줄바꿈'}</span>
            {running && stop ? <Button type="button" size="sm" variant="outline" disabled={sending || stopping}
              onClick={() => void stopRun()}><Square />{stopping ? '멈추는 중…' : '멈추기'}</Button> :
            <Button type="submit" size="icon-sm" className="rounded-full" disabled={disabled || running || sending || stopping || !text.trim() || (attachments && !!tray.blocked)} aria-label="보내기" title="보내기">
              <ArrowUp />
            </Button>}
          </div>
        </div>
      </form>
    </div>
  )
}
