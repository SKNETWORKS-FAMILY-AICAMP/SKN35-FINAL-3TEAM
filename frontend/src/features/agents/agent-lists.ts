// 에이전트 목록 데이터: 범위별 묶음(GET /api/agents) 한 번으로 받는다.
// 목록 화면과 편집 화면 왼쪽 목록이 같이 쓴다. 모양을 하나(AgentItem)로 맞춘다.
import { useQuery } from '@tanstack/react-query'
import { api } from '@/api/client'
import type { AgentScope } from '@/api/types'

export type AgentView = AgentScope
export type AgentItem = { id: number; name: string; description: string | null; scope: AgentScope; owner: string; version: number | null; updated_at: string; disabled: boolean }

export const AGENT_TABS: { key: AgentView; label: string }[] =
  [{ key: 'personal', label: '내 에이전트' }, { key: 'dept', label: '부서 공유' }, { key: 'company', label: '전사 공유' }]

export function useAgentLists() {
  const home = useQuery({ queryKey: ['agents', 'home'], queryFn: api.agents.home })
  const lists: Partial<Record<AgentView, AgentItem[]>> = {}
  for (const scope of ['personal', 'dept', 'company'] as const) {
    lists[scope] = (home.data?.[scope] ?? []).map((a) => ({
      id: a.id, name: a.name, description: a.description, scope: a.scope, owner: a.creator_name, version: a.latest_version_no, updated_at: a.updated_at, disabled: false,
    }))
  }
  return { query: home, lists }
}
