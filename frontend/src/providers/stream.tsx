// SSE 스트림 하나로 채팅·워크플로 진행을 받는 provider.
// 스레드(thread_id = chat_session.id 또는 workflow_run.id)마다 연결을 하나만 열고, 듣는 화면이 없어지면 닫는다. 끊기면 다시 붙는다.
// EventSource 대신 fetch 로 읽는다: 다른 요청과 같은 인증(쿠키·헤더)을 쓸 수 있고, 목도 fetch 가로채기로 돈다.
import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useRef, type ReactNode } from 'react'
import { threadEventsUrl } from '@/api/client'
import type { StreamEvent } from '@/api/types'

type Listener = (e: StreamEvent) => void
type Subscribe = (threadId: string, fn: Listener) => () => void

const StreamContext = createContext<Subscribe | null>(null)

const RETRY_MS = [1000, 2000, 5000, 10000] // 끊기면 이 간격으로 다시 붙는다 (마지막 값을 계속 쓴다)
// 서버는 15초마다 빈 줄을 보낸다. 이만큼 아무것도 안 오면 끊긴 것으로 보고 다시 붙는다
// (개발 프록시처럼 서버가 꺼져도 연결을 안 닫는 경우가 있다)
const SILENCE_MS = 40_000

// text/event-stream 을 읽어 data 줄(JSON 한 줄)마다 onEvent 를 부른다. id 줄이 있으면 onId 로 알린다
async function readEvents(url: string, signal: AbortSignal, onEvent: Listener, onId: (id: string) => void) {
  const attempt = new AbortController()
  const stop = () => attempt.abort()
  signal.addEventListener('abort', stop)
  let silence = setTimeout(stop, SILENCE_MS)
  try {
    const res = await fetch(url, { headers: { Accept: 'text/event-stream' }, credentials: 'include', signal: attempt.signal })
    if (!res.ok || !res.body) throw new Error(`스트림 연결 실패 (${res.status})`)
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
    let buffer = ''
    for (;;) {
      const { value, done } = await reader.read()
      if (done) return
      clearTimeout(silence)
      silence = setTimeout(stop, SILENCE_MS)
      buffer += value
      const blocks = buffer.split(/\r?\n\r?\n/)
      buffer = blocks.pop() ?? ''
      for (const block of blocks) {
        const lines = block.split(/\r?\n/)
        const id = lines.find((l) => l.startsWith('id:'))?.slice(3).trim()
        const data = lines.filter((l) => l.startsWith('data:')).map((l) => l.slice(5).trimStart()).join('\n')
        if (data) onEvent(JSON.parse(data) as StreamEvent)
        if (id) onId(id)
      }
    }
  } finally {
    clearTimeout(silence)
    signal.removeEventListener('abort', stop)
  }
}

// 듣는 화면이 있는 동안 계속 붙어 있는다. 다시 붙을 때는 마지막으로 받은 id 뒤의 것만 받는다
async function follow(threadId: string, signal: AbortSignal, onEvent: Listener) {
  let lastId: string | null = null
  let failures = 0 // 이벤트를 받으면 0 으로 돌아간다
  while (!signal.aborted) {
    try {
      await readEvents(threadEventsUrl(threadId, lastId), signal, (e) => { failures = 0; onEvent(e) }, (id) => { lastId = id })
    } catch (err) {
      if (signal.aborted) return
      if (!(err instanceof DOMException && err.name === 'AbortError')) console.error(err) // 오래 조용해서 끊은 건 알리지 않는다
    }
    await new Promise((r) => setTimeout(r, RETRY_MS[Math.min(failures++, RETRY_MS.length - 1)]))
  }
}

export function StreamProvider({ children }: { children: ReactNode }) {
  const conns = useRef(new Map<string, { abort: AbortController; listeners: Set<Listener> }>())

  const subscribe = useCallback<Subscribe>((threadId, fn) => {
    let conn = conns.current.get(threadId)
    if (!conn) {
      const listeners = new Set<Listener>()
      const abort = new AbortController()
      void follow(threadId, abort.signal, (e) => listeners.forEach((l) => l(e)))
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
