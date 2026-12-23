// 사내 메일·드라이브 계정 연결 상태 (GET /api/connections) 를 화면 말로 바꾼다.
import { useMutation, useQuery } from '@tanstack/react-query'
import { toast } from 'sonner'
import { meApi, type Connection, type ConnectionProvider, type ConnectionStatus } from '@/api/me'
import { errorMessage } from '@/lib/utils'

export const PROVIDER_NAME: Record<ConnectionProvider, string> = { gmail: '사내 메일', drive: '사내 드라이브' }

// connected 는 쓸 수 있음, disconnected 만 사용자가 연결할 수 있다.
// unconfigured 는 서버에 연결 설정이 없고, unknown·unreachable 은 상태를 묻지 못했다.
export const STATUS_TEXT: Record<ConnectionStatus, string> = {
  connected: '연결됨', disconnected: '연결 안 됨',
  unconfigured: '서버에 연결 설정이 없어요', unknown: '상태를 확인하지 못했어요', unreachable: '연결 서버에 닿지 않아요',
}

export const isUsable = (c: Connection) => c.status === 'connected'

export function useConnections(enabled = true) {
  return useQuery({ queryKey: ['connections'], queryFn: meApi.connections.list, staleTime: 60_000, enabled })
}

// 연결 포털 주소를 받아 그리로 이동한다 (포털이 설정되지 않았으면 서버가 503 과 이유를 준다)
export function useConnect() {
  return useMutation({
    mutationFn: meApi.connections.connect,
    onSuccess: ({ url }) => window.location.assign(url),
    onError: (e) => toast.error(errorMessage(e)),
  })
}
