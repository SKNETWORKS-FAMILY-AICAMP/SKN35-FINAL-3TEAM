// 여러 화면이 함께 쓰는 조회
import { useQuery } from '@tanstack/react-query'
import { api } from './client'
import { config } from '@/config'

export const useMe = () => useQuery({ queryKey: ['me'], queryFn: api.me, staleTime: Infinity, retry: false })
export const useCatalog = () => useQuery({ queryKey: ['catalog'], queryFn: api.catalog, staleTime: Infinity })
export const usePendingApprovals = () =>
  useQuery({ queryKey: ['approvals', 'to_decide', 'pending'], queryFn: () => api.approvals.list('to_decide', 'pending'),
    enabled: config.useMock })

const liveFeatures = new Set(['agents', 'agents.edit', 'agents.publish', 'agents.share', 'agents.run', 'new', 'chat', 'chat.send', 'approvals'])

// 화면 권한: can('chat.send') 처럼 묻는다. 기능은 그 화면(chat)도 켜져 있어야 쓸 수 있다.
// 불러오기 전엔 ready=false (메뉴·버튼을 그리기 전에 기다린다)
export function useCan() {
  const { data } = useQuery({ queryKey: ['page-permissions'], queryFn: api.permissions, staleTime: 60_000,
    enabled: config.useMock })
  if (!config.useMock) return { ready: true, can: (key: string) => liveFeatures.has(key) }
  return { ready: !!data, can: (key: string) => !!data?.[key] && !!data[key.split('.')[0]] }
}
