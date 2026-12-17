// 화면 역할 만들기 (POST /api/admin/screen-roles). 이름은 서버 규칙대로 screen_ 로 시작한다.
// 만든 뒤 칸별 권한은 화면 권한 표에서 고친다. 기존 역할의 권한을 복사해 시작할 수도 있다.
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { toast } from 'sonner'
import { adminExtra } from '@/api/admin-extra'
import type { ScreenRole } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { useT } from '@/lib/i18n'
import { errorMessage } from '@/lib/utils'

const PREFIX = 'screen_'
const NAME = /^[a-z][a-z0-9_-]{0,42}$/ // 서버: ^screen_[a-z][a-z0-9_-]{0,42}$
const EMPTY = '__empty'

export function CreateRoleDialog({ roles, label, onClose }: { roles: ScreenRole[]; label: (name: string) => string; onClose: () => void }) {
  const t = useT()
  const qc = useQueryClient()
  const [suffix, setSuffix] = useState('')
  const [from, setFrom] = useState(EMPTY)
  const valid = NAME.test(suffix)
  const create = useMutation({
    mutationFn: () => adminExtra.createScreenRole(PREFIX + suffix, roles.find((r) => r.name === from)?.permissions ?? {}),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ['admin-screen-roles'] })
      qc.invalidateQueries({ queryKey: ['admin-roles'] })
      toast.success(t("'{name}' 역할을 만들었어요. 표에서 화면별 권한을 정해 주세요.", { name: r.name }))
      onClose()
    },
    onError: (e) => toast.error(errorMessage(e)),
  })

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{t('화면 역할 만들기')}</DialogTitle>
          <DialogDescription>{t('만든 역할을 사용자에게 배정하면 그 사람에게 표의 화면 권한이 적용돼요.')}</DialogDescription>
        </DialogHeader>
        <form className="grid gap-4" onSubmit={(e) => { e.preventDefault(); if (valid) create.mutate() }}>
          <div className="grid gap-1.5">
            <Label htmlFor="role-name">{t('역할 이름')}</Label>
            <div className="flex h-9 items-center rounded-md border bg-surface-2 focus-within:border-ring focus-within:ring-3 focus-within:ring-ring/20">
              <span className="pl-3 font-mono text-sm text-muted-foreground">{PREFIX}</span>
              <Input id="role-name" autoFocus value={suffix} placeholder={t('예: finance_viewer')}
                className="h-full border-0 bg-transparent pl-0.5 font-mono shadow-none focus-visible:ring-0 dark:bg-transparent"
                onChange={(e) => setSuffix(e.target.value.trim().toLowerCase())} />
            </div>
            <p className={suffix && !valid ? 'text-xs text-destructive' : 'text-xs text-muted-foreground'}>
              {t('영어 소문자로 시작하고 소문자·숫자·_·- 만 쓸 수 있어요 (43자까지).')}
            </p>
          </div>
          <div className="grid gap-1.5">
            <Label>{t('시작 권한')}</Label>
            <Select value={from} onValueChange={setFrom}>
              <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value={EMPTY}>{t('비워 두기 (모두 제한 없음)')}</SelectItem>
                {roles.map((r) => <SelectItem key={r.name} value={r.name}>{t('{name} 권한 복사', { name: label(r.name) })}</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>{t('취소')}</Button>
            <Button type="submit" disabled={!valid || create.isPending}>{create.isPending ? t('만드는 중…') : t('만들기')}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
