// 대화 패널: 채팅 화면과 빌더의 테스트 채팅이 같이 쓴다.
// 메시지를 보내면 실행이 시작되고, 진행은 스레드 이벤트(SSE)로 받아 그린다.
import { useQueryClient } from '@tanstack/react-query'
import { Bot, Brain, CheckCircle2, CircleDashed, Hourglass, Loader2, XCircle } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import { toast } from 'sonner'
import type { Approval, ChatMessage, RunStarted, RunStep, StreamEvent } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { ApprovalCard, ApprovalCardById } from '@/features/approvals/approval-card'
import { Markdown } from '@/features/chat/markdown'
import { errorMessage } from '@/lib/utils'
import { useThreadEvents } from '@/providers/stream'

const STEP_ICON: Record<RunStep['status'], React.ReactNode> = {
  running: <Loader2 className="size-3.5 animate-spin" />,
  done: <CheckCircle2 className="size-3.5 text-success" />,
  failed: <XCircle className="size-3.5 text-destructive" />,
  waiting: <Hourglass className="size-3.5 text-warning" />,
}
const STEP_KIND = { tool: '도구', subagent: '서브에이전트', todo: '할 일' }

function Steps({ steps }: { steps: RunStep[] }) {
  return (
    <ul className="mb-2 space-y-1 border-l-2 pl-3 text-xs text-muted-foreground">
      {steps.map((s) => (
        <li key={s.id} className="flex items-center gap-1.5">
          {STEP_ICON[s.status]}
          <span className="text-foreground/70">{STEP_KIND[s.kind]}</span> {s.label}
          {s.detail && <span className="truncate">· {s.detail}</span>}
        </li>
      ))}
    </ul>
  )
}

const NO_MESSAGES: ChatMessage[] = []

export function ChatPanel({ threadId: initialThreadId, initialMessages = NO_MESSAGES, send, placeholder, disabled }: {
  threadId?: string | null // 없으면 첫 send 가 돌려준 thread_id 를 쓴다 (테스트 채팅)
  initialMessages?: ChatMessage[] // 처음 한 번만 읽는다. 대화가 바뀌면 key 로 새로 그린다
  send: (text: string, threadId: string | null) => Promise<RunStarted>
  placeholder?: string
  disabled?: boolean
}) {
  const qc = useQueryClient()
  const [threadId, setThreadId] = useState(initialThreadId ?? null)
  const [messages, setMessages] = useState(initialMessages)
  const [approvals, setApprovals] = useState<Record<number, Approval>>({})
  const [running, setRunning] = useState(false)
  const [failure, setFailure] = useState<string | null>(null) // 마지막 실행이 실패했으면 그 이유
  const [text, setText] = useState('')
  const bottom = useRef<HTMLDivElement>(null)

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, approvals])

  const updateAssistant = (id: string, fn: (m: ChatMessage) => ChatMessage) =>
    setMessages((ms) => {
      const found = ms.some((m) => m.id === id)
      const base: ChatMessage = { id, role: 'assistant', content: '', steps: [], created_at: new Date().toISOString() }
      return found ? ms.map((m) => (m.id === id ? fn(m) : m)) : [...ms, fn(base)]
    })

  useThreadEvents(threadId, (e: StreamEvent) => {
    switch (e.type) {
      case 'run_started':
        setFailure(null)
        return setRunning(true)
      case 'run_finished':
        setRunning(false)
        if (e.status === 'failed') setFailure(e.error ?? '실행이 실패했어요.')
        return
      case 'message_delta':
        return updateAssistant(e.message_id, (m) => ({ ...m, content: m.content + e.text }))
      case 'step':
        return updateAssistant(e.message_id, (m) => {
          const steps = m.steps ?? []
          const i = steps.findIndex((s) => s.id === e.step.id)
          return { ...m, steps: i >= 0 ? steps.map((s, j) => (j === i ? e.step : s)) : [...steps, e.step] }
        })
      case 'memory_updated':
        qc.invalidateQueries({ queryKey: ['memories'] })
        return updateAssistant(e.message_id, (m) => ({ ...m, memory_updated: true }))
      case 'approval_required':
        qc.invalidateQueries({ queryKey: ['approvals'] })
        setApprovals((a) => ({ ...a, [e.approval.id]: e.approval }))
        if (e.message_id)
          updateAssistant(e.message_id, (m) => ({ ...m, approval_ids: [...(m.approval_ids ?? []), e.approval.id] }))
        return
    }
  })

  const submit = async () => {
    const t = text.trim()
    if (!t || running) return
    setText('')
    setMessages((ms) => [...ms, { id: `local-${Date.now()}`, role: 'user', content: t, created_at: new Date().toISOString() }])
    setRunning(true)
    setFailure(null)
    try {
      const r = await send(t, threadId)
      setThreadId(r.thread_id)
    } catch (e) {
      setRunning(false)
      toast.error(errorMessage(e))
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex-1 overflow-auto">
       <div className="mx-auto grid w-full max-w-[860px] gap-6 px-6 pt-7 pb-4">
        {!messages.length && <p className="pt-10 text-center text-sm text-muted-foreground">메시지를 보내 대화를 시작하세요.</p>}
        {messages.map((m) => m.role === 'user' ? (
          <div key={m.id} className="max-w-[min(640px,82%)] justify-self-end rounded-[14px_14px_4px_14px] bg-accent px-3.5 py-2.5 leading-relaxed whitespace-pre-wrap">
            {m.content}
          </div>
        ) : (
          <div key={m.id} className="grid grid-cols-[32px_minmax(0,1fr)] items-start gap-3">
            <span aria-hidden className="grid size-8 place-items-center rounded-[10px] bg-muted text-strong"><Bot className="size-4" /></span>
            <div className="grid min-w-0 gap-2.5 pt-1">
              {!!m.steps?.length && <Steps steps={m.steps} />}
              {m.approval_ids?.map((id) =>
                <div key={id}>
                  {approvals[id] ? <ApprovalCard approval={approvals[id]} compact /> : <ApprovalCardById id={id} compact />}
                </div>)}
              {m.content && <Markdown text={m.content} />}
              {m.memory_updated && (
                <Link to="/memories" className="inline-flex w-fit items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground">
                  <Brain className="size-3.5" /> 기억했어요 · 보기
                </Link>
              )}
            </div>
          </div>
        ))}
        {failure && !running && (
          <div role="alert" className="flex items-center gap-2 rounded-lg border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive">
            <XCircle className="size-4 shrink-0" /> {failure} 다시 보내 보세요.
          </div>
        )}
        {running && (
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <CircleDashed className="size-3.5 animate-spin" /> 실행 중…
          </div>
        )}
        <div ref={bottom} />
       </div>
      </div>
      <form className="mx-auto flex w-full max-w-[860px] gap-2 px-6 pt-2 pb-5" onSubmit={(e) => { e.preventDefault(); void submit() }}>
        <Textarea
          className="min-h-10 flex-1 resize-none"
          autoFocus
          rows={2}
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
        <Button type="submit" disabled={disabled || running || !text.trim()}>보내기</Button>
      </form>
    </div>
  )
}
