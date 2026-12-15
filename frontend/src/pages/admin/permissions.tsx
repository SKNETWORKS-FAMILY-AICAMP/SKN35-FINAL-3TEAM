// 관리자: 화면 권한. 행 = 화면, 열 = 역할. 칸마다 쓰기(보기·쓰기)·보기만·못 봄을 고른다.
// 한 사람이 역할을 여럿 가지면 가장 좁은 권한이 적용된다. 정하지 않은 칸은 제한 없음.
// 바꾼 칸은 표시해 두었다가 역할별로 한 번에 저장한다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { RotateCcw, Save } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { api } from '@/api/client'
import type { Screen, ScreenAccess, ScreenPermissions } from '@/api/types'
import { PageHeader, QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { cn, errorMessage } from '@/lib/utils'

const SCREENS: [Screen, string][] = [
  ['chat', '작업 채팅'], ['agents', '에이전트'], ['workflows', '워크플로'], ['templates', '템플릿'],
  ['documents', '내 문서함'], ['approvals', '승인함'], ['sharing', '공유 요청'], ['dashboard', '대시보드'],
  ['admin_templates', '템플릿 관리'], ['mcp', 'MCP 서버'], ['policy', '정책 규칙'], ['audit', '감사 로그'],
]
const UNSET = 'unset'
const LEVELS: [ScreenAccess | typeof UNSET, string][] = [[UNSET, '제한 없음'], ['write', '쓰기'], ['read', '보기만'], ['none', '못 봄']]
const ROLE_LABEL: Record<string, string> = { admin: '관리자', member: '직원', dept_head: '부서장' }

export default function PermissionsPage() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['admin-screen-roles'], queryFn: api.admin.screenRoles })
  const [draft, setDraft] = useState<Record<string, ScreenPermissions>>({})

  const roles = q.data ?? []
  const value = (role: string, saved: ScreenPermissions) => draft[role] ?? saved
  const changed = roles.filter((r) => draft[r.name])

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
        throw new Error(`${done}개 역할 저장 후 멈췄어요. ${errorMessage(e)}`)
      }
      return done
    },
    onSuccess: (done) => { setDraft({}); toast.success(`역할 ${done}개의 화면 권한을 저장했어요.`) },
    onError: (e) => toast.error(errorMessage(e)),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ['admin-screen-roles'] })
      qc.invalidateQueries({ queryKey: ['me'] })
    },
  })

  return (
    <div>
      <PageHeader title="화면 권한" description="역할마다 화면을 쓰기·보기만·못 봄으로 정해요. 역할이 여럿이면 가장 좁은 권한이 적용돼요.">
        <Button variant="outline" disabled={!changed.length || save.isPending} onClick={() => setDraft({})}><RotateCcw /> 되돌리기</Button>
        <Button disabled={!changed.length || save.isPending} onClick={() => save.mutate()}><Save /> {changed.length ? `${changed.length}개 역할 저장` : '저장'}</Button>
      </PageHeader>
      <div className="px-8 pb-8">
        <QueryStatus query={q} className="mb-3" />
        {q.data && (
          <div className="overflow-x-auto rounded-xl border bg-card">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>화면</TableHead>
                  {roles.map((r) => (
                    <TableHead key={r.name} className={cn('w-36', draft[r.name] && 'bg-warning/8')}>{ROLE_LABEL[r.name] ?? r.name}</TableHead>
                  ))}
                </TableRow>
              </TableHeader>
              <TableBody>
                {SCREENS.map(([screen, label]) => (
                  <TableRow key={screen}>
                    <TableCell className="font-medium">{label}</TableCell>
                    {roles.map((r) => (
                      <TableCell key={r.name}>
                        <Select value={value(r.name, r.permissions)[screen] ?? UNSET} onValueChange={(v) => set(r.name, r.permissions, screen, v)}>
                          <SelectTrigger aria-label={`${label} · ${ROLE_LABEL[r.name] ?? r.name}`} className="w-32"><SelectValue /></SelectTrigger>
                          <SelectContent>
                            {LEVELS.map(([level, text]) => <SelectItem key={level} value={level}>{text}</SelectItem>)}
                          </SelectContent>
                        </Select>
                      </TableCell>
                    ))}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
      </div>
    </div>
  )
}
