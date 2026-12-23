// 왼쪽 아래 내 이름을 누르면 나오는 메뉴: 내 기억 · 연결된 계정 · 비밀번호 변경
import { useMutation } from '@tanstack/react-query'
import { Brain, KeyRound, Link2 } from 'lucide-react'
import { DropdownMenu } from 'radix-ui'
import { useState, type ReactNode } from 'react'
import { Link } from 'react-router'
import { toast } from 'sonner'
import { authApi, MIN_PASSWORD } from '@/api/admin'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useT } from '@/lib/i18n'
import { errorMessage } from '@/lib/utils'

const item = 'flex h-9 cursor-pointer items-center gap-2.5 rounded-md px-2.5 text-sm outline-none data-highlighted:bg-muted [&_svg]:size-4 [&_svg]:text-muted-foreground'

export function AccountMenu({ name, children }: { name: string; children: ReactNode }) {
  const t = useT()
  const [changing, setChanging] = useState(false)
  return (
    <>
      <DropdownMenu.Root>
        <DropdownMenu.Trigger title={name} aria-label={t('{name} 계정 메뉴', { name })}
          className="flex min-w-0 flex-1 cursor-pointer items-center gap-2.5 rounded-lg text-left outline-none focus-visible:ring-3 focus-visible:ring-ring/50">
          {children}
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content side="top" align="start" sideOffset={8} className="z-50 min-w-48 rounded-xl border bg-card p-1 text-foreground shadow-lg">
            <DropdownMenu.Item asChild className={item}><Link to="/memories"><Brain /> {t('내 기억')}</Link></DropdownMenu.Item>
            <DropdownMenu.Item asChild className={item}><Link to="/connections"><Link2 /> {t('연결된 계정')}</Link></DropdownMenu.Item>
            <DropdownMenu.Item className={item} onSelect={() => setChanging(true)}><KeyRound /> {t('비밀번호 변경')}</DropdownMenu.Item>
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>
      <Dialog open={changing} onOpenChange={setChanging}>
        <DialogContent>{changing && <PasswordForm onDone={() => setChanging(false)} />}</DialogContent>
      </Dialog>
    </>
  )
}

function PasswordForm({ onDone }: { onDone: () => void }) {
  const t = useT()
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [again, setAgain] = useState('')
  const mismatch = !!again && next !== again
  const ready = !!current && next.length >= MIN_PASSWORD && next === again
  const change = useMutation({
    mutationFn: () => authApi.changePassword(current, next),
    onSuccess: () => { toast.success(t('비밀번호를 바꿨어요.')); onDone() },
  })
  return (
    <form className="grid gap-4" onSubmit={(event) => { event.preventDefault(); if (ready) change.mutate() }}>
      <DialogHeader>
        <DialogTitle>{t('비밀번호 변경')}</DialogTitle>
        <DialogDescription>{t('바꾸면 다른 기기에서는 로그아웃돼요.')}</DialogDescription>
      </DialogHeader>
      <div className="grid gap-1.5">
        <Label htmlFor="password-current">{t('지금 비밀번호')}</Label>
        <Input id="password-current" type="password" autoComplete="current-password" required value={current} onChange={(event) => setCurrent(event.target.value)} />
      </div>
      <div className="grid gap-1.5">
        <Label htmlFor="password-next">{t('새 비밀번호 ({n}자 이상)', { n: MIN_PASSWORD })}</Label>
        <Input id="password-next" type="password" autoComplete="new-password" required minLength={MIN_PASSWORD} value={next} onChange={(event) => setNext(event.target.value)} />
      </div>
      <div className="grid gap-1.5">
        <Label htmlFor="password-again">{t('새 비밀번호 확인')}</Label>
        <Input id="password-again" type="password" autoComplete="new-password" required aria-invalid={mismatch} value={again} onChange={(event) => setAgain(event.target.value)} />
        {mismatch && <p className="text-xs text-destructive">{t('두 비밀번호가 달라요.')}</p>}
      </div>
      {change.isError && <p role="alert" className="text-sm text-destructive">{errorMessage(change.error)}</p>}
      <DialogFooter>
        <Button type="submit" disabled={!ready || change.isPending}>{change.isPending ? t('바꾸는 중…') : t('비밀번호 바꾸기')}</Button>
      </DialogFooter>
    </form>
  )
}
