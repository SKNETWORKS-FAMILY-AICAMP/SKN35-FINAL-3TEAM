// 캔버스 왼쪽 목록: 에이전트와 칸을 찾아 누르면 고른 칸 뒤에 들어가고, 끌어다 놓으면 그 자리에 들어간다.
import { Plus, Search, SplitSquareHorizontal } from 'lucide-react'
import { DropdownMenu } from 'radix-ui'
import { createElement, useState, type ReactNode } from 'react'
import { useMe } from '@/api/hooks'
import type { AgentSummary, WorkflowNodeType } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useAgentGlyph } from '@/features/agents/agent-glyph'
import { useT, type T } from '@/lib/i18n'
import { cn, SCOPE } from '@/lib/utils'
import type { AgentRef } from './new-agent-dialog'
import { KINDS, kindOf, TILE } from './nodes'

export const DND_TYPE = 'application/x-workflow-node'
export type PaletteItem = { type: WorkflowNodeType; agent?: AgentRef } // 에이전트는 고른 에이전트로 만든다

const GROUPS = ['에이전트', '흐름 제어', '도구·데이터', '시작·끝', '메모'] as const
// 팔레트·단계 추가에 보일 종류. 시작은 하나뿐, 에이전트는 에이전트마다 따로 보인다.
// 반복은 에이전트 단계의 스위치, 조건 분기는 '분기' 하나로 합쳤고, 병렬·합치기는 선만 이으면 돼서 빼 둔다 (예전 그래프의 칸은 그대로 열린다)
const HIDDEN: WorkflowNodeType[] = ['start', 'agent', 'loop', 'condition', 'parallel', 'merge']
export const ADDABLE = (Object.keys(KINDS) as WorkflowNodeType[]).filter((t) => !HIDDEN.includes(t))

export const agentItem = (a: AgentSummary): PaletteItem => ({ type: 'agent', agent: { agent_id: a.id, version_no: a.latest_version_no!, label: a.name } })

// 이름이 같은 에이전트를 가릴 수 있게: 내 것 · v4 / 여신관리부 · v2 / 전사 · v7
export function useAgentOrigin() {
  const t = useT()
  const me = useMe().data
  return (a: AgentSummary) => {
    const from = a.owner.id === me?.id ? t('내 것') : a.scope === 'dept' ? me?.dept_name ?? t(SCOPE.dept) : t(SCOPE[a.scope])
    return `${from} · v${a.latest_version_no}`
  }
}

function Item({ item, sub, disabled, onAdd, children }: { item: PaletteItem; sub?: string; disabled: boolean; onAdd: (item: PaletteItem) => void; children: ReactNode }) {
  const t = useT()
  const k = kindOf(item.type)
  const glyph = useAgentGlyph()
  return (
    <button type="button" draggable={!disabled} disabled={disabled} title={t(k.hint)} onClick={() => onAdd(item)}
      onDragStart={(e) => { e.dataTransfer.setData(DND_TYPE, JSON.stringify(item)); e.dataTransfer.effectAllowed = 'move' }}
      className="flex min-h-9 w-full cursor-pointer items-center gap-2.5 rounded-lg border bg-card px-2.5 py-1 text-left text-[13px] hover:border-input hover:bg-surface-2 disabled:cursor-default disabled:opacity-60">
      <span className={cn('grid size-6 shrink-0 place-items-center rounded-md text-white [&_svg]:size-3.5', TILE[item.type])}>{createElement(item.agent ? glyph(item.agent.agent_id, item.agent.label) : k.icon)}</span>
      <span className="grid min-w-0 leading-tight">
        <span className="truncate">{children}</span>
        {sub && <span className="truncate text-[11px] text-muted-foreground">{sub}</span>}
      </span>
    </button>
  )
}

const typeName = (type: WorkflowNodeType, t: T) => t(kindOf(type).label, undefined, '노드')

const MENU_ITEM = 'flex cursor-pointer items-center gap-2.5 rounded-lg px-2 py-1.5 text-[13px] outline-none data-highlighted:bg-muted'

// 고른 단계와 동시에 할 단계를 골라 넣는 단추. 앞뒤 선까지 이어진 채로 옆에 생긴다
export function AddBeside({ agents, className, onAdd }: { agents: AgentSummary[]; className?: string; onAdd: (item: PaletteItem) => void }) {
  const t = useT()
  const origin = useAgentOrigin()
  const glyph = useAgentGlyph()
  const row = (item: PaletteItem, name: string, sub?: string) => (
    <DropdownMenu.Item key={item.agent?.agent_id ?? item.type} className={MENU_ITEM} onSelect={() => onAdd(item)}>
      <span className={cn('grid size-6 shrink-0 place-items-center rounded-md text-white [&_svg]:size-3.5', TILE[item.type])}>{createElement(item.agent ? glyph(item.agent.agent_id, item.agent.label) : kindOf(item.type).icon)}</span>
      <span className="truncate">{name}</span>{sub && <span className="ml-auto pl-3 text-[11px] whitespace-nowrap text-muted-foreground">{sub}</span>}
    </DropdownMenu.Item>
  )
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <Button size="sm" variant="outline" className={className}><SplitSquareHorizontal /> {t('동시에 할 단계 추가')}</Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content align="start" sideOffset={6} className="z-50 max-h-80 w-72 overflow-auto rounded-xl border bg-card p-1 text-foreground shadow-lg">
          {agents.map((a) => row(agentItem(a), a.name, origin(a)))}
          {agents.length > 0 && <DropdownMenu.Separator className="my-1 h-px bg-border" />}
          {ADDABLE.filter((ty) => ty !== 'note' && ty !== 'end').map((ty) => row({ type: ty }, typeName(ty, t)))}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  )
}

export function PaletteList({ agents, editable, where, onAdd, onNewAgent, children }: {
  agents: AgentSummary[]; editable: boolean
  where: string // 누르면 어디에 들어가는지
  onAdd: (item: PaletteItem) => void
  onNewAgent?: () => void
  children?: ReactNode
}) {
  const t = useT()
  const origin = useAgentOrigin()
  const [text, setText] = useState('')
  const word = text.trim().toLowerCase()
  const hit = (...names: (string | null | undefined)[]) => !word || names.some((n) => n?.toLowerCase().includes(word))
  const groups = GROUPS.map((g) => ({
    name: g,
    agents: g === '에이전트' ? agents.filter((a) => hit(a.name, a.description, origin(a))) : [],
    types: ADDABLE.filter((ty) => kindOf(ty).group === g && hit(typeName(ty, t), t(kindOf(ty).hint))),
  }))
  const none = groups.every((g) => !g.agents.length && !g.types.length)
  return (
    <div className="flex min-h-0 flex-col border-r bg-sidebar">
      <div className="space-y-2 border-b p-3">
        <div className="relative">
          <Search aria-hidden className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input className="h-8 bg-card pl-8 text-[13px]" value={text} onChange={(e) => setText(e.target.value)} placeholder={t('칸·에이전트 찾기')} aria-label={t('칸·에이전트 찾기')} />
        </div>
        {editable && <p className="text-xs text-muted-foreground">{where} {t('끌어다 놓아도 돼요.')}</p>}
      </div>
      <div className="min-h-0 flex-1 space-y-4 overflow-auto p-3">
        {none && <p className="py-4 text-center text-xs text-muted-foreground">{t('맞는 것이 없어요.')}</p>}
        {groups.filter((g) => g.agents.length || g.types.length || (g.name === '에이전트' && !word && onNewAgent)).map((g) => (
          <div key={g.name} className="space-y-1.5">
            <div className="px-0.5 text-xs text-muted-foreground">{t(g.name)}</div>
            {g.agents.map((a) => <Item key={a.id} item={agentItem(a)} sub={origin(a)} disabled={!editable} onAdd={onAdd}>{a.name}</Item>)}
            {g.name === '에이전트' && !word && onNewAgent && (
              <button type="button" onClick={onNewAgent}
                className="flex h-9 w-full items-center gap-2.5 rounded-lg border border-dashed px-2.5 text-[13px] text-muted-foreground hover:border-primary hover:text-primary">
                <span className="grid size-6 place-items-center rounded-md bg-muted [&_svg]:size-3.5"><Plus /></span>{t('새 에이전트 만들기')}
              </button>
            )}
            {g.types.map((ty) => <Item key={ty} item={{ type: ty }} disabled={!editable} onAdd={onAdd}>{typeName(ty, t)}</Item>)}
          </div>
        ))}
        {children}
      </div>
    </div>
  )
}
