// [hm] 템플릿 (피그마 U10): 관리자가 켠 추천 템플릿(GET /api/templates)을 카드로 보여 주고, 고르면 새 에이전트 화면에서 그 템플릿으로 시작한다.
// '미리 써 보기'(POST /api/templates/:id/preview)는 카드 아래 단추로 연다. '내 에이전트를 템플릿으로'는 에이전트 빌더에 있다.
// 시안에 있는 분류 칩·사용 횟수는 서버에 해당 값이 없어 넣지 않았다.
import { useQuery } from '@tanstack/react-query'
import { ArrowRight, LayoutTemplate, Play } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import { api } from '@/api/client'
import type { AgentTemplate } from '@/api/types'
import { useCan } from '@/api/hooks'
import { PageHeader, QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { specLine, startHref } from '@/features/templates/template'
import { TemplateCard } from '@/features/templates/template-card'
import { TemplatePreviewDialog } from '@/features/templates/template-preview'
import { useT } from '@/lib/i18n'

export default function TemplatesPage() {
  const t = useT()
  const query = useQuery({ queryKey: ['templates'], queryFn: api.templates.list })
  const { can } = useCan()
  const canStart = can('new')
  const list = [...(query.data ?? [])].sort((a, b) => b.updated_at.localeCompare(a.updated_at))
  const top = list.find((x) => x.ready)
  const [previewing, setPreviewing] = useState<AgentTemplate | null>(null)

  return (
    <div className="pb-14">
      <PageHeader title={t('템플릿')} description={t('관리자가 추천한 템플릿에서 바로 시작하세요. 시작하면 내 초안으로 복사되고, 얼마든지 고칠 수 있어요.')} />
      <div className="grid gap-6 px-8">
        <QueryStatus query={query} kind="cards" />

        {top && (
          <section className="relative flex items-center gap-6 overflow-hidden rounded-2xl bg-gradient-to-r from-primary to-tile-violet p-7 text-white">
            <div className="grid min-w-0 flex-1 gap-2">
              <small className="text-xs text-white/80">{t('최근 추천')}</small>
              <h2 className="truncate text-xl font-bold">{top.name}</h2>
              {top.description && <p className="line-clamp-2 text-sm text-white/90">{top.description}</p>}
              <p className="text-xs text-white/80">{specLine(top, t)}</p>
              <div className="flex flex-wrap gap-2 pt-2">
                {canStart && (
                  <Button asChild variant="secondary" className="bg-white text-neutral-900 hover:bg-white/90">
                    <Link to={startHref(top.id)}>{t('이 템플릿으로 시작')} <ArrowRight /></Link>
                  </Button>
                )}
                <Button variant="outline" className="border-white/40 bg-transparent text-white hover:bg-white/15 hover:text-white" onClick={() => setPreviewing(top)}>
                  <Play /> {t('미리 써 보기')}
                </Button>
              </div>
            </div>
            <span aria-hidden className="hidden size-28 shrink-0 place-items-center rounded-3xl bg-white/15 md:grid">
              <LayoutTemplate className="size-12" />
            </span>
          </section>
        )}

        {query.isSuccess && !list.length && (
          <p className="rounded-xl border border-dashed bg-card px-5 py-10 text-center text-sm text-muted-foreground">
            {t('아직 관리자가 켠 추천 템플릿이 없어요.')}
          </p>
        )}

        {!!list.length && (
          <section className="grid gap-3">
            <h2 className="text-sm font-semibold text-strong">{t('전체')} <span className="text-muted-foreground">{list.length}</span></h2>
            <div className="grid grid-cols-[repeat(auto-fill,minmax(240px,1fr))] gap-4">
              {list.map((x) => <TemplateCard key={x.id} t={x} canStart={canStart} onPreview={setPreviewing} />)}
            </div>
          </section>
        )}
      </div>
      <TemplatePreviewDialog template={previewing} canStart={canStart} onClose={() => setPreviewing(null)} />
    </div>
  )
}
