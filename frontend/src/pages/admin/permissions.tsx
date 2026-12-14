// 관리자: 화면 권한. 행 = 화면 보기와 그 화면의 기능, 열 = 보안 등급. 바꾼 칸은 표시해 두었다가 한 번에 저장한다.
// 한 줄의 모든 등급을 끄면 아무도 그 화면·기능을 못 쓴다 (메뉴·버튼이 숨겨지고, 서버도 막는다).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { RotateCcw, Save } from 'lucide-react'
import { Fragment, useState } from 'react'
import { toast } from 'sonner'
import { api } from '@/api/client'
import type { PagePermissionItem } from '@/api/types'
import { PageHeader, QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { cn, errorMessage } from '@/lib/utils'

const ALL = ''
const same = (a: number[], b: number[]) => [...a].sort().join() === [...b].sort().join()

export default function PermissionsPage() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['admin-page-permissions'], queryFn: api.admin.pagePermissions })
  const [draft, setDraft] = useState<Record<string, number[]>>({})
  const [page, setPage] = useState(ALL)

  const items = q.data?.items ?? []
  const grades = q.data?.grades ?? []
  const value = (it: PagePermissionItem) => draft[it.key] ?? it.grades
  const changed = items.filter((it) => draft[it.key] && !same(draft[it.key], it.grades))
  const pages = items.filter((it) => it.key === it.page)
  const shown = pages.filter((p) => page === ALL || p.page === page)

  const set = (it: PagePermissionItem, next: number[]) => setDraft((d) => ({ ...d, [it.key]: [...next].sort() }))
  const toggle = (it: PagePermissionItem, g: number, on: boolean) => set(it, on ? [...value(it), g] : value(it).filter((x) => x !== g))
  const toggleRow = (it: PagePermissionItem) => set(it, value(it).length === grades.length ? [] : grades)

  const save = useMutation({
    mutationFn: async () => {
      let done = 0
      try {
        for (const it of changed) {
          await api.admin.setPagePermission(it.key, { grades: draft[it.key] })
          done += 1
        }
      } catch (e) {
        throw new Error(`${done}건 저장 후 멈췄어요. ${errorMessage(e)}`)
      }
      return done
    },
    onSuccess: (done) => { setDraft({}); toast.success(`권한 ${done}건을 저장했어요.`) },
    onError: (e) => toast.error(errorMessage(e)),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ['admin-page-permissions'] })
      qc.invalidateQueries({ queryKey: ['page-permissions'] })
    },
  })

  const row = (it: PagePermissionItem, isPage: boolean) => {
    const v = value(it)
    const dirty = !!draft[it.key] && !same(draft[it.key], it.grades)
    return (
      <TableRow key={it.key} className={cn(dirty && 'bg-warning/8', isPage && 'bg-muted/30')}>
        <TableCell className={cn(isPage ? 'font-semibold' : 'pl-9 text-muted-foreground')}>
          {it.label}
          {v.length === 0 && <span className="ml-2 text-xs font-normal text-destructive">아무도 못 써요</span>}
        </TableCell>
        {grades.map((g) => (
          <TableCell key={g} className="text-center">
            <Checkbox aria-label={`${it.label} · ${g}등급`} checked={v.includes(g)} onCheckedChange={(on) => toggle(it, g, on === true)} />
          </TableCell>
        ))}
        <TableCell className="text-right">
          <Button size="sm" variant="ghost" onClick={() => toggleRow(it)}>{v.length === grades.length ? '모두 끄기' : '모두 켜기'}</Button>
        </TableCell>
      </TableRow>
    )
  }

  return (
    <div>
      <PageHeader title="화면 권한" description="보안 등급마다 볼 수 있는 화면과 쓸 수 있는 기능을 정해요. 화면을 끄면 그 화면의 기능도 함께 막혀요.">
        <Button variant="outline" disabled={!changed.length || save.isPending} onClick={() => setDraft({})}><RotateCcw /> 되돌리기</Button>
        <Button disabled={!changed.length || save.isPending} onClick={() => save.mutate()}><Save /> {changed.length ? `${changed.length}건 저장` : '저장'}</Button>
      </PageHeader>
      <div className="px-8 pb-8">
        <QueryStatus query={q} className="mb-3" />
        {q.data && (
          <>
            <Tabs value={page} onValueChange={setPage} className="mb-3">
              <TabsList variant="line" className="flex-wrap">
                <TabsTrigger value={ALL}>전체</TabsTrigger>
                {pages.map((p) => <TabsTrigger key={p.page} value={p.page}>{p.label.replace(/ 보기$/, '')}</TabsTrigger>)}
              </TabsList>
            </Tabs>
            <div className="overflow-hidden rounded-xl border bg-card">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>화면 · 기능</TableHead>
                    {grades.map((g) => <TableHead key={g} className="w-20 text-center">{g}등급</TableHead>)}
                    <TableHead />
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {shown.map((p) => (
                    <Fragment key={p.page}>
                      {row(p, true)}
                      {items.filter((it) => it.page === p.page && it.key !== p.key).map((it) => row(it, false))}
                    </Fragment>
                  ))}
                </TableBody>
              </Table>
            </div>
          </>
        )}
      </div>
    </div>
  )
}
