// 여러 화면이 함께 쓰는 조회
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import { api } from './client'
import { config } from '@/config'
import { errorMessage } from '@/lib/utils'

export const useMe = () => useQuery({ queryKey: ['me'], queryFn: api.me, staleTime: Infinity, retry: false })
export const useCatalog = () => useQuery({ queryKey: ['catalog'], queryFn: api.catalog, staleTime: Infinity })
export const usePendingApprovals = () =>
  useQuery({ queryKey: ['approvals', 'to_decide', 'pending'], queryFn: () => api.approvals.list('to_decide', 'pending') })

// 에이전트와 새 대화를 열고 그 대화로 간다
export function useStartChat() {
  const navigate = useNavigate()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (agentId: number) => api.chat.create({ agent_id: agentId }),
    onSuccess: (s) => {
      qc.invalidateQueries({ queryKey: ['chat-sessions'] })
      navigate(`/chat/${s.id}`)
    },
    onError: (e) => toast.error(errorMessage(e)),
  })
}

const liveFeatures = new Set(['agents', 'agents.edit', 'agents.publish', 'agents.share', 'agents.run', 'new', 'chat', 'chat.send', 'approvals',
  'workflows', 'workflows.edit', 'workflows.publish', 'workflows.run', 'new.workflow', 'new.text', 'new.template'])

// 화면 권한: can('chat.send') 처럼 묻는다. 기능은 그 화면(chat)도 켜져 있어야 쓸 수 있다.
// 불러오기 전엔 ready=false (메뉴·버튼을 그리기 전에 기다린다)
export function useCan() {
  const { data } = useQuery({ queryKey: ['page-permissions'], queryFn: api.permissions, staleTime: 60_000,
    enabled: config.useMock })
  if (!config.useMock) return { ready: true, can: (key: string) => liveFeatures.has(key) }
  return { ready: !!data, can: (key: string) => !!data?.[key] && !!data[key.split('.')[0]] }
}
