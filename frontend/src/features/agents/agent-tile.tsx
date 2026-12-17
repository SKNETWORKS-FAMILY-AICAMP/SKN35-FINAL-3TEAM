// 에이전트·도구 등의 색 타일과 배포 상태 표시 (피그마 시안의 둥근 색 아이콘 + 점 달린 상태 알약).
// 색은 tile 토큰을 고정 순서로 쓰고, 어떤 색이 될지는 id 로만 정한다 (이름·종류로 색을 정하지 않는다).
import type { LucideIcon } from 'lucide-react'
import { Bot } from 'lucide-react'
import type { ReactNode } from 'react'
import { useT } from '@/lib/i18n'
import { cn } from '@/lib/utils'

const TILES = ['bg-tile-violet', 'bg-tile-green', 'bg-tile-orange', 'bg-tile-pink', 'bg-tile-cyan', 'bg-tile-blue', 'bg-tile-yellow']

// 숫자 id 는 그대로, 글자 id 는 글자 코드 합으로 자리를 고른다
function tileColor(id: number | string) {
  const n = typeof id === 'number' ? id : [...id].reduce((sum, ch) => sum + ch.charCodeAt(0), 0)
  return TILES[Math.abs(n) % TILES.length]
}

export function Tile({ id, icon: Icon = Bot, size = 'md', className }: { id: number | string; icon?: LucideIcon; size?: 'sm' | 'md' | 'lg'; className?: string }) {
  return (
    <span aria-hidden className={cn('grid shrink-0 place-items-center text-white', tileColor(id),
      size === 'sm' && 'size-8 rounded-lg [&_svg]:size-4',
      size === 'md' && 'size-[42px] rounded-[10px] [&_svg]:size-5',
      size === 'lg' && 'size-12 rounded-xl [&_svg]:size-6', className)}>
      <Icon />
    </span>
  )
}

// 점 + 글자 알약 (배포됨 v3 · 초안 · 꺼짐 · 승인 등)
export function StatusPill({ tone, children, className }: { tone: 'success' | 'warning' | 'muted' | 'primary'; children: ReactNode; className?: string }) {
  return (
    <span className={cn('inline-flex h-6 shrink-0 items-center gap-1.5 rounded-full border bg-surface-2 px-2.5 text-xs font-medium whitespace-nowrap text-foreground', className)}>
      <i aria-hidden className={cn('size-1.5 rounded-full',
        tone === 'success' && 'bg-success', tone === 'warning' && 'bg-warning', tone === 'muted' && 'bg-muted-foreground', tone === 'primary' && 'bg-primary')} />
      {children}
    </span>
  )
}

export function VersionPill({ version, disabled }: { version: number | null; disabled?: boolean }) {
  const t = useT()
  if (disabled) return <StatusPill tone="muted">{t('꺼짐')}</StatusPill>
  return version ? <StatusPill tone="success">{t('저장됨 v{n}', { n: version })}</StatusPill> : <StatusPill tone="warning">{t('초안')}</StatusPill>
}

// 밑줄 탭 + 개수 (에이전트 목록 탭, 편집 화면 왼쪽 목록 탭 등)
export function CountTabs<K extends string>({ tabs, value, onChange, className }: {
  tabs: { key: K; label: string; count?: number }[]; value: K; onChange: (k: K) => void; className?: string
}) {
  return (
    <div role="tablist" className={cn('flex gap-6 border-b', className)}>
      {tabs.map((tab) => (
        <button key={tab.key} type="button" role="tab" aria-selected={tab.key === value} onClick={() => onChange(tab.key)}
          className={cn('-mb-px flex items-center gap-2 border-b-2 border-transparent pb-3 text-[15px] text-muted-foreground transition hover:text-foreground',
            tab.key === value && 'border-primary font-semibold text-foreground')}>
          {tab.label}
          {tab.count != null && (
            <span className={cn('grid h-5 min-w-5 place-items-center rounded-full border px-1.5 text-[11px] font-medium tabular-nums',
              tab.key === value ? 'border-transparent bg-accent text-accent-foreground' : 'bg-surface-2 text-muted-foreground')}>{tab.count}</span>
          )}
        </button>
      ))}
    </div>
  )
}
