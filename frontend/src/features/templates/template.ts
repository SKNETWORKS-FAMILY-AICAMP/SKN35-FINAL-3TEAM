// [hm] 추천 템플릿 카드가 쓰는 값 (홈·템플릿 화면 공용)
import type { AgentTemplate } from '@/api/types'

// 카드 머리 색: 템플릿 id 로 고정 순서에서 고른다 (목록이 바뀌어도 같은 템플릿은 같은 색)
const TILE = ['bg-tile-violet', 'bg-tile-green', 'bg-tile-orange', 'bg-tile-blue', 'bg-tile-pink', 'bg-tile-cyan', 'bg-tile-yellow']
export const tileOf = (id: number) => TILE[Math.abs(id) % TILE.length]

export const startHref = (id: number) => `/new?pick=template&template=${id}`

export function specLine(t: AgentTemplate) {
  return [
    `도구 ${t.spec.tools.length}`,
    t.spec.subagents.length ? `서브 ${t.spec.subagents.length}` : null,
    t.spec.knowledge?.length ? `문서 ${t.spec.knowledge.length}` : null,
  ].filter(Boolean).join(' · ')
}
