// 에이전트 아이콘 칸 (피그마 시안의 색 타일). 에이전트마다 늘 같은 색이 되게 에이전트 id 로 고른다.
import { Bot } from 'lucide-react'
import { cn } from '@/lib/utils'

const TILES = ['bg-tile-violet', 'bg-tile-green', 'bg-tile-orange', 'bg-tile-pink', 'bg-tile-blue', 'bg-tile-cyan', 'bg-tile-yellow']

export function AgentIcon({ agentId, size = 'md' }: { agentId: number | null | undefined; size?: 'sm' | 'md' | 'lg' }) {
  const tone = agentId == null ? 'bg-surface-3 text-strong' : `${TILES[Math.abs(agentId) % TILES.length]} text-white`
  return (
    <span aria-hidden className={cn('grid shrink-0 place-items-center', tone,
      size === 'sm' ? 'size-7 rounded-lg' : size === 'lg' ? 'size-10 rounded-[10px]' : 'size-8 rounded-lg')}>
      <Bot className={size === 'sm' ? 'size-3.5' : size === 'lg' ? 'size-5' : 'size-4'} />
    </span>
  )
}
