// 관리자: 추천 템플릿. 사용자는 '새로 만들기 → 템플릿 고르기'에서 켠 템플릿만 본다.
// 편집 칸은 빌더 단계(프롬프트·모델·도구·서브에이전트·미들웨어)를 그대로 쓴다. 등록 안 된 도구를 쓰면 서버가 '준비 중'으로 표시한다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCatalog } from '@/api/hooks'
import type { AgentTemplate, Catalog, TemplateSaveRequest } from '@/api/types'
import { PageHeader, QueryStatus } from '@/components/layout'
import { KnowledgeStep, ModelStep, RoleStep, SafetyStep, STEPS, TeamStep, ToolsStep, type StepKey } from '@/features/agents/spec-steps'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Sheet, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Switch } from '@/components/ui/switch'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { cn, errorMessage, formatTime } from '@/lib/utils'

const blank = (catalog: Catalog): TemplateSaveRequest => ({
  name: '', description: null, example: null, enabled: false,
  spec: { name: '', system_prompt: '', model_id: catalog.default_model, tools: [], subagents: [], middleware: [] },
})
const toSave = ({ name, description, example, spec, enabled }: AgentTemplate): TemplateSaveRequest => ({ name, description, example, spec, enabled })

// 편집 탭: 소개(이름·예시·공개) + 빌더 단계 중 테스트·배포를 뺀 것
const TABS: { key: 'intro' | Exclude<StepKey, 'test'>; title: string }[] = [
  { key: 'intro', title: '소개' },
  ...STEPS.filter((s) => s.key !== 'test').map((s) => ({ key: s.key as Exclude<StepKey, 'test'>, title: s.title })),
]

function TemplateSheet({ id, initial, catalog, onClose }: { id: number | null; initial: TemplateSaveRequest; catalog: Catalog; onClose: () => void }) {
  const qc = useQueryClient()
  const [form, setForm] = useState(initial)
  const [tab, setTab] = useState<(typeof TABS)[number]['key']>('intro')
  const spec = form.spec
  const setSpec = (s: typeof spec) => setForm({ ...form, spec: s })
  const save = useMutation({
    mutationFn: () => {
      const b = { ...form, name: form.name.trim(), spec: { ...form.spec, name: form.name.trim() } }
      return id == null ? api.admin.createTemplate(b) : api.admin.updateTemplate(id, b)
    },
    onSuccess: (t) => {
      qc.invalidateQueries({ queryKey: ['templates'] })
      qc.invalidateQueries({ queryKey: ['admin-templates'] })
      toast.success(`'${t.name}' 템플릿을 저장했어요.`)
      onClose()
    },
    onError: (e) => toast.error(errorMessage(e)),
  })

  return (
    <Sheet open onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-3xl">
        <SheetHeader className="border-b">
          <SheetTitle>{id == null ? '새 템플릿' : '템플릿 편집'}</SheetTitle>
          <SheetDescription>직원이 이 템플릿을 고르면 아래 설정이 그대로 복사된 개인 초안이 만들어져요.</SheetDescription>
          <Tabs value={tab} onValueChange={(v) => setTab(v as typeof tab)} className="pt-2">
            <TabsList variant="line">
              {TABS.map((t) => <TabsTrigger key={t.key} value={t.key}>{t.title}</TabsTrigger>)}
            </TabsList>
          </Tabs>
        </SheetHeader>
        <div className="min-h-0 flex-1 overflow-y-auto p-5">
          {tab === 'intro' && (
            <div className="space-y-4">
              <div className="space-y-1.5">
                <Label>이름</Label>
                <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="예: 내규 질의응답" />
              </div>
              <div className="space-y-1.5">
                <Label>예시 요청 <span className="font-normal text-muted-foreground">(카드에 '이렇게 써 보세요'로 보여요)</span></Label>
                <Input value={form.example ?? ''} onChange={(e) => setForm({ ...form, example: e.target.value || null })} placeholder="예: 외화 대출 한도는 어떻게 정해져?" />
              </div>
              <label className="flex items-center gap-3 rounded-xl border p-4">
                <Switch checked={form.enabled} onCheckedChange={(on) => setForm({ ...form, enabled: on })} />
                <span className="text-sm"><b>직원에게 보이기</b><br /><span className="text-muted-foreground">끄면 목록에서 빠져요. 이미 이 템플릿으로 만든 에이전트는 그대로예요.</span></span>
              </label>
            </div>
          )}
          {tab === 'role' && <RoleStep spec={spec} onChange={setSpec} description={form.description} onDescription={(d) => setForm({ ...form, description: d })} />}
          {tab === 'model' && <ModelStep spec={spec} catalog={catalog} onChange={setSpec} />}
          {tab === 'tools' && <ToolsStep spec={spec} catalog={catalog} onChange={setSpec} />}
          {tab === 'knowledge' && <KnowledgeStep spec={spec} catalog={catalog} onChange={setSpec} />}
          {tab === 'team' && <TeamStep spec={spec} catalog={catalog} onChange={setSpec} />}
          {tab === 'safety' && <SafetyStep spec={spec} catalog={catalog} onChange={setSpec} />}
        </div>
        <SheetFooter className="flex-row justify-end border-t">
          <Button variant="outline" onClick={onClose}>닫기</Button>
          <Button disabled={!form.name.trim() || save.isPending} onClick={() => save.mutate()}>저장</Button>
        </SheetFooter>
      </SheetContent>
    </Sheet>
  )
}

export default function TemplatesAdminPage() {
  const qc = useQueryClient()
  const catalog = useCatalog().data
  const q = useQuery({ queryKey: ['admin-templates'], queryFn: api.admin.templates })
  const data = q.data ?? []
  const [editing, setEditing] = useState<{ id: number | null; initial: TemplateSaveRequest } | null>(null)

  const changed = () => { qc.invalidateQueries({ queryKey: ['admin-templates'] }); qc.invalidateQueries({ queryKey: ['templates'] }) }
  const toggle = useMutation({
    mutationFn: (t: AgentTemplate) => api.admin.updateTemplate(t.id, { ...toSave(t), enabled: !t.enabled }),
    onSuccess: changed,
    onError: (e) => toast.error(errorMessage(e)),
  })
  const remove = useMutation({
    mutationFn: (id: number) => api.admin.deleteTemplate(id),
    onSuccess: () => { changed(); toast.success('지웠어요.') },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const toolName = (id: string) => catalog?.tools.find((t) => t.id === id)?.display_name ?? id

  return (
    <div>
      <PageHeader title="추천 템플릿" description="직원이 '새로 만들기 → 템플릿 고르기'에서 보는 시작점이에요. 켠 템플릿만 보이고, 등록 안 된 도구를 쓰면 '준비 중'으로 막혀요.">
        <Button disabled={!catalog} onClick={() => catalog && setEditing({ id: null, initial: blank(catalog) })}><Plus /> 새 템플릿</Button>
      </PageHeader>
      <div className="px-8 pb-8">
        <QueryStatus query={q} className="mb-3" />
        <div className={cn('overflow-hidden rounded-xl border bg-card', !q.data && 'hidden')}>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>템플릿</TableHead><TableHead>도구</TableHead><TableHead>상태</TableHead><TableHead>고친 때</TableHead>
                <TableHead>보이기</TableHead><TableHead />
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.map((t) => (
                <TableRow key={t.id} className={t.enabled ? undefined : 'opacity-60'}>
                  <TableCell>
                    <div className="font-semibold">{t.name}</div>
                    <div className="max-w-80 text-xs whitespace-normal text-muted-foreground">{t.description}</div>
                  </TableCell>
                  <TableCell className="max-w-72 text-xs whitespace-normal text-muted-foreground">{t.spec.tools.map(toolName).join(', ') || '없음'}</TableCell>
                  <TableCell>{t.ready ? <Badge variant="outline">쓸 수 있음</Badge> : <Badge variant="secondary">준비 중</Badge>}</TableCell>
                  <TableCell className="text-xs text-muted-foreground">{formatTime(t.updated_at)}{t.updated_by && <div>{t.updated_by.name}</div>}</TableCell>
                  <TableCell><Switch checked={t.enabled} onCheckedChange={() => toggle.mutate(t)} /></TableCell>
                  <TableCell className="text-right whitespace-nowrap">
                    <Button size="sm" variant="outline" onClick={() => setEditing({ id: t.id, initial: toSave(t) })}>편집</Button>{' '}
                    <Button size="sm" variant="ghost" onClick={() => confirm(`'${t.name}' 템플릿을 지울까요? 이미 만든 에이전트는 그대로예요.`) && remove.mutate(t.id)}>지우기</Button>
                  </TableCell>
                </TableRow>
              ))}
              {q.isSuccess && !data.length && <TableRow><TableCell colSpan={6} className="py-8 text-center text-muted-foreground">아직 템플릿이 없어요.</TableCell></TableRow>}
            </TableBody>
          </Table>
        </div>
      </div>
      {editing && catalog && <TemplateSheet id={editing.id} initial={editing.initial} catalog={catalog} onClose={() => setEditing(null)} />}
    </div>
  )
}
