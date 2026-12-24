// 직원 한 사람 창: 기본 정보·관리자·부서장, 추가 부서, 화면 역할, 비밀번호 코드, 퇴사 처리.
// 위 칸(정보·권한)은 바뀐 값만 PATCH /api/admin/users/:id 로 보낸다. 무엇을 막을지는 서버가 정한다 (routers/employees.py).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Copy, KeyRound, UserCheck, UserMinus, X } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { toast } from 'sonner'
import { adminApi, type EmployeeDetail, type EmployeePatch, type PasswordResetIssued, type UserDepartments } from '@/api/admin'
import { api } from '@/api/client'
import { useMe } from '@/api/hooks'
import { useConfirm } from '@/components/confirm-dialog'
import { QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Switch } from '@/components/ui/switch'
import { useT } from '@/lib/i18n'
import { errorMessage, formatTime, GRADE_NAME, GRADES } from '@/lib/utils'

// 직원 정보가 바뀌면 목록·역할별 인원·부서장·내 권한까지 다시 읽는다
function useRefresh() {
  const qc = useQueryClient()
  return () => ['employees', 'employee', 'admin-departments', 'admin-roles', 'user-departments', 'me'].forEach((key) => qc.invalidateQueries({ queryKey: [key] }))
}

export function GradeSelect({ value, onChange, disabled, label }: { value: number | null; onChange: (n: number) => void; disabled?: boolean; label: string }) {
  const t = useT()
  return (
    <Select value={value === null ? '' : String(value)} disabled={disabled} onValueChange={(v) => onChange(Number(v))}>
      <SelectTrigger aria-label={label} className="w-full"><SelectValue placeholder={t('등급 고르기')} /></SelectTrigger>
      <SelectContent>{GRADES.map((n) => <SelectItem key={n} value={String(n)}>{t('{n}등급', { n })} · {t(GRADE_NAME[n])}</SelectItem>)}</SelectContent>
    </Select>
  )
}

export function DepartmentSelect({ value, onChange, disabled }: { value: number | null; onChange: (id: number) => void; disabled?: boolean }) {
  const t = useT()
  const depts = useQuery({ queryKey: ['admin-departments'], queryFn: adminApi.departments })
  return (
    <Select value={value ? String(value) : ''} disabled={disabled} onValueChange={(v) => onChange(Number(v))}>
      <SelectTrigger aria-label={t('기본 부서')} className="w-full"><SelectValue placeholder={t('부서 고르기')} /></SelectTrigger>
      <SelectContent>{depts.data?.map((d) => <SelectItem key={d.id} value={String(d.id)}>{d.name}</SelectItem>)}</SelectContent>
    </Select>
  )
}

// 비밀번호를 정하는 코드. 서버가 한 번만 주고, 이 화면을 닫으면 다시 볼 수 없다
export function IssuedCode({ name, issued }: { name: string; issued: PasswordResetIssued }) {
  const t = useT()
  const copy = () => navigator.clipboard.writeText(issued.token).then(
    () => toast.success(t('코드를 복사했어요.')), () => toast.error(t('복사하지 못했어요. 코드를 직접 선택해 복사해 주세요.')))
  return (
    <div role="status" className="grid gap-2 rounded-lg border border-warning/60 bg-warning/10 p-3">
      <p className="text-xs text-warning">{t('{name} 님 코드 · {time}까지 · 이 창을 닫으면 다시 볼 수 없어요.', { name, time: formatTime(issued.expires_at) })}</p>
      <div className="flex items-center gap-2">
        <code className="min-w-0 flex-1 rounded-md border bg-card px-2.5 py-1.5 font-mono text-xs break-all select-all">{issued.token}</code>
        <Button size="icon-sm" variant="outline" aria-label={t('코드 복사')} onClick={copy}><Copy /></Button>
      </div>
      <p className="text-xs text-muted-foreground">{t("받은 사람은 로그인 화면의 '비밀번호를 잊었나요?'에서 새 비밀번호를 정해요.")}</p>
    </div>
  )
}

const Section = ({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) => (
  <section className="grid gap-3 border-t pt-5 first:border-0 first:pt-0">
    <div>
      <h3 className="text-sm font-bold">{title}</h3>
      {hint && <p className="mt-0.5 text-xs text-muted-foreground">{hint}</p>}
    </div>
    {children}
  </section>
)

export function EmployeeSheet({ id, onClose }: { id: number; onClose: () => void }) {
  const t = useT()
  const q = useQuery({ queryKey: ['employee', id], queryFn: () => adminApi.employees.get(id) })
  const person = q.data
  return (
    <Sheet open onOpenChange={(open) => !open && onClose()}>
      <SheetContent className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-lg">
        <SheetHeader className="border-b">
          <SheetTitle>{person?.name ?? t('직원')}</SheetTitle>
          <SheetDescription>
            {person && [person.login_id, person.dept_name, person.last_login_at ? t('마지막 로그인 {time}', { time: formatTime(person.last_login_at) }) : t('로그인한 적 없음')].join(' · ')}
          </SheetDescription>
        </SheetHeader>
        <div className="grid min-h-0 flex-1 content-start gap-5 overflow-y-auto p-5">
          <QueryStatus query={q} />
          {person?.is_active && (
            <>
              {/* 저장하면 서버 값으로 칸을 다시 채운다 */}
              <ProfileForm key={`${q.dataUpdatedAt}`} person={person} />
              <ExtraDepartments person={person} />
              <ScreenRoles person={person} />
              <PasswordCode person={person} />
            </>
          )}
          {person && <Employment person={person} />}
        </div>
      </SheetContent>
    </Sheet>
  )
}

function ProfileForm({ person }: { person: EmployeeDetail }) {
  const t = useT()
  const refresh = useRefresh()
  const me = useMe().data
  const depts = useQuery({ queryKey: ['admin-departments'], queryFn: adminApi.departments })
  const saved = { name: person.name, dept_id: person.dept_id, position: person.position ?? '', security_grade: person.security_grade,
    is_admin: person.roles.includes('admin'), is_dept_head: person.roles.includes('dept_head') }
  const [form, setForm] = useState(saved)
  const patch = Object.fromEntries(Object.entries(form).filter(([k, v]) => saved[k as keyof typeof saved] !== v)) as EmployeePatch
  const self = me?.id === person.id
  const head = depts.data?.find((d) => d.id === form.dept_id)?.head
  const save = useMutation({
    mutationFn: () => adminApi.employees.change(person.id, patch),
    onSuccess: () => { refresh(); toast.success(t('{name} 님 정보를 저장했어요.', { name: form.name })) },
    onError: (e) => toast.error(errorMessage(e)),
  })
  return (
    <Section title={t('정보와 권한')} hint={self ? t('본인의 권한·보안 등급은 다른 관리자가 바꿔야 해요.') : undefined}>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="grid gap-1.5"><Label htmlFor="emp-name">{t('이름')}</Label>
          <Input id="emp-name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></div>
        <div className="grid gap-1.5"><Label htmlFor="emp-position">{t('직급')}</Label>
          <Input id="emp-position" value={form.position} onChange={(e) => setForm({ ...form, position: e.target.value })} /></div>
        <div className="grid gap-1.5"><Label>{t('기본 부서')}</Label>
          <DepartmentSelect value={form.dept_id} onChange={(dept_id) => setForm({ ...form, dept_id })} /></div>
        <div className="grid gap-1.5"><Label>{t('보안 등급')}</Label>
          <GradeSelect label={t('보안 등급')} value={form.security_grade} disabled={self} onChange={(security_grade) => setForm({ ...form, security_grade })} /></div>
      </div>
      <label className="flex items-center gap-3 rounded-lg border px-3 py-2.5 text-sm">
        <Switch checked={form.is_admin} disabled={self} onCheckedChange={(is_admin) => setForm({ ...form, is_admin })} />
        <span><b>{t('관리자')}</b><span className="block text-xs text-muted-foreground">{t('관리자 콘솔 전체를 쓰고 전사 공유를 승인해요.')}</span></span>
      </label>
      <label className="flex items-center gap-3 rounded-lg border px-3 py-2.5 text-sm">
        <Switch checked={form.is_dept_head} disabled={self} onCheckedChange={(is_dept_head) => setForm({ ...form, is_dept_head })} />
        <span><b>{t('부서장')}</b>
          <span className="block text-xs text-muted-foreground">
            {patch.is_dept_head && head && head.id !== person.id ? t('지금 부서장 {name} 님은 해제되고, 대기 중인 부서 공유 요청이 넘어와요.', { name: head.name }) : t('기본 부서의 문서를 관리하고 부서 공유를 승인해요.')}
          </span></span>
      </label>
      <Button className="w-fit" disabled={!Object.keys(patch).length || !form.name.trim() || save.isPending} onClick={() => save.mutate()}>{t('저장')}</Button>
    </Section>
  )
}

function ExtraDepartments({ person }: { person: EmployeeDetail }) {
  const t = useT()
  const q = useQuery({ queryKey: ['user-departments', person.id], queryFn: () => adminApi.userDepartments(person.id) })
  return (
    <Section title={t('추가 부서')} hint={t('겸직하는 부서예요. 부서마다 볼 수 있는 문서 등급을 따로 정해요.')}>
      <QueryStatus query={q} />
      {q.data && <ExtraDepartmentsForm key={q.dataUpdatedAt} id={person.id} data={q.data} />}
    </Section>
  )
}

function ExtraDepartmentsForm({ id, data }: { id: number; data: UserDepartments }) {
  const t = useT()
  const refresh = useRefresh()
  const [grades, setGrades] = useState<Record<number, number>>(data.department_grades)
  const ids = Object.keys(grades).map(Number)
  const same = ids.length === Object.keys(data.department_grades).length && ids.every((d) => data.department_grades[d] === grades[d])
  const save = useMutation({
    mutationFn: () => adminApi.setUserDepartments(id, ids, grades),
    onSuccess: () => { refresh(); toast.success(t('부서 소속을 저장했어요.')) },
    onError: (e) => toast.error(errorMessage(e)),
  })
  return (
    <>
      <ul className="max-h-52 divide-y overflow-y-auto rounded-lg border">
        {data.departments.filter((d) => d.id !== data.primary_department_id).map((d) => (
          <li key={d.id} className="flex min-h-11 items-center gap-3 px-3 text-sm">
            <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-2.5 py-2">
              <Checkbox checked={d.id in grades} onCheckedChange={(on) => setGrades((now) => {
                const next = { ...now }
                if (on === true) next[d.id] = data.primary_security_grade
                else delete next[d.id]
                return next
              })} />
              <span className="truncate">{d.name}</span>
            </label>
            {d.id in grades && <div className="w-32 shrink-0"><GradeSelect label={t('{name} 보안 등급', { name: d.name })} value={grades[d.id]} onChange={(n) => setGrades({ ...grades, [d.id]: n })} /></div>}
          </li>
        ))}
      </ul>
      <Button className="w-fit" size="sm" variant="outline" disabled={same || save.isPending} onClick={() => save.mutate()}>{t('부서 소속 저장')}</Button>
    </>
  )
}

function ScreenRoles({ person }: { person: EmployeeDetail }) {
  const t = useT()
  const refresh = useRefresh()
  const all = useQuery({ queryKey: ['admin-screen-roles'], queryFn: api.admin.screenRoles })
  const free = all.data?.map((r) => r.name).filter((name) => name.startsWith('screen_') && !person.screen_roles.includes(name)) ?? []
  const change = useMutation({
    mutationFn: ({ role, on }: { role: string; on: boolean }) => (on ? adminApi.assignRole(role, person.id) : adminApi.revokeRole(role, person.id)),
    onSuccess: (_, { role, on }) => { refresh(); toast.success(on ? t("{name} 님에게 '{role}' 역할을 배정했어요.", { name: person.name, role }) : t("{name} 님의 '{role}' 역할을 해제했어요.", { name: person.name, role })) },
    onError: (e) => toast.error(errorMessage(e)),
  })
  return (
    <Section title={t('화면 역할')} hint={t("'역할별 화면 권한'에서 직접 만든 역할이에요. 대시보드·정책 규칙·감사 로그 보기를 주면 관리자 콘솔의 그 화면만 열려요.")}>
      {person.screen_roles.length > 0 && (
        <ul className="flex flex-wrap gap-1.5">
          {person.screen_roles.map((role) => (
            <li key={role} className="inline-flex h-7 items-center gap-1 rounded-full bg-accent pr-1 pl-3 font-mono text-xs text-accent-foreground">
              {role}
              <button type="button" aria-label={t('{role} 역할 해제', { role })} disabled={change.isPending} className="grid size-5 place-items-center rounded-full hover:bg-foreground/10" onClick={() => change.mutate({ role, on: false })}><X className="size-3.5" /></button>
            </li>
          ))}
        </ul>
      )}
      {free.length > 0 ? (
        <Select value="" disabled={change.isPending} onValueChange={(role) => change.mutate({ role, on: true })}>
          <SelectTrigger className="w-full" aria-label={t('화면 역할')}><SelectValue placeholder={t('역할을 골라 배정')} /></SelectTrigger>
          <SelectContent>{free.map((name) => <SelectItem key={name} value={name}>{name}</SelectItem>)}</SelectContent>
        </Select>
      ) : !person.screen_roles.length && <p className="text-sm text-muted-foreground">{t("직접 만든 역할이 없어요. '역할별 화면 권한'에서 먼저 만들어 주세요.")}</p>}
    </Section>
  )
}

function PasswordCode({ person }: { person: EmployeeDetail }) {
  const t = useT()
  const [ask, askDialog] = useConfirm()
  const issue = useMutation({ mutationFn: () => adminApi.issuePasswordReset(person.id), onError: (e) => toast.error(errorMessage(e)) })
  return (
    <Section title={t('비밀번호')} hint={person.has_password ? undefined : t('아직 첫 비밀번호를 정하지 않았어요.')}>
      <Button className="w-fit" variant="secondary" disabled={issue.isPending}
        onClick={async () => { if (await ask({ title: t('{name} 님의 비밀번호 재설정 코드를 발급할까요? 전에 발급한 코드는 쓸 수 없게 돼요.', { name: person.name }), action: t('재설정 코드 발급'), destructive: false })) issue.mutate() }}>
        <KeyRound /> {t('재설정 코드 발급')}
      </Button>
      {issue.data && <IssuedCode name={person.name} issued={issue.data} />}
      {askDialog}
    </Section>
  )
}

function Employment({ person }: { person: EmployeeDetail }) {
  const t = useT()
  const refresh = useRefresh()
  const self = useMe().data?.id === person.id
  const [ask, askDialog] = useConfirm()
  const { impact } = person
  const change = useMutation({
    mutationFn: (is_active: boolean) => adminApi.employees.change(person.id, { is_active }),
    onSuccess: (r) => { refresh(); toast.success(r.is_active ? t('{name} 님 계정을 다시 켰어요.', { name: r.name }) : t('{name} 님을 퇴사 처리했어요.', { name: r.name })) },
    onError: (e) => toast.error(errorMessage(e)),
  })
  if (!person.is_active) return (
    <Section title={t('비활성 계정')} hint={[t('로그인할 수 없어요. 다시 켜도 관리자·부서장 권한은 돌아오지 않아요.'), impact.shared_agents ? t('공유한 에이전트 {n}개는 다른 직원이 계속 써요.', { n: impact.shared_agents }) : ''].join(' ')}>
      <Button className="w-fit" variant="outline" disabled={change.isPending} onClick={() => change.mutate(true)}><UserCheck /> {t('계정 다시 켜기')}</Button>
    </Section>
  )
  const effects = [
    t('바로 로그아웃되고 다시 로그인할 수 없어요.'),
    impact.shared_agents ? t('공유한 에이전트 {n}개는 다른 직원이 계속 써요.', { n: impact.shared_agents }) : '',
    impact.scheduled_workflows ? t('예약해 둔 워크플로 {n}개는 더 실행되지 않아요.', { n: impact.scheduled_workflows }) : '',
    impact.headed_departments.length ? t('{dept} 부서장 자리가 비어요. 새 부서장을 정하기 전에는 부서 공유를 승인할 수 없어요.', { dept: impact.headed_departments.join(', ') }) : '',
    impact.pending_approvals ? t('이 사람의 승인을 기다리는 일이 {n}건 있어요.', { n: impact.pending_approvals }) : '',
  ].filter(Boolean)
  return (
    <Section title={t('퇴사 처리')} hint={t('계정을 지우지 않고 비활성으로 바꿔요. 기록은 그대로 남아요.')}>
      <ul className="grid list-disc gap-1 pl-5 text-[13px] text-strong">{effects.map((e) => <li key={e}>{e}</li>)}</ul>
      <Button className="w-fit" variant="destructive" disabled={self || change.isPending}
        onClick={async () => { if (await ask({ title: t('{name} 님을 퇴사 처리할까요?', { name: person.name }), description: effects.join(' '), action: t('퇴사 처리') })) change.mutate(false) }}>
        <UserMinus /> {t('퇴사 처리')}
      </Button>
      {askDialog}
    </Section>
  )
}
