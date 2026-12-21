// 추천 템플릿 카드 (피그마 U02 홈·U10 템플릿 공용). 위에 템플릿 구성으로 만든 그림(TemplateArt), 아래에 이름·설명·구성 한 줄
import { Play } from 'lucide-react'
import { Link } from 'react-router'
import { useCatalog } from '@/api/hooks'
import type { AgentTemplate } from '@/api/types'
import { useT } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { specLine, startHref } from './template'
import { TemplateArt } from './template-art'

// onPreview 를 주면 카드 아래에 '미리 써 보기' 단추를 단다 (템플릿 화면). 준비 중인 템플릿은 서버가 409 를 주므로 단추를 끈다.
export function TemplateCard({ t: template, canStart, onPreview }: { t: AgentTemplate; canStart: boolean; onPreview?: (t: AgentTemplate) => void }) {
  const t = useT()
  const catalog = useCatalog()
  const body = (
    <>
      <TemplateArt template={template} catalog={catalog.data} />
      <div className="grid gap-3 p-4">
        <div className="flex items-center gap-3">
          <strong className="flex min-w-0 items-center gap-2 text-[15px] font-bold">
            <span className="truncate">{template.name}</span>
            {!template.ready && <span className="shrink-0 rounded-full bg-surface-2 px-2 py-0.5 text-[11px] font-medium text-muted-foreground">{t('준비 중')}</span>}
          </strong>
        </div>
        <p className="line-clamp-2 min-h-[2lh] text-[13px] text-muted-foreground">{template.description || t('설명 없음')}</p>
        <small className="border-t pt-3 text-xs text-strong">{specLine(template, t)}</small>
      </div>
    </>
  )
  const cls = 'grid overflow-hidden rounded-xl border bg-card text-left transition hover:border-input'
  const card = canStart && template.ready
    ? <Link to={startHref(template.id)} className={cn(cls, 'hover:-translate-y-px hover:shadow-md')}>{body}</Link>
    : <div className={cn(cls, 'opacity-80')}>{body}</div>
  if (!onPreview) return card
  return (
    <div className="grid content-start gap-2">
      {card}
      <button type="button" disabled={!template.ready} onClick={() => onPreview(template)}
        className="inline-flex h-8 items-center justify-center gap-1.5 rounded-lg border bg-card text-[13px] text-strong hover:bg-surface-2 hover:text-foreground disabled:pointer-events-none disabled:opacity-50">
        <Play className="size-3.5" aria-hidden /> {t('미리 써 보기')}
      </button>
    </div>
  )
}
