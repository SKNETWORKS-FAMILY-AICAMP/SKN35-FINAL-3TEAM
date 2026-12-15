// [hm] 추천 템플릿 카드 (피그마 U02 홈·U10 템플릿 공용)
import { LayoutTemplate } from 'lucide-react'
import { Link } from 'react-router'
import type { AgentTemplate } from '@/api/types'
import { cn } from '@/lib/utils'
import { specLine, startHref, tileOf } from './template'

export function TemplateCard({ t, canStart }: { t: AgentTemplate; canStart: boolean }) {
  const body = (
    <>
      <div className={cn('flex h-[104px] items-end p-4 text-white', tileOf(t.id))}>
        <LayoutTemplate className="size-6" aria-hidden />
      </div>
      <div className="grid gap-1.5 p-4">
        <strong className="flex items-center gap-2 text-[15px] font-bold">
          <span className="truncate">{t.name}</span>
          {!t.ready && <span className="shrink-0 rounded-full bg-surface-2 px-2 py-0.5 text-[11px] font-medium text-muted-foreground">준비 중</span>}
        </strong>
        <p className="line-clamp-2 min-h-[2lh] text-[13px] text-muted-foreground">{t.description || '설명 없음'}</p>
        <small className="text-xs text-strong">{specLine(t)}</small>
      </div>
    </>
  )
  const cls = 'grid overflow-hidden rounded-xl border bg-card text-left transition'
  return canStart && t.ready
    ? <Link to={startHref(t.id)} className={cn(cls, 'hover:-translate-y-px hover:shadow-md')}>{body}</Link>
    : <div className={cn(cls, 'opacity-80')}>{body}</div>
}
