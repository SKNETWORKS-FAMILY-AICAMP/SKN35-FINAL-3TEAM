// 관리자: 직원 관리. 계정을 찾고, 추가하고, 부서·권한·비밀번호·퇴사를 한 사람 창(EmployeeSheet)에서 처리한다.
// '역할별 화면 권한' 표의 역할 이름을 누르면 ?role= 로 넘어와 그 역할을 가진 사람만 보인다.
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Search, UserPlus } from 'lucide-react'
import { useDeferredValue, useState } from 'react'
import { useSearchParams } from 'react-router'
import { toast } from 'sonner'
import { adminApi, type EmployeeQuery } from '@/api/admin'
import { PageHeader, QueryStatus } from '@/components/layout'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { DepartmentSelect, EmployeeSheet, GradeSelect, IssuedCode } from '@/features/admin/employee-sheet'
import { useT } from '@/lib/i18n'
import { cn, errorMessage, formatTime, GRADES, ROLE_LABEL } from '@/lib/utils'

const ALL = 'all'
const STATUS: [NonNullable<EmployeeQuery['status']>, string][] = [['active', '재직 중'], ['inactive', '비활성'], ['all', '모두']]

export default function EmployeesPage() {
  const t = useT()
  const [params, setParams] = useSearchParams()
  const role = params.get('role') ?? undefined
  const [text, setText] = useState('')
  const [status, setStatus] = useState<NonNullable<EmployeeQuery['status']>>('active')
  const [dept, setDept] = useState<number | undefined>()
  const [open, setOpen] = useState<number | null>(null)
  const [adding, setAdding] = useState(false)
  const filter = { q: useDeferredValue(text.trim()) || undefined, status, dept_id: dept, role }
  const q = useInfiniteQuery({
    queryKey: ['employees', filter],
    queryFn: ({ pageParam }) => adminApi.employees.list({ ...filter, offset: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => {
      const loaded = pages.reduce((n, p) => n + p.items.length, 0)
      return loaded < last.total_count ? loaded : undefined
    },
  })
  const depts = useQuery({ queryKey: ['admin-departments'], queryFn: adminApi.departments })
  const roles = useQuery({ queryKey: ['admin-roles'], queryFn: adminApi.roles })
  const rows = q.data?.pages.flatMap((p) => p.items) ?? []
  const roleLabel = (name: string) => (ROLE_LABEL[name] ? t(ROLE_LABEL[name]) : name)
  const setRole = (v: string) => setParams(v === ALL ? {} : { role: v }, { replace: true })

  return (
    <div className="pb-10">
      <PageHeader title={t('직원 관리')} description={t('계정을 만들고 부서·보안 등급·권한을 정해요. 퇴사한 사람은 비활성으로 바꿔요.')}>
        <Button onClick={() => setAdding(true)}><UserPlus /> {t('계정 추가')}</Button>
      </PageHeader>
      <div className="flex flex-wrap items-center gap-2 px-8 pb-4">
        <div className="relative w-56">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input className="pl-8" aria-label={t('직원 찾기')} placeholder={t('이름 또는 사번')} value={text} onChange={(e) => setText(e.target.value)} />
        </div>
        <Select value={dept ? String(dept) : ALL} onValueChange={(v) => setDept(v === ALL ? undefined : Number(v))}>
          <SelectTrigger className="w-52" aria-label={t('부서')}><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>{t('부서: 전체')}</SelectItem>
            {depts.data?.map((d) => <SelectItem key={d.id} value={String(d.id)}>{d.name}</SelectItem>)}
          </SelectContent>
        </Select>
        <Select value={role ?? ALL} onValueChange={setRole}>
          <SelectTrigger className="w-48" aria-label={t('역할')}><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>{t('역할: 전체')}</SelectItem>
            {[...new Set([...(roles.data?.map((r) => r.role) ?? []), ...(role ? [role] : [])])].map((r) => <SelectItem key={r} value={r}>{roleLabel(r)}</SelectItem>)}
          </SelectContent>
        </Select>
        <div className="flex gap-1 rounded-[10px] bg-surface-2 p-1">
          {STATUS.map(([value, label]) => (
            <button key={value} type="button" aria-pressed={status === value} onClick={() => setStatus(value)}
              className={cn('rounded-lg px-3 py-1 text-[13px] text-strong hover:text-foreground', status === value && 'bg-card font-semibold text-foreground shadow-sm')}>{t(label)}</button>
          ))}
        </div>
        {q.data && <span className="ml-auto text-xs text-muted-foreground">{t('{n}명', { n: q.data.pages[0].total_count })}</span>}
      </div>

      <div className="px-8">
        <QueryStatus query={q} />
        {q.data && (
          <div className="overflow-hidden rounded-xl border bg-card">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="pl-4">{t('이름')}</TableHead><TableHead>{t('부서')}</TableHead><TableHead>{t('직급')}</TableHead>
                  <TableHead>{t('등급')}</TableHead><TableHead>{t('역할')}</TableHead><TableHead>{t('마지막 로그인')}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((p) => (
                  <TableRow key={p.id} className={cn('cursor-pointer [&_td]:py-2.5', !p.is_active && 'text-muted-foreground')} onClick={() => setOpen(p.id)}>
                    <TableCell className="pl-4">
                      <button type="button" className="text-left" onClick={(e) => { e.stopPropagation(); setOpen(p.id) }}>
                        <span className="block text-sm font-semibold">{p.name}</span>
                        <span className="block text-xs text-muted-foreground">{p.login_id}</span>
                      </button>
                    </TableCell>
                    <TableCell className="text-sm">{p.dept_name}</TableCell>
                    <TableCell className="text-sm">{p.position ?? '—'}</TableCell>
                    <TableCell className="text-sm tabular-nums">{t('{n}등급', { n: p.security_grade })}</TableCell>
                    <TableCell>
                      <div className="flex flex-wrap gap-1">
                        {!p.is_active && <Badge variant="secondary">{t('비활성')}</Badge>}
                        {[...p.roles.filter((r) => r !== 'member'), ...p.screen_roles].map((r) => <Badge key={r} variant="outline">{roleLabel(r)}</Badge>)}
                      </div>
                    </TableCell>
                    <TableCell className="text-xs text-muted-foreground tabular-nums">
                      {p.last_login_at ? formatTime(p.last_login_at) : p.has_password ? '—' : t('첫 비밀번호 전')}
                    </TableCell>
                  </TableRow>
                ))}
                {!rows.length && <TableRow><TableCell colSpan={6} className="py-10 text-center text-muted-foreground">{t('조건에 맞는 직원이 없어요.')}</TableCell></TableRow>}
              </TableBody>
            </Table>
          </div>
        )}
        {q.hasNextPage && <div className="pt-4 text-center"><Button variant="outline" disabled={q.isFetchingNextPage} onClick={() => q.fetchNextPage()}>{t('더 보기')}</Button></div>}
      </div>
      {open !== null && <EmployeeSheet key={open} id={open} onClose={() => setOpen(null)} />}
      {adding && <AddDialog onClose={() => setAdding(false)} />}
    </div>
  )
}

const BLANK = { login_id: '', name: '', dept_id: null as number | null, position: '', security_grade: GRADES[0] as number }

// 계정 만들기 → 첫 비밀번호를 정할 코드를 한 번 보여 준다
function AddDialog({ onClose }: { onClose: () => void }) {
  const t = useT()
  const qc = useQueryClient()
  const [form, setForm] = useState(BLANK)
  const create = useMutation({
    mutationFn: () => adminApi.employees.create({ ...form, dept_id: form.dept_id!, position: form.position.trim() || null }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['employees'] }); qc.invalidateQueries({ queryKey: ['admin-roles'] }) },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const done = create.data
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{done ? t('{name} 님 계정을 만들었어요', { name: done.user.name }) : t('계정 추가')}</DialogTitle>
          <DialogDescription>{done ? t('이 코드를 본인에게 전해 주세요. 시간이 지나면 직원 창에서 다시 발급할 수 있어요.') : t('첫 비밀번호는 본인이 정해요. 만들고 나면 전달할 코드가 나와요.')}</DialogDescription>
        </DialogHeader>
        {done ? (
          <>
            <IssuedCode name={done.user.name} issued={done} />
            <DialogFooter><Button onClick={onClose}>{t('닫기')}</Button></DialogFooter>
          </>
        ) : (
          <form className="grid gap-4" onSubmit={(e) => { e.preventDefault(); create.mutate() }}>
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="grid gap-1.5"><Label htmlFor="new-login">{t('사번')}</Label>
                <Input id="new-login" autoFocus autoComplete="off" value={form.login_id} onChange={(e) => setForm({ ...form, login_id: e.target.value.trim() })} />
                <p className="text-xs text-muted-foreground">{t('로그인할 때 써요. 영문·숫자와 . _ - 만 되고, 나중에 바꿀 수 없어요.')}</p></div>
              <div className="grid gap-1.5 content-start"><Label htmlFor="new-name">{t('이름')}</Label>
                <Input id="new-name" autoComplete="off" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></div>
              <div className="grid gap-1.5"><Label>{t('기본 부서')}</Label>
                <DepartmentSelect value={form.dept_id} onChange={(dept_id) => setForm({ ...form, dept_id })} /></div>
              <div className="grid gap-1.5"><Label htmlFor="new-position">{t('직급')}</Label>
                <Input id="new-position" autoComplete="off" value={form.position} onChange={(e) => setForm({ ...form, position: e.target.value })} /></div>
              <div className="grid gap-1.5"><Label>{t('보안 등급')}</Label>
                <GradeSelect label={t('보안 등급')} value={form.security_grade} onChange={(security_grade) => setForm({ ...form, security_grade })} /></div>
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={onClose}>{t('취소')}</Button>
              <Button type="submit" disabled={!form.login_id || !form.name.trim() || !form.dept_id || create.isPending}>{t('만들기')}</Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  )
}
