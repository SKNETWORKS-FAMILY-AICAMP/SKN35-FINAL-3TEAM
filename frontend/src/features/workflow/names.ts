// 워크플로 화면들이 같이 쓰는 이름표: 노드에 적힌 id(에이전트·사람·도구·하위 워크플로)를 화면에 보일 이름으로 바꾼다.
import { useQuery } from '@tanstack/react-query'
import { api } from '@/api/client'
import { useCatalog } from '@/api/hooks'
import { workflowApi } from '@/api/workflows'
import type { FlowNode } from './nodes'

export function useWorkflowNames() {
  const agents = useQuery({ queryKey: ['agents', 'usable'], queryFn: () => api.agents.usable() })
  const users = useQuery({ queryKey: ['users', ''], queryFn: () => api.users('') }).data ?? []
  const workflows = useQuery({ queryKey: ['workflows'], queryFn: workflowApi.list })
  const catalog = useCatalog()
  const captionOf = (n: FlowNode): string | undefined => {
    switch (n.type) {
      case 'agent': case 'loop': return agents.data?.find((a) => a.id === n.data.agent_id)?.name
      case 'approval': return users.find((u) => u.id === n.data.approver_user_id)?.name
      case 'tool': return catalog.data?.tools.find((o) => o.id === n.data.tool_id)?.display_name
      case 'subworkflow': return workflows.data?.find((w) => w.id === n.data.workflow_id)?.name
      case 'notify': return n.data.to_user_ids.map((id) => users.find((u) => u.id === id)?.name ?? id).join(', ') || undefined
    }
  }
  // 아직 못 불러온 목록은 undefined 로 둔다 ('없는 에이전트'라고 잘못 알리지 않게)
  return { agents: agents.data, users, workflows: workflows.data, tools: catalog.data?.tools, captionOf }
}
