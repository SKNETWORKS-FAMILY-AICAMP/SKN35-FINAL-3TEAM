// 에이전트 목록 데이터: 목업은 view 마다 따로(GET /api/agents?view=), 실서버는 범위별 묶음(GET /api/agents) 한 번.
// 목록 화면과 편집 화면 왼쪽 목록이 같이 쓴다. 모양을 하나(AgentItem)로 맞춘다.
import { useQuery } from '@tanstack/react-query'
import { api } from '@/api/client'
import type { AgentScope } from '@/api/types'
import { config } from '@/config'

export type AgentView = 'mine' | 'usable' | AgentScope
export type AgentItem = { id: number; name: string; description: string | null; scope: AgentScope; owner: string; version: number | null; updated_at: string; disabled: boolean }

export const AGENT_TABS: { key: AgentView; label: string }[] = config.useMock
  ? [{ key: 'mine', label: '내가 만든' }, { key: 'usable', label: '쓸 수 있는' }]
  : [{ key: 'personal', label: '내 에이전트' }, { key: 'dept', label: '부서 공유' }, { key: 'company', label: '전사 공유' }]

// 목업은 view 마다 따로, 실서버는 한 번에 범위별 묶음으로 받는다
export function useAgentLists() {
  const mine = useQuery({ queryKey: ['agents', 'mine'], queryFn: () => api.agents.list('mine'), enabled: config.useMock })
  const usable = useQuery({ queryKey: ['agents', 'usable'], queryFn: () => api.agents.list('usable'), enabled: config.useMock })
  const home = useQuery({ queryKey: ['agents', 'home'], queryFn: api.agents.home, enabled: !config.useMock })
  if (config.useMock) {
    const pick = (q: typeof mine): AgentItem[] => (q.data ?? []).map((a) => ({
      id: a.id, name: a.name, description: a.description, scope: a.scope, owner: a.owner.name, version: a.latest_version_no, updated_at: a.updated_at, disabled: a.status === 'disabled',
    }))
    return { query: mine.isPending || mine.isError ? mine : usable, lists: { mine: pick(mine), usable: pick(usable) } as Partial<Record<AgentView, AgentItem[]>> }
  }
  const lists: Partial<Record<AgentView, AgentItem[]>> = {}
  for (const scope of ['personal', 'dept', 'company'] as const) {
    lists[scope] = (home.data?.[scope] ?? []).map((a) => ({
      id: a.id, name: a.name, description: a.description, scope: a.scope, owner: a.creator_name, version: a.latest_version_no, updated_at: a.updated_at, disabled: false,
    }))
  }
  return { query: home, lists }
}
