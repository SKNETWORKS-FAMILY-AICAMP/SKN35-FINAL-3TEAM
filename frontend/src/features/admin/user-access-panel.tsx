// 사용자 한 사람에게 화면 역할을 배정·해제하고, 비밀번호 재설정 코드를 발급한다.
// - 배정: PUT /api/admin/screen-roles/:role/users/:user_id, 해제: DELETE 같은 주소 (직접 만든 역할만 된다)
// - 재설정 코드: POST /api/admin/users/:id/password-reset. 코드는 이 화면에 한 번만 보이고 어디에도 남기지 않는다.
// 서버가 '누가 어떤 역할인지' 목록은 아직 주지 않아서, 역할별 인원 수(GET /api/admin/roles)만 보여 준다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Copy, KeyRound, Search, UserMinus, UserPlus, X } from 'lucide-react'
import { useDeferredValue, useEffect, useState } from 'react'
import { toast } from 'sonner'
import { adminApi, type PasswordResetIssued } from '@/api/admin'
import { api } from '@/api/client'
import type { ScreenRole, UserRef } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { useT } from '@/lib/i18n'
import { cn, errorMessage, formatTime } from '@/lib/utils'
import { useConfirm } from '@/components/confirm-dialog'

export function UserAccessPanel({ customRoles, label }: { customRoles: ScreenRole[]; label: (name: string) => string }) {
  const [ask, askDialog] = useConfirm()
  const t = useT()
  const qc = useQueryClient()
  const [text, setText] = useState('')
  const q = useDeferredValue(text.trim())
  const users = useQuery({ queryKey: ['users', q], queryFn: () => api.users(q), enabled: q.length > 0 })
  const [user, setUser] = useState<UserRef | null>(null)
  const [role, setRole] = useState('')
  const [issued, setIssued] = useState<(PasswordResetIssued & { for: string }) | null>(null)
  const departments = useQuery({ queryKey: ['user-departments', user?.id], queryFn: () => adminApi.userDepartments(user!.id), enabled: !!user })
  const [departmentIds, setDepartmentIds] = useState<number[]>([])
  const [departmentGrades, setDepartmentGrades] = useState<Record<number, number>>({})
  useEffect(() => { if (departments.data) { setDepartmentIds(departments.data.department_ids); setDepartmentGrades(departments.data.department_grades) } }, [departments.data])
  const saveDepartments = useMutation({ mutationFn: () => adminApi.setUserDepartments(user!.id, departmentIds, departmentGrades),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ['user-departments', user?.id] }); toast.success(t('부서 소속을 저장했어요.')) },
    onError: (e) => toast.error(errorMessage(e)) })

  const pick = (u: UserRef) => { setUser(u); setIssued(null) }
  const changed = () => qc.invalidateQueries({ queryKey: ['admin-roles'] })
  const assign = useMutation({
    mutationFn: () => adminApi.assignRole(role, user!.id),
    onSuccess: () => { changed(); toast.success(t("{name} 님에게 '{role}' 역할을 배정했어요.", { name: user!.name, role })) },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const revoke = useMutation({
    mutationFn: () => adminApi.revokeRole(role, user!.id),
    onSuccess: () => { changed(); toast.success(t("{name} 님의 '{role}' 역할을 해제했어요.", { name: user!.name, role })) },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const reset = useMutation({
    mutationFn: () => adminApi.issuePasswordReset(user!.id),
    onSuccess: (r) => setIssued({ ...r, for: user!.name }),
    onError: (e) => toast.error(errorMessage(e)),
  })
  const copy = async () => {
    if (!issued) return
    try {
      await navigator.clipboard.writeText(issued.token)
      toast.success(t('코드를 복사했어요.'))
    } catch {
      toast.error(t('복사하지 못했어요. 코드를 직접 선택해 복사해 주세요.'))
    }
  }
  const busy = assign.isPending || revoke.isPending

  return (
    <section className="mt-6 rounded-xl border bg-card">
      <header className="border-b px-5 py-4">
        <h2 className="text-base font-bold">{t('사용자별 역할 · 비밀번호')}</h2>
        <p className="mt-0.5 text-[13px] text-muted-foreground">{t('사람을 찾아 직접 만든 화면 역할을 배정·해제하거나, 비밀번호 재설정 코드를 발급해요.')}</p>
      </header>
      <div className="grid gap-5 p-5 lg:grid-cols-[minmax(0,320px)_1fr]">
        <div className="min-w-0">
          <Label htmlFor="user-search" className="text-xs">{t('사용자 찾기')}</Label>
          <label className="mt-1.5 flex h-9 items-center gap-2 rounded-md border bg-surface-2 px-3 focus-within:border-ring focus-within:ring-3 focus-within:ring-ring/20">
            <Search aria-hidden className="size-4 shrink-0 text-muted-foreground" />
            <input id="user-search" value={text} placeholder={t('이름 또는 사번')} className="min-w-0 flex-1 bg-transparent text-sm outline-none"
              onChange={(e) => setText(e.target.value)} />
          </label>
          <ul className="mt-2 max-h-64 overflow-y-auto rounded-md border empty:hidden">
            {users.data?.map((u) => (
              <li key={u.id}>
                <button type="button" onClick={() => pick(u)}
                  className={cn('flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-sm hover:bg-surface-2', user?.id === u.id && 'bg-accent text-accent-foreground hover:bg-accent')}>
                  <span className="truncate font-medium">{u.name}</span>
                  <span className="shrink-0 text-xs text-muted-foreground">{u.dept_name ?? t('부서 없음')}</span>
                </button>
              </li>
            ))}
          </ul>
          {users.isError && <p className="mt-2 text-xs text-destructive">{errorMessage(users.error)}</p>}
          {users.isSuccess && !users.data.length && <p className="mt-2 text-xs text-muted-foreground">{t('찾는 사람이 없어요.')}</p>}
        </div>

        {user ? (
          <div className="grid content-start gap-5">
            <div className="flex items-center gap-3">
              <span aria-hidden className="grid size-10 place-items-center rounded-full bg-tile-blue text-sm font-bold text-white">{user.name.slice(0, 1)}</span>
              <div className="min-w-0 flex-1">
                <div className="font-semibold">{user.name}</div>
                <div className="text-xs text-muted-foreground">{user.dept_name ?? t('부서 없음')} · id {user.id}</div>
              </div>
              <Button size="icon-sm" variant="ghost" aria-label={t('선택 해제')} onClick={() => { setUser(null); setIssued(null) }}><X /></Button>
            </div>

            <div className="grid gap-2 border-t pt-4">
              <Label className="text-xs">{t('부서 소속')}</Label>
              {departments.data?.departments.map((dept) => <label key={dept.id} className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={departmentIds.includes(dept.id)} disabled={dept.id === departments.data?.primary_department_id}
                  onChange={(e) => { setDepartmentIds((ids) => e.target.checked ? [...ids, dept.id] : ids.filter((id) => id !== dept.id));
                    setDepartmentGrades((grades) => { if (!e.target.checked) { const next = { ...grades }; delete next[dept.id]; return next }
                      return { ...grades, [dept.id]: grades[dept.id] ?? departments.data?.primary_security_grade ?? 1 } }) }} />
                <span className="flex-1">{dept.name}{dept.id === departments.data?.primary_department_id ? ` · ${t('기본 부서')} · ${t('{n}등급', { n: departments.data.primary_security_grade })}` : ''}</span>
                {departmentIds.includes(dept.id) && dept.id !== departments.data?.primary_department_id && <select aria-label={t('{name} 보안 등급', { name: dept.name })}
                  className="rounded-md border bg-background px-2 py-1 text-xs" value={departmentGrades[dept.id] ?? 1}
                  onChange={(e) => setDepartmentGrades((grades) => ({ ...grades, [dept.id]: Number(e.target.value) }))}>
                  {[1, 2, 3, 4, 5].map((grade) => <option key={grade} value={grade}>{t('{n}등급', { n: grade })}</option>)}
                </select>}
              </label>)}
              <Button className="w-fit" size="sm" variant="outline" disabled={!departments.data || saveDepartments.isPending ||
                departmentIds.slice().sort().join(',') === departments.data.department_ids.slice().sort().join(',') &&
                JSON.stringify(Object.fromEntries(Object.entries(departmentGrades).sort())) === JSON.stringify(Object.fromEntries(Object.entries(departments.data.department_grades).sort()))} onClick={() => saveDepartments.mutate()}>
                {t('부서 소속 저장')}
              </Button>
            </div>

            <div className="grid gap-1.5">
              <Label className="text-xs">{t('화면 역할')}</Label>
              {customRoles.length ? (
                <div className="flex flex-wrap gap-2">
                  <Select value={role} onValueChange={setRole}>
                    <SelectTrigger className="w-60"><SelectValue placeholder={t('역할 고르기')} /></SelectTrigger>
                    <SelectContent>{customRoles.map((r) => <SelectItem key={r.name} value={r.name}>{label(r.name)}</SelectItem>)}</SelectContent>
                  </Select>
                  <Button disabled={!role || busy} onClick={() => assign.mutate()}><UserPlus /> {t('배정')}</Button>
                  <Button variant="outline" disabled={!role || busy} onClick={() => revoke.mutate()}><UserMinus /> {t('해제')}</Button>
                </div>
              ) : (
                <p className="text-sm text-muted-foreground">{t("직접 만든 역할이 없어요. 위의 '역할 만들기'로 먼저 만들어 주세요. 관리자·직원·부서장 같은 기본 역할은 여기서 배정하지 않아요.")}</p>
              )}
            </div>

            <div className="grid gap-2 border-t pt-4">
              <Label className="text-xs">{t('비밀번호 재설정')}</Label>
              <div className="flex flex-wrap items-center gap-2">
                <Button variant="secondary" disabled={reset.isPending}
                  onClick={async () => { if (await ask({ title: t('{name} 님의 비밀번호 재설정 코드를 발급할까요? 전에 발급한 코드는 쓸 수 없게 돼요.', { name: user.name }), action: t('재설정 코드 발급'), destructive: false })) reset.mutate() }}>
                  <KeyRound /> {t('재설정 코드 발급')}
                </Button>
                <span className="text-xs text-muted-foreground">{t("받은 사람은 로그인 화면의 '비밀번호를 잊었나요?'에서 새 비밀번호를 정해요.")}</span>
              </div>
              {issued && (
                <div role="status" className="grid gap-2 rounded-lg border border-warning/60 bg-warning/10 p-3">
                  <p className="text-xs text-warning">{t('{name} 님 코드 · {time}까지 · 이 창을 닫으면 다시 볼 수 없어요.', { name: issued.for, time: formatTime(issued.expires_at) })}</p>
                  <div className="flex items-center gap-2">
                    <code className="min-w-0 flex-1 rounded-md border bg-card px-2.5 py-1.5 font-mono text-xs break-all select-all">{issued.token}</code>
                    <Button size="icon-sm" variant="outline" aria-label={t('코드 복사')} onClick={copy}><Copy /></Button>
                    <Button size="icon-sm" variant="ghost" aria-label={t('코드 숨기기')} onClick={() => setIssued(null)}><X /></Button>
                  </div>
                </div>
              )}
            </div>
          </div>
        ) : (
          <p className="grid place-items-center rounded-lg border border-dashed p-8 text-center text-sm text-muted-foreground">{t('왼쪽에서 사람을 고르면 역할 배정과 비밀번호 재설정을 할 수 있어요.')}</p>
        )}
      {askDialog}
      </div>
    </section>
  )
}
