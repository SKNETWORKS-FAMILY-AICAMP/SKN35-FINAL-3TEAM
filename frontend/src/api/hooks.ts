// 여러 화면이 함께 쓰는 조회·훅
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import { api } from './client'
import type * as T from './types'
import { errorMessage } from '@/lib/utils'

// since(밀리초)부터 흐른 초. 1초마다 갱신한다
export function useElapsed(since: number) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [])
  return Math.max(0, Math.floor((now - since) / 1000))
}

export const useMe = () => useQuery({ queryKey: ['me'], queryFn: api.me, staleTime: Infinity, retry: false })
export const useCatalog = () => useQuery({ queryKey: ['catalog'], queryFn: api.catalog, staleTime: Infinity })
export const usePendingApprovals = () =>
  useQuery({ queryKey: ['approvals', 'to_decide', 'pending'], queryFn: () => api.approvals.list('to_decide', 'pending') })
// 내가 결정할 에이전트·워크플로 공유 요청 수 (부서 공유 → 그 부서장, 전사 공유 → 관리자). 메뉴 숫자로 알린다
export const useSharesToDecide = (enabled = true) =>
  useQuery({ queryKey: ['share-requests', 'pending'], queryFn: () => api.admin.shareRequests('pending'), enabled, refetchInterval: 30000,
    select: (rows) => rows.filter((r) => r.can_decide).length })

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

// 관리자 콘솔 화면을 열 수 있는지: 관리자는 모두, 다른 사람은 보기 권한을 받은 대시보드·정책 규칙·감사 로그만 (서버 require_admin)
const CONSOLE_VIEWS = ['dashboard', 'policy', 'audit'] as const
export type ConsoleView = (typeof CONSOLE_VIEWS)[number]
export const canOpenConsole = (me: T.Me | undefined, view?: ConsoleView) => {
  const granted = (v: ConsoleView) => ['read', 'write'].includes(me?.screen_permissions?.[v] ?? '')
  return !!me && (me.is_admin || !!view && granted(view))
}

// 화면 권한: can('workflows') 는 보기, can('workflows.run') 처럼 점이 붙으면 쓰기(write)가 필요하다.
// 화면 키는 서버의 역할별 화면 권한(/auth/me 의 screen_permissions)과 맞춘다. 정해지지 않은 화면은 막지 않는다.
// 불러오기 전엔 ready=false (메뉴·버튼을 그리기 전에 기다린다)
const SCREEN_OF: Record<string, T.Screen> = { new: 'agents', 'new.text': 'agents', 'new.template': 'agents', 'new.workflow': 'workflows', 'agents.run': 'chat', 'chat.send': 'chat' }
export function useCan() {
  const { data } = useMe()
  const can = (key: string) => {
    const screen = SCREEN_OF[key] ?? (key.split('.')[0] as T.Screen)
    const level = data?.screen_permissions?.[screen]
    const writes = key.includes('.') || key === 'new'
    return level !== 'none' && !(writes && level === 'read')
  }
  return { ready: !!data, can }
}
