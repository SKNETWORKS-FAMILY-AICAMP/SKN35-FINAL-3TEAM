// 에이전트 답 본문: 마크다운(제목·목록·표·인용·코드·굵게)을 그린다. HTML 은 해석하지 않는다 (react-markdown 기본).
// ```mermaid 코드 블록은 흐름도 그림으로 그린다 (features/chat/mermaid.tsx).
// 그림 링크는 이 사이트 주소일 때만 불러온다. 외부 주소(예: 모델이 쓴 mermaid.ink 링크)를 열면 주소에 담긴 업무 내용이 밖으로 나간다.
import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { MermaidDiagram } from '@/features/chat/mermaid'

const MERMAID = 'language-mermaid'
const sameSite = (src?: string) => {
  try { return !!src && new URL(src, location.href).origin === location.origin } catch { return false }
}
const isMermaid = (node: unknown) => {
  const first = (node as { children?: { tagName?: string; properties?: { className?: unknown } }[] } | undefined)?.children?.[0]
  const names = first?.tagName === 'code' ? first.properties?.className : undefined
  return Array.isArray(names) && names.includes(MERMAID)
}

const COMPONENTS: Components = {
  h1: ({ children }) => <p className="mt-3 text-base font-bold first:mt-0">{children}</p>,
  h2: ({ children }) => <p className="mt-3 text-[15px] font-bold first:mt-0">{children}</p>,
  h3: ({ children }) => <p className="mt-2.5 font-bold first:mt-0">{children}</p>,
  h4: ({ children }) => <p className="mt-2 font-semibold first:mt-0">{children}</p>,
  p: ({ children }) => <p className="my-2 first:mt-0 last:mb-0">{children}</p>,
  ul: ({ children }) => <ul className="my-2 list-disc space-y-1 pl-5">{children}</ul>,
  ol: ({ children }) => <ol className="my-2 list-decimal space-y-1 pl-5">{children}</ol>,
  blockquote: ({ children }) => <blockquote className="my-2 border-l-2 border-input pl-3 text-strong">{children}</blockquote>,
  a: ({ children, href }) => <a href={href} target="_blank" rel="noreferrer" className="text-primary underline-offset-2 hover:underline">{children}</a>,
  code: ({ children, className }) => className === MERMAID
    ? <MermaidDiagram code={String(children).replace(/\n$/, '')} />
    : className
      ? <code className={className}>{children}</code>
      : <code className="rounded bg-muted px-1 py-0.5 font-mono text-[12.5px]">{children}</code>,
  pre: ({ children, node }) => isMermaid(node)
    ? <>{children}</> // 그림은 코드 상자(pre) 밖에 그린다
    : <pre className="my-2 overflow-x-auto rounded-lg bg-muted p-3 font-mono text-[12.5px]">{children}</pre>,
  table: ({ children }) => <div className="my-2 overflow-x-auto rounded-lg border"><table className="w-full text-[13px]">{children}</table></div>,
  th: ({ children, style }) => <th style={style} className="border-b bg-muted/60 px-3 py-2 text-left font-semibold whitespace-nowrap text-muted-foreground">{children}</th>,
  td: ({ children, style }) => <td style={style} className="border-b px-3 py-2 align-top tabular-nums [tr:last-child>&]:border-0">{children}</td>,
  hr: () => <hr className="my-3 border-border" />,
  img: ({ src, alt }) => sameSite(src)
    ? <img src={src} alt={alt ?? ''} className="my-2 max-w-full rounded-lg border" />
    : <span className="text-xs text-muted-foreground">[그림{alt ? `: ${alt}` : ''} · 외부 주소라 불러오지 않았어요]</span>,
}

export function Markdown({ text }: { text: string }) {
  return (
    <div className="leading-relaxed [overflow-wrap:anywhere]">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={COMPONENTS}>{text}</ReactMarkdown>
    </div>
  )
}
