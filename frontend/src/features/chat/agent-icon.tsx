// 에이전트 아이콘 칸 (피그마 시안의 색 타일). 색은 에이전트 id 로, 그림은 이름과 설명으로 고른다 (agent-glyph.ts).
import { createElement } from 'react'
import { useAgentGlyph } from '@/features/agents/agent-glyph'
import { cn } from '@/lib/utils'

const TILES = ['bg-tile-violet', 'bg-tile-green', 'bg-tile-orange', 'bg-tile-pink', 'bg-tile-blue', 'bg-tile-cyan', 'bg-tile-yellow']

export function AgentIcon({ agentId, name, size = 'md' }: { agentId: number | null | undefined; name: string | null | undefined; size?: 'sm' | 'md' | 'lg' }) {
  const glyph = useAgentGlyph()
  const tone = agentId == null ? 'bg-surface-3 text-strong' : `${TILES[Math.abs(agentId) % TILES.length]} text-white`
  return (
    <span aria-hidden className={cn('grid shrink-0 place-items-center', tone,
      size === 'sm' ? 'size-7 rounded-lg' : size === 'lg' ? 'size-10 rounded-[10px]' : 'size-8 rounded-lg')}>
      {createElement(glyph(agentId, name), { className: size === 'sm' ? 'size-3.5' : size === 'lg' ? 'size-5' : 'size-4' })}
    </span>
  )
}
