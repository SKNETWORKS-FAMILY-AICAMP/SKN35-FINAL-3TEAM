// 추천 템플릿 카드가 쓰는 값 (홈·템플릿 화면 공용)
import type { AgentTemplate } from '@/api/types'
import type { T } from '@/lib/i18n'

// 카드 그림 바탕색: 템플릿 id 로 고정 순서에서 고른다 (목록이 바뀌어도 같은 템플릿은 같은 색). 옅은 바탕 + 같은 색 선
const TINT = ['bg-tile-violet/10 text-tile-violet', 'bg-tile-green/10 text-tile-green', 'bg-tile-orange/10 text-tile-orange',
  'bg-tile-blue/10 text-tile-blue', 'bg-tile-pink/10 text-tile-pink', 'bg-tile-cyan/10 text-tile-cyan', 'bg-tile-yellow/15 text-tile-yellow']
export const tintOf = (id: number) => TINT[Math.abs(id) % TINT.length]

export const startHref = (id: number) => `/new?pick=template&template=${id}`

export function specLine(template: AgentTemplate, t: T) {
  return [
    t('도구 {n}', { n: template.spec.tools.length }),
    template.spec.subagents.length ? t('서브 {n}', { n: template.spec.subagents.length }) : null,
    template.spec.knowledge?.length ? t('문서 {n}', { n: template.spec.knowledge.length }) : null,
  ].filter(Boolean).join(' · ')
}
