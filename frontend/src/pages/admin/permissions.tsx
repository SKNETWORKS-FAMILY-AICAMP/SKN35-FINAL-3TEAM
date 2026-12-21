// 관리자: 화면 권한. 행 = 화면, 열 = 역할. 칸마다 쓰기(보기·쓰기)·보기만·못 봄을 고른다.
// 한 사람이 역할을 여럿 가지면 가장 좁은 권한이 적용된다. 화면 권한을 정하지 않은 칸은 로그인 역할의 기본 권한으로 결정된다.
// 바꾼 칸은 표시해 두었다가 역할별로 한 번에 저장한다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, Plus, RotateCcw, Save, ShieldAlert } from 'lucide-react'
import { Fragment, useState } from 'react'
import { toast } from 'sonner'
import { adminApi } from '@/api/admin'
import { api } from '@/api/client'
import type { Screen, ScreenAccess, ScreenPermissions } from '@/api/types'
import { PageHeader, QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { CreateRoleDialog } from '@/features/admin/create-role-dialog'
import { UserAccessPanel } from '@/features/admin/user-access-panel'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useT } from '@/lib/i18n'
import { cn, errorMessage } from '@/lib/utils'

const SECTIONS: { title: string; tone: string; screens: [Screen, string][] }[] = [
  { title: '업무 화면 (사용자 앱)', tone: 'bg-accent text-accent-foreground', screens: [
    ['chat', '작업 채팅'], ['documents', '내 문서함'], ['approvals', '승인함'], ['inbox', '알림 표시'], ['agents', '에이전트 만들기·편집'],
    ['workflows', '워크플로'], ['templates', '템플릿 사용'], ['sharing', '부서·전사 공유 요청'],
  ] },
  { title: '관리자 콘솔', tone: 'bg-warning/10 text-warning', screens: [
    ['dashboard', '대시보드'], ['admin_templates', '추천 템플릿'], ['admin_knowledge', '전사 문서'], ['mcp', 'MCP 서버'], ['policy', '정책 규칙'], ['audit', '감사 로그'],
  ] },
]
// 칸 모양: 쓰기 = 채운 칩, 보기만 = 옅은 칩, 못 봄 = 회색, 제한 없음 = 점선
const CELL: Record<string, string> = {
  write: 'border-primary bg-primary text-primary-foreground dark:bg-primary dark:hover:bg-primary/90',
  read: 'border-transparent bg-accent text-accent-foreground dark:bg-accent dark:hover:bg-accent',
  none: 'border-transparent bg-surface-3 text-muted-foreground dark:bg-surface-3 dark:hover:bg-surface-3',
  unset: 'border-dashed border-input bg-transparent text-muted-foreground dark:bg-transparent',
}
const UNSET = 'unset'
const LEVELS: [ScreenAccess | typeof UNSET, string][] = [[UNSET, '기본 권한'], ['write', '쓰기'], ['read', '보기만'], ['none', '못 봄']]
const ROLE_LABEL: Record<string, string> = { admin: '관리자', member: '직원', dept_head: '부서장' }

export default function PermissionsPage() {
  const t = useT()
  const roleLabel = (name: string) => (ROLE_LABEL[name] ? t(ROLE_LABEL[name]) : name)
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['admin-screen-roles'], queryFn: api.admin.screenRoles })
  const counts = useQuery({ queryKey: ['admin-roles'], queryFn: adminApi.roles })
  const [draft, setDraft] = useState<Record<string, ScreenPermissions>>({})
  const [creating, setCreating] = useState(false)
  const people = (role: string) => counts.data?.find((c) => c.role === role)?.active_user_count

  const roles = q.data ?? []
  const value = (role: string, saved: ScreenPermissions) => draft[role] ?? saved
  const changed = roles.filter((r) => draft[r.name])
  const customRoles = roles.filter((r) => !(r.name in ROLE_LABEL))

  const set = (role: string, saved: ScreenPermissions, screen: Screen, level: string) => {
    const next = { ...value(role, saved) }
    if (level === UNSET) delete next[screen]
    else next[screen] = level as ScreenAccess
    setDraft((d) => ({ ...d, [role]: next }))
  }

  const save = useMutation({
    mutationFn: async () => {
      let done = 0
      try {
        for (const r of changed) {
          await api.admin.setScreenRole(r.name, draft[r.name])
          done += 1
        }
      } catch (e) {
        throw new Error(t('{n}개 역할 저장 후 멈췄어요. {msg}', { n: done, msg: errorMessage(e) }))
      }
      return done
    },
    onSuccess: (done) => { setDraft({}); toast.success(t('역할 {n}개의 화면 권한을 저장했어요.', { n: done })) },
    onError: (e) => toast.error(errorMessage(e)),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ['admin-screen-roles'] })
      qc.invalidateQueries({ queryKey: ['me'] })
    },
  })

  return (
    <div className="pb-10">
      <PageHeader title={t('화면 권한')} description={t('역할마다 화면을 쓰기·보기만·못 봄으로 정해요. 업무 화면과 관리자 콘솔은 따로예요.')}>
        <Button variant="outline" disabled={!q.data} onClick={() => setCreating(true)}><Plus /> {t('역할 만들기')}</Button>
        <Button variant="secondary" disabled={!changed.length || save.isPending} onClick={() => setDraft({})}><RotateCcw /> {t('되돌리기')}</Button>
        <Button disabled={!changed.length || save.isPending} onClick={() => save.mutate()}><Save /> {changed.length ? t('{n}개 역할 저장', { n: changed.length }) : t('변경 저장')}</Button>
      </PageHeader>
      <div className="px-8">
        <QueryStatus query={q} className="mb-3" />
        {q.data && (
          <div className="overflow-x-auto rounded-xl border bg-card">
            <Table>
              <TableHeader className="bg-surface-2">
                <TableRow>
                  <TableHead className="h-12 pl-5 text-xs font-normal text-muted-foreground">{t('화면')}</TableHead>
                  {roles.map((r) => (
                    <TableHead key={r.name} className={cn('h-12 w-40 text-center text-sm font-medium', draft[r.name] && 'bg-warning/10')}>
                      {roleLabel(r.name)}
                      {people(r.name) != null && <span className="block text-[11px] font-normal text-muted-foreground">{t('{n}명', { n: people(r.name) ?? 0 })}</span>}
                      {draft[r.name] && <span className="block text-[11px] font-normal text-warning">{t('바뀜')}</span>}
                    </TableHead>
                  ))}
                </TableRow>
              </TableHeader>
              <TableBody>
                {SECTIONS.map((section) => (
                  <Fragment key={section.title}>
                    <TableRow className="bg-surface-2/60 hover:bg-surface-2/60">
                      <TableCell colSpan={roles.length + 1} className="py-2 pl-5">
                        <span className={cn('inline-flex h-6 items-center gap-1.5 rounded-full px-2.5 text-xs font-medium', section.tone)}>
                          <i aria-hidden className="size-1.5 rounded-full bg-current" />{t(section.title)}
                        </span>
                      </TableCell>
                    </TableRow>
                    {section.screens.map(([screen, label]) => (
                      <TableRow key={screen}>
                        <TableCell className="pl-8 text-sm">{t(label)}</TableCell>
                        {roles.map((r) => {
                          const level = value(r.name, r.permissions)[screen] ?? UNSET
                          return (
                            <TableCell key={r.name} className="py-2 text-center">
                              <Select value={level} onValueChange={(v) => set(r.name, r.permissions, screen, v)}>
                                <SelectTrigger size="sm" aria-label={`${t(label)} · ${roleLabel(r.name)}`}
                                  className={cn('mx-auto h-7 w-28 justify-center gap-1 rounded-full border text-xs font-medium shadow-none [&_svg]:text-current [&_svg]:opacity-80', CELL[level])}>
                                  {level === 'write' && <Check aria-hidden className="size-3.5" />}
                                  <SelectValue />
                                </SelectTrigger>
                                <SelectContent>
                                  {LEVELS.map(([lv, text]) => <SelectItem key={lv} value={lv}>{t(text)}</SelectItem>)}
                                </SelectContent>
                              </Select>
                            </TableCell>
                          )
                        })}
                      </TableRow>
                    ))}
                  </Fragment>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
        <p className="mt-3 flex items-center gap-2 text-[13px] text-muted-foreground">
          <ShieldAlert aria-hidden className="size-4 shrink-0 text-warning" />
          {t('한 사람이 역할을 여럿 가지면 가장 좁은 권한이 적용돼요. 기본 권한은 로그인 역할과 해당 화면의 서버 설정을 따릅니다.')}
        </p>
        {q.data && <UserAccessPanel customRoles={customRoles} label={roleLabel} />}
      </div>
      {creating && <CreateRoleDialog roles={roles} label={roleLabel} onClose={() => setCreating(false)} />}
    </div>
  )
}
