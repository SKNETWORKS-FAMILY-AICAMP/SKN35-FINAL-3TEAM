// 지우기·발급처럼 되돌리기 어려운 동작 전에 묻는 창. 브라우저 기본 confirm() 대신 앱의 창 모양으로 묻는다
// (기본 창은 화면 디자인·영어 전환과 따로 놀고, 열려 있는 동안 페이지 전체가 멈춘다).
//
//   const [ask, askDialog] = useConfirm()
//   onClick={async () => { if (await ask({ title: t('지울까요?') })) remove.mutate() }}
//   … return 안 어딘가에 {askDialog}
import { useCallback, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { useT } from '@/lib/i18n'

export interface ConfirmAsk {
  title: string // 이미 번역한 글
  description?: string
  action?: string // 확인 단추 글 (기본: 삭제)
  destructive?: boolean // 기본 true (빨간 단추)
}

export function useConfirm() {
  const t = useT()
  const [asking, setAsking] = useState<ConfirmAsk | null>(null)
  const answer = useRef<((ok: boolean) => void) | null>(null)
  const ask = useCallback((next: ConfirmAsk) => new Promise<boolean>((resolve) => {
    answer.current?.(false) // 앞서 연 창이 있으면 취소로 닫는다
    answer.current = resolve
    setAsking(next)
  }), [])
  const close = (ok: boolean) => {
    answer.current?.(ok)
    answer.current = null
    setAsking(null)
  }
  const dialog = (
    <Dialog open={!!asking} onOpenChange={(open) => { if (!open) close(false) }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{asking?.title}</DialogTitle>
          {asking?.description && <DialogDescription>{asking.description}</DialogDescription>}
        </DialogHeader>
        <DialogFooter>
          <Button variant="outline" onClick={() => close(false)}>{t('취소')}</Button>
          <Button variant={asking?.destructive === false ? 'default' : 'destructive'} onClick={() => close(true)}>
            {asking?.action ?? t('삭제')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
  return [ask, dialog] as const
}
