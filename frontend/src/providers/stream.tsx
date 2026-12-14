// SSE 스트림 하나로 채팅·워크플로 진행을 받는 provider.
// 스레드(thread_id = chat_session.id 또는 workflow_run.id)마다 연결을 하나만 열고, 듣는 화면이 없어지면 닫는다.
// EventSource 대신 fetch 로 읽는다: 다른 요청과 같은 인증(쿠키·헤더)을 쓸 수 있고, 목도 fetch 가로채기로 돈다.
import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useRef, type ReactNode } from 'react'
import { threadEventsUrl } from '@/api/client'
import type { StreamEvent } from '@/api/types'

type Listener = (e: StreamEvent) => void
type Subscribe = (threadId: string, fn: Listener) => () => void

const StreamContext = createContext<Subscribe | null>(null)

// text/event-stream 을 읽어 data 줄(JSON 한 줄)마다 onEvent 를 부른다
async function readEvents(url: string, signal: AbortSignal, onEvent: Listener) {
  const res = await fetch(url, { headers: { Accept: 'text/event-stream' }, credentials: 'include', signal })
  if (!res.ok || !res.body) throw new Error(`스트림 연결 실패 (${res.status})`)
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) return
    buffer += value
    const blocks = buffer.split(/\r?\n\r?\n/)
    buffer = blocks.pop() ?? ''
    for (const block of blocks) {
      const data = block.split(/\r?\n/).filter((l) => l.startsWith('data:')).map((l) => l.slice(5).trimStart()).join('\n')
      if (data) onEvent(JSON.parse(data) as StreamEvent)
    }
  }
}

export function StreamProvider({ children }: { children: ReactNode }) {
  const conns = useRef(new Map<string, { abort: AbortController; listeners: Set<Listener> }>())

  const subscribe = useCallback<Subscribe>((threadId, fn) => {
    let conn = conns.current.get(threadId)
    if (!conn) {
      const listeners = new Set<Listener>()
      const abort = new AbortController()
      readEvents(threadEventsUrl(threadId), abort.signal, (e) => listeners.forEach((l) => l(e))).catch((err) => {
        if (!abort.signal.aborted) console.error(err)
      })
      conn = { abort, listeners }
      conns.current.set(threadId, conn)
    }
    conn.listeners.add(fn)
    return () => {
      conn.listeners.delete(fn)
      if (!conn.listeners.size) {
        conn.abort.abort()
        conns.current.delete(threadId)
      }
    }
  }, [])

  return <StreamContext.Provider value={subscribe}>{children}</StreamContext.Provider>
}

// threadId 가 있는 동안 그 스레드 이벤트를 받는다. handler 는 매번 바뀌어도 다시 연결하지 않는다.
export function useThreadEvents(threadId: string | null | undefined, handler: Listener) {
  const subscribe = useContext(StreamContext)
  if (!subscribe) throw new Error('StreamProvider 안에서 써야 합니다.')
  const latest = useRef(handler)
  useLayoutEffect(() => {
    latest.current = handler
  })
  useEffect(() => {
    if (!threadId) return
    return subscribe(threadId, (e) => latest.current(e))
  }, [threadId, subscribe])
}
