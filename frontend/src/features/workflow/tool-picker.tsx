// 도구 고르기 창. 이름·설명·분류로 찾고, 분류별로 묶어 설명과 함께 보인다. 발송 도구와 스스로 승인을 요구하는 도구는 '승인 필요' 표시.
// 외부 MCP 도구는 넘길 값이 영문 그대로라 여기서 고르지 않는다 (에이전트에 넣어 쓴다). 전에 골라 둔 칸은 그대로 돌고 안내만 보인다.
import { Search, Wrench } from 'lucide-react'
import { useState } from 'react'
import type { ToolOption } from '@/api/types'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { useT } from '@/lib/i18n'
import { cn } from '@/lib/utils'

const OTHER = '기타'

export function ToolPicker({ tools, value, onChange }: { tools: ToolOption[]; value: string; onChange: (tool: ToolOption) => void }) {
  const t = useT()
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const current = tools.find((o) => o.id === value)
  const q = query.trim().toLowerCase()
  const hits = tools.filter((o) => !o.mcp_extra && (!q || [o.display_name, o.id, o.description, o.category].some((x) => x?.toLowerCase().includes(q))))
  const groups = [...new Set(hits.map((o) => o.category || OTHER))].sort((a, b) => (a === OTHER ? 1 : b === OTHER ? -1 : a.localeCompare(b)))
  const pick = (o: ToolOption) => { onChange(o); setOpen(false); setQuery('') }
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}
        className="flex w-full items-start gap-2.5 rounded-lg border bg-background px-3 py-2.5 text-left hover:border-input hover:bg-surface-2">
        <Wrench className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
        {current ? (
          <span className="grid min-w-0 gap-0.5">
            <span className="text-sm font-medium">{current.display_name}</span>
            {current.description && <span className="line-clamp-2 text-xs text-muted-foreground">{current.description}</span>}
          </span>
        ) : <span className="text-sm text-muted-foreground">{t('도구 고르기')}</span>}
      </button>
      {current?.mcp_extra && <p className="rounded-md bg-warning/10 px-2 py-1.5 text-xs text-warning">{t('외부 MCP 도구예요. 이 도구를 넣은 에이전트를 만들어 에이전트 단계로 옮기는 것을 권해요.')}</p>}
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="flex max-h-[80vh] flex-col sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>{t('도구 고르기')}</DialogTitle>
            <DialogDescription>{t('이 단계에서 모델 없이 바로 부를 도구를 골라요.')}</DialogDescription>
          </DialogHeader>
          <div className="relative">
            <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
            <Input autoFocus className="pl-9" value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t('이름·설명·분류로 찾기')} aria-label={t('도구 찾기')} />
          </div>
          <div className="-mx-1 min-h-0 flex-1 space-y-4 overflow-y-auto px-1">
            {!hits.length && <p className="py-8 text-center text-sm text-muted-foreground">{t('맞는 도구가 없어요.')}</p>}
            {groups.map((g) => (
              <div key={g} className="space-y-1.5">
                <div className="text-xs font-medium text-muted-foreground">{t(g)}</div>
                {hits.filter((o) => (o.category || OTHER) === g).map((o) => (
                  <Button key={o.id} variant="ghost" onClick={() => pick(o)}
                    className={cn('h-auto w-full justify-start rounded-lg border px-3 py-2.5 text-left whitespace-normal', o.id === value && 'border-primary bg-accent')}>
                    <span className="grid min-w-0 flex-1 gap-0.5">
                      <span className="flex items-center gap-1.5 text-sm font-medium">
                        {o.display_name}
                        {o.needs_approval && <Badge variant="secondary" className="bg-warning/12 font-normal text-warning">{t('승인 필요')}</Badge>}
                      </span>
                      {o.description && <span className="line-clamp-2 text-xs font-normal text-muted-foreground">{o.description}</span>}
                    </span>
                  </Button>
                ))}
              </div>
            ))}
          </div>
        </DialogContent>
      </Dialog>
    </>
  )
}
