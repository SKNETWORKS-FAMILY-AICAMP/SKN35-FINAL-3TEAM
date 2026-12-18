// 새 워크플로를 기본 이름으로 바로 만들고 캔버스 편집기로 연다. 이름은 편집기 머리줄에서 바꾼다.
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { errorMessage } from '@/lib/utils'

const DEFAULT_NAME = '새 워크플로'

export function useNewWorkflow() {
  const navigate = useNavigate()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => api.workflows.create(DEFAULT_NAME),
    onSuccess: (w) => {
      qc.invalidateQueries({ queryKey: ['workflows'] })
      navigate(`/workflows/${w.id}`, { state: { fresh: true } }) // 편집기가 이름 칸을 골라 둔다
    },
    onError: (e) => toast.error(errorMessage(e)),
  })
}
