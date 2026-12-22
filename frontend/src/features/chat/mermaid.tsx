// 답 안의 ```mermaid 코드 블록을 흐름도 그림으로 그린다 (브라우저 안에서만, 서버·외부로 보내지 않는다).
// mermaid 는 크기가 커서 이 블록이 처음 나올 때만 불러온다. 문법이 틀리면 그림 대신 코드를 그대로 보여 준다.
// securityLevel 'strict': 글 안의 HTML·클릭 동작을 막는다 (모델이 쓴 코드를 그리기 때문).
import { Code2, Image } from 'lucide-react'
import { useEffect, useId, useState } from 'react'
import { useTheme } from '@/lib/theme'

type Drawn = { svg: string } | { error: true } | null

export function MermaidDiagram({ code }: { code: string }) {
  const theme = useTheme()
  const id = `mermaid-${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`
  const [drawn, setDrawn] = useState<Drawn>(null)
  const [showCode, setShowCode] = useState(false)

  useEffect(() => {
    let alive = true
    void import('mermaid').then(async ({ default: mermaid }) => {
      mermaid.initialize({ startOnLoad: false, securityLevel: 'strict', theme: theme === 'dark' ? 'dark' : 'default' })
      try {
        const { svg } = await mermaid.render(id, code)
        if (alive) setDrawn({ svg })
      } catch {
        document.getElementById(`d${id}`)?.remove() // 실패하면 mermaid 가 남긴 오류 그림을 치운다
        if (alive) setDrawn({ error: true })
      }
    })
    return () => { alive = false }
  }, [code, id, theme])

  const source = <pre className="overflow-x-auto rounded-lg bg-muted p-3 font-mono text-[12.5px]"><code>{code}</code></pre>
  if (drawn && 'error' in drawn) {
    return (
      <div className="my-2 grid gap-1">
        <span className="text-xs text-muted-foreground">흐름도 문법이 맞지 않아 그림으로 그리지 못했어요.</span>
        {source}
      </div>
    )
  }
  return (
    <div className="my-2 grid gap-1.5">
      {showCode ? source : drawn
        ? <div className="overflow-x-auto rounded-lg border bg-background p-3 [&_svg]:mx-auto [&_svg]:h-auto [&_svg]:max-w-full"
            dangerouslySetInnerHTML={{ __html: drawn.svg }} />
        : <div className="rounded-lg border bg-background p-3 text-xs text-muted-foreground">흐름도를 그리는 중…</div>}
      <button type="button" onClick={() => setShowCode((v) => !v)}
        className="inline-flex w-fit items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
        {showCode ? <><Image className="size-3.5" /> 그림 보기</> : <><Code2 className="size-3.5" /> 코드 보기</>}
      </button>
    </div>
  )
}
