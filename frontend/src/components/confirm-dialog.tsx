// 지우기·발급처럼 되돌리기 어려운 동작 전에 묻는 창. 브라우저 기본 confirm() 대신 앱의 창 모양으로 묻는다
// (기본 창은 화면 디자인·영어 전환과 따로 놀고, 열려 있는 동안 페이지 전체가 멈춘다).
//
//   const [ask, askDialog] = useConfirm()
//   onClick={async () => { if (await ask({ title: t('지울까요?') })) remove.mutate() }}
//   … return 안 어딘가에 {askDialog}
import { useCallback, useEffect, useRef, useState } from 'react'
import { useBlocker } from 'react-router'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { useT } from '@/lib/i18n'

export interface ConfirmAsk {
  title: string // 이미 번역한 글
  description?: string
  action?: string // 확인 단추 글 (기본: 삭제)
  destructive?: boolean // 기본 true (빨간 단추)
}

function ConfirmDialog({ asking, onClose }: { asking: ConfirmAsk | null; onClose: (ok: boolean) => void }) {
  const t = useT()
  return (
    <Dialog open={!!asking} onOpenChange={(open) => { if (!open) onClose(false) }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{asking?.title}</DialogTitle>
          {asking?.description && <DialogDescription>{asking.description}</DialogDescription>}
        </DialogHeader>
        <DialogFooter>
          <Button variant="outline" onClick={() => onClose(false)}>{t('취소')}</Button>
          <Button variant={asking?.destructive === false ? 'default' : 'destructive'} onClick={() => onClose(true)}>
            {asking?.action ?? t('삭제')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function useConfirm() {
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
  return [ask, <ConfirmDialog key="confirm" asking={asking} onClose={close} />] as const
}

/** 저장 안 한 변경(dirty)이 있을 때 다른 화면으로 가면 묻는다. 새로 고침·창 닫기는 브라우저가 묻는다. 돌려준 창은 return 안 어딘가에 둔다.
 *  주소를 바꿔 끼우는 이동(replace: 지운 뒤 목록으로)은 돌아올 화면이 없으므로 묻지 않는다. */
export function useLeaveGuard(dirty: boolean) {
  const t = useT()
  const blocker = useBlocker(({ currentLocation, nextLocation, historyAction }) =>
    dirty && historyAction !== 'REPLACE' && currentLocation.pathname !== nextLocation.pathname)
  useEffect(() => {
    if (!dirty) return
    const warn = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])
  const asking = blocker.state === 'blocked'
    ? { title: t('저장 안 한 변경이 있어요. 이 화면을 떠날까요?'), description: t('떠나면 고친 내용이 사라져요.'), action: t('저장하지 않고 떠나기') } : null
  return <ConfirmDialog asking={asking} onClose={(leave) => (leave ? blocker.proceed?.() : blocker.reset?.())} />
}
