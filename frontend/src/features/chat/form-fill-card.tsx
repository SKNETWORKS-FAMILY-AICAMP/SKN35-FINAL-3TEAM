// 대화로 채우는 중인 회사 양식 카드: 맞는지 확인할 값, 물어볼 것, 미리보기, 초안 받기.
// 단추는 모델을 부르지 않고 서버가 바로 고친다. 말로 답해도 된다 (채팅 → fill_form 도구).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, Download, FileText } from 'lucide-react'
import { useLayoutEffect, useRef, useState } from 'react'
import { toast } from 'sonner'
import { ApiRequestError } from '@/api/client'
import { documentsApi } from '@/api/documents'
import type { FormAnswer } from '@/api/types'
import { Button } from '@/components/ui/button'
import { cn, errorMessage } from '@/lib/utils'

const PAPER_WIDTH = 820 // 양식 본문이 줄바꿈 없이 들어가는 폭. 카드가 좁으면 통째로 줄여 보인다

// 양식 파일은 화면 테마와 상관없이 흰 종이로 보인다
const PAPER_CSS = `
body{margin:0;background:#fff;color:#15171c;width:${PAPER_WIDTH}px;box-sizing:border-box;padding:32px 40px;font:14px/1.7 Pretendard,"Apple SD Gothic Neo","Malgun Gothic",sans-serif}
p{margin:0;white-space:pre-wrap;tab-size:4}h4{margin:14px 0 4px}
table{border-collapse:collapse;width:100%;margin:6px 0}td{border:1px solid #9aa0ab;padding:4px 7px;vertical-align:top;word-break:keep-all;overflow-wrap:anywhere}
.c{border-radius:3px}.ok{background:#e3f0ff}.chk{background:#ffe9a8;box-shadow:inset 0 -2px #d99a00}
.unk{background:#fff4de;color:#a65b00;font-weight:600}.ask{box-shadow:inset 0 0 0 1.5px #4c5cff}`

const LEGEND = [
  ['bg-[#e3f0ff]', '채운 칸'], ['bg-[#ffe9a8]', '확인할 칸'], ['bg-white ring-1 ring-[#4c5cff] ring-inset', '물어보는 칸'],
] as const

function Preview({ html, title }: { html: string; title: string }) {
  const box = useRef<HTMLDivElement>(null)
  const [scale, setScale] = useState(1)
  useLayoutEffect(() => {
    const node = box.current
    if (!node) return
    const observer = new ResizeObserver(() => setScale(Math.min(1, node.clientWidth / (PAPER_WIDTH + 18)))) // 18: 세로 스크롤 자리
    observer.observe(node)
    return () => observer.disconnect()
  }, [])
  return (
    <div className="grid gap-1.5">
      <div className="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-muted-foreground">
        {LEGEND.map(([color, label]) => (
          <span key={label} className="inline-flex items-center gap-1"><span className={cn('inline-block h-3 w-4 rounded-[3px]', color)} />{label}</span>
        ))}
      </div>
      <div ref={box} className="h-80 overflow-hidden rounded-lg border bg-white">
        {/* sandbox: 직원이 쓴 글이 들어간 화면이라 스크립트를 막는다 */}
        <iframe title={`${title} 미리보기`} sandbox="" srcDoc={`<!doctype html><meta charset="utf-8"><style>${PAPER_CSS}</style>${html}`}
          className="origin-top-left border-0" style={{ width: PAPER_WIDTH + 18, height: `${100 / scale}%`, transform: `scale(${scale})` }} />
      </div>
    </div>
  )
}

export function FormFillCard({ documentId, busy }: { documentId: string; busy: boolean }) {
  const qc = useQueryClient()
  const [open, setOpen] = useState(true)
  const key = ['form-fill', documentId]
  const { data: form, error } = useQuery({
    queryKey: key, queryFn: () => documentsApi.library.form(documentId),
    retry: (count, e) => !(e instanceof ApiRequestError && e.status === 404) && count < 2,
  })
  const answer = useMutation({
    mutationFn: (b: FormAnswer) => documentsApi.library.answerForm(documentId, b),
    onSuccess: (next) => qc.setQueryData(key, next),
    onError: (e) => toast.error(errorMessage(e)),
  })
  if (error) return <p className="text-xs text-muted-foreground">양식 초안을 열지 못했어요. 내 문서함에서 지웠다면 다시 만들어 달라고 말해 주세요.</p>
  if (!form) return null

  const locked = busy || answer.isPending
  const say = (label: string, cells: string[], value: FormAnswer['answer'], primary = false) => (
    <Button type="button" size="sm" variant={primary ? 'default' : 'outline'} disabled={locked}
      onClick={() => answer.mutate({ cells, answer: value })}>{label}</Button>
  )
  const done = !form.checks.length && !form.questions.length
  return (
    <section aria-label={`${form.title} 초안`} className="grid w-full max-w-2xl gap-3 rounded-xl border bg-card px-4 py-3 shadow-xs">
      <header className="flex items-center gap-3">
        <FileText className="size-5 shrink-0 text-muted-foreground" />
        <div className="grid min-w-0 flex-1">
          <span className="truncate text-sm font-semibold" title={form.title}>{form.title}</span>
          <span className="text-[11px] text-muted-foreground">{form.filled}칸 채움 · 내 문서함에 저장됨</span>
        </div>
        <Button asChild size="sm" variant="outline">
          <a href={documentsApi.library.downloadUrl(documentId, 'docx')} download><Download /> {form.file_kind.toUpperCase()} 받기</a>
        </Button>
      </header>

      {!!form.checks.length && (
        <div className="grid gap-2 border-t pt-3">
          <div className="flex items-center justify-between gap-2">
            <strong className="text-xs font-semibold text-strong">이 값이 맞나요?</strong>
            {form.checks.length > 1 && say('모두 맞아요', form.checks.map((c) => c.name), 'right')}
          </div>
          {form.checks.map((c) => (
            <div key={c.name} className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
              <div className="grid min-w-48 flex-1">
                <span className="text-sm break-words">{c.name}: <b className="font-semibold">{c.value}</b></span>
                {c.note && <span className="text-xs text-muted-foreground">{c.note}</span>}
              </div>
              <div className="flex gap-1.5">{say('맞아요', [c.name], 'right', true)}{say('아니에요', [c.name], 'wrong')}</div>
            </div>
          ))}
        </div>
      )}

      {!!form.questions.length && (
        <div className="grid gap-2 border-t pt-3">
          <strong className="text-xs font-semibold text-strong">
            아래 채팅창에 답해 주세요{form.more_questions > 0 && <span className="font-normal text-muted-foreground"> · 이어서 물어볼 것 {form.more_questions}가지</span>}
          </strong>
          {form.questions.map((q) => (
            <div key={q.cells.join()} className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
              <span className="min-w-48 flex-1 text-sm break-words">{q.text}</span>
              <div className="flex gap-1.5">{say('비워 두기', q.cells, 'blank')}{say('모르겠어요', q.cells, 'unknown')}</div>
            </div>
          ))}
        </div>
      )}

      {!!form.overflow.length && <p className="text-xs text-muted-foreground">양식에 자리가 모자라 넣지 못했어요: {form.overflow.join(', ')}</p>}
      {done && <p className="border-t pt-3 text-sm">더 여쭤볼 내용이 없어요. 초안을 확인하고 받아 주세요.</p>}

      <div className="grid gap-2 border-t pt-2">
        <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
          className="flex w-fit items-center gap-1 text-xs font-semibold text-strong hover:text-foreground">
          미리보기 <ChevronDown className={cn('size-3.5 transition-transform', open && 'rotate-180')} />
        </button>
        {open && <Preview html={form.html} title={form.title} />}
      </div>
    </section>
  )
}
