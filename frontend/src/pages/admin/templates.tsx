// 관리자: 추천 템플릿. 사용자는 '새로 만들기 → 템플릿 고르기'에서 켠 템플릿만 본다.
// 편집 칸은 빌더 단계(프롬프트·모델·도구·서브에이전트·미들웨어)를 그대로 쓴다. 등록 안 된 도구를 쓰면 서버가 '준비 중'으로 표시한다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { LayoutTemplate, Plus } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCatalog } from '@/api/hooks'
import type { AgentTemplate, Catalog, TemplateSaveRequest } from '@/api/types'
import { PageHeader, QueryStatus } from '@/components/layout'
import { KnowledgeStep, ModelStep, RoleStep, SafetyStep, STEPS, TeamStep, ToolsStep, type StepKey } from '@/features/agents/spec-steps'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Sheet, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Switch } from '@/components/ui/switch'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useT } from '@/lib/i18n'
import { cn, errorMessage, formatTime } from '@/lib/utils'
import { useConfirm } from '@/components/confirm-dialog'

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
  const t = useT()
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
    onSuccess: (saved) => {
      qc.invalidateQueries({ queryKey: ['templates'] })
      qc.invalidateQueries({ queryKey: ['admin-templates'] })
      toast.success(t("'{name}' 템플릿을 저장했어요.", { name: saved.name }))
      onClose()
    },
    onError: (e) => toast.error(errorMessage(e)),
  })

  return (
    <Sheet open onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-3xl">
        <SheetHeader className="border-b">
          <SheetTitle>{id == null ? t('새 템플릿') : t('템플릿 편집')}</SheetTitle>
          <SheetDescription>{t('직원이 이 템플릿을 고르면 아래 설정이 그대로 복사된 개인 초안이 만들어져요.')}</SheetDescription>
          <Tabs value={tab} onValueChange={(v) => setTab(v as typeof tab)} className="pt-2">
            <TabsList variant="line">
              {TABS.map((tb) => <TabsTrigger key={tb.key} value={tb.key}>{t(tb.title)}</TabsTrigger>)}
            </TabsList>
          </Tabs>
        </SheetHeader>
        <div className="min-h-0 flex-1 overflow-y-auto p-5">
          {tab === 'intro' && (
            <div className="space-y-4">
              <div className="space-y-1.5">
                <Label>{t('이름')}</Label>
                <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder={t('예: 내규 질의응답')} />
              </div>
              <div className="space-y-1.5">
                <Label>{t('예시 요청')} <span className="font-normal text-muted-foreground">{t("(카드에 '이렇게 써 보세요'로 보여요)")}</span></Label>
                <Input value={form.example ?? ''} onChange={(e) => setForm({ ...form, example: e.target.value || null })} placeholder={t('예: 외화 대출 한도는 어떻게 정해져?')} />
              </div>
              <label className="flex items-center gap-3 rounded-xl border p-4">
                <Switch checked={form.enabled} onCheckedChange={(on) => setForm({ ...form, enabled: on })} />
                <span className="text-sm"><b>{t('직원에게 보이기')}</b><br /><span className="text-muted-foreground">{t('끄면 목록에서 빠져요. 이미 이 템플릿으로 만든 에이전트는 그대로예요.')}</span></span>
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
          <Button variant="outline" onClick={onClose}>{t('닫기')}</Button>
          <Button disabled={!form.name.trim() || save.isPending} onClick={() => save.mutate()}>{t('저장')}</Button>
        </SheetFooter>
      </SheetContent>
    </Sheet>
  )
}

export default function TemplatesAdminPage() {
  const [ask, askDialog] = useConfirm()
  const t = useT()
  const qc = useQueryClient()
  const catalog = useCatalog().data
  const q = useQuery({ queryKey: ['admin-templates'], queryFn: api.admin.templates })
  const data = q.data ?? []
  const [editing, setEditing] = useState<{ id: number | null; initial: TemplateSaveRequest } | null>(null)

  const changed = () => { qc.invalidateQueries({ queryKey: ['admin-templates'] }); qc.invalidateQueries({ queryKey: ['templates'] }) }
  const toggle = useMutation({
    mutationFn: (tpl: AgentTemplate) => api.admin.updateTemplate(tpl.id, { ...toSave(tpl), enabled: !tpl.enabled }),
    onSuccess: changed,
    onError: (e) => toast.error(errorMessage(e)),
  })
  const remove = useMutation({
    mutationFn: (id: number) => api.admin.deleteTemplate(id),
    onSuccess: () => { changed(); toast.success(t('지웠어요.')) },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const toolName = (id: string) => catalog?.tools.find((x) => x.id === id)?.display_name ?? id

  const shown = data.filter((x) => x.enabled)

  return (
    <div className="pb-10">
      <PageHeader title={t('추천 템플릿')} description={t("직원이 '새로 만들기 → 템플릿 고르기'에서 보는 시작점이에요. 켠 템플릿만 보이고, 등록 안 된 도구를 쓰면 '준비 중'으로 막혀요.")}>
        <Button disabled={!catalog} onClick={() => catalog && setEditing({ id: null, initial: blank(catalog) })}><Plus /> {t('템플릿 등록')}</Button>
      </PageHeader>
      <div className="grid gap-4 px-8 xl:grid-cols-[minmax(0,1fr)_340px]">
        <div className="min-w-0">
          <QueryStatus query={q} className="mb-3" />
          <div className={cn('overflow-hidden rounded-xl border bg-card', !q.data && 'hidden')}>
            <Table>
              <TableHeader className="bg-surface-2 [&_th]:h-10 [&_th]:text-xs [&_th]:font-normal [&_th]:text-muted-foreground">
                <TableRow>
                  <TableHead className="pl-4">{t('템플릿')}</TableHead><TableHead>{t('도구')}</TableHead><TableHead>{t('상태')}</TableHead><TableHead>{t('고친 때')}</TableHead>
                  <TableHead>{t('보이기')}</TableHead><TableHead />
                </TableRow>
              </TableHeader>
              <TableBody>
                {data.map((tpl) => (
                  <TableRow key={tpl.id} className={cn('[&_td]:py-3', !tpl.enabled && 'opacity-60')}>
                    <TableCell className="min-w-60 pl-4 whitespace-normal">
                      <div className="flex items-center gap-3">
                        <TemplateIcon id={tpl.id} />
                        <div className="min-w-0">
                          <div className="line-clamp-1 text-sm font-semibold break-all" title={tpl.name}>{tpl.name}</div>
                          {tpl.description && <div className="line-clamp-2 text-xs text-muted-foreground" title={tpl.description}>{tpl.description}</div>}
                        </div>
                      </div>
                    </TableCell>
                    <TableCell className="max-w-64 min-w-40 whitespace-normal">
                      <div className="flex flex-wrap gap-1">
                        {tpl.spec.tools.length ? tpl.spec.tools.slice(0, 3).map((id) => <span key={id} className="rounded-full border bg-surface-2 px-2 py-0.5 text-xs">{toolName(id)}</span>) : <span className="text-xs text-muted-foreground">{t('없음')}</span>}
                        {tpl.spec.tools.length > 3 && <span className="px-1 text-xs text-muted-foreground">+{tpl.spec.tools.length - 3}</span>}
                      </div>
                    </TableCell>
                    <TableCell>
                      <span className={cn('inline-flex h-6 items-center gap-1.5 rounded-full px-2.5 text-xs font-medium', tpl.ready ? 'bg-success/10 text-success' : 'bg-warning/10 text-warning')}>
                        <i aria-hidden className="size-1.5 rounded-full bg-current" />{tpl.ready ? t('쓸 수 있음') : t('준비 중 · {reason}', { reason: tpl.ready_reasons?.join(' / ') || t('필요한 모델이나 도구를 사용할 수 없어요.') })}
                      </span>
                    </TableCell>
                    <TableCell className="text-xs text-muted-foreground">{formatTime(tpl.updated_at)}{tpl.updated_by && <div>{tpl.updated_by.name}</div>}</TableCell>
                    <TableCell><Switch aria-label={t('{name} 직원에게 보이기', { name: tpl.name })} checked={tpl.enabled} onCheckedChange={() => toggle.mutate(tpl)} /></TableCell>
                    <TableCell className="pr-4 text-right whitespace-nowrap">
                      <Button size="sm" variant="outline" onClick={() => setEditing({ id: tpl.id, initial: toSave(tpl) })}>{t('편집')}</Button>{' '}
                      <Button size="sm" variant="ghost" onClick={async () => { if (await ask({ title: t("'{name}' 템플릿을 지울까요? 이미 만든 에이전트는 그대로예요.", { name: tpl.name }) })) remove.mutate(tpl.id) }}>{t('지우기')}</Button>
                    </TableCell>
                  </TableRow>
                ))}
                {q.isSuccess && !data.length && <TableRow><TableCell colSpan={6} className="py-10 text-center text-muted-foreground">{t('아직 템플릿이 없어요.')}</TableCell></TableRow>}
              </TableBody>
            </Table>
          </div>
        </div>

        <aside className="self-start rounded-xl border bg-card p-5">
          <h2 className="text-base font-bold">{t('사용자에게 이렇게 보여요')}</h2>
          {q.isSuccess && !shown.length && <p className="mt-3 text-sm text-muted-foreground">{t('켠 템플릿이 없어서 직원 화면에 보일 템플릿이 없어요.')}</p>}
          <div className="mt-3 grid grid-cols-2 gap-2">
            {shown.map((tpl) => (
            <div key={tpl.id} title={tpl.ready ? undefined : tpl.ready_reasons?.join(' / ')} className={cn('grid gap-2 rounded-[10px] bg-surface-2 p-3', !tpl.ready && 'opacity-60')}>
                <TemplateIcon id={tpl.id} small />
                <span className="truncate text-[13px] font-medium">{tpl.name}</span>
                {!tpl.ready && <span className="text-[11px] text-warning">{tpl.ready_reasons?.join(' / ') || t('필요한 모델이나 도구를 사용할 수 없어요.')}</span>}
              </div>
            ))}
          </div>
          <p className="mt-3 text-xs leading-relaxed text-muted-foreground">{t('끈 템플릿은 직원 목록에서 빠지고, 준비 중인 템플릿은 고를 수 없어요.')}</p>
        </aside>
      </div>
      {askDialog}
      {editing && catalog && <TemplateSheet id={editing.id} initial={editing.initial} catalog={catalog} onClose={() => setEditing(null)} />}
    </div>
  )
}

const TILES = ['bg-tile-violet', 'bg-tile-green', 'bg-tile-orange', 'bg-tile-pink', 'bg-tile-blue', 'bg-tile-cyan']

function TemplateIcon({ id, small }: { id: number; small?: boolean }) {
  return (
    <span aria-hidden className={cn('grid shrink-0 place-items-center text-white', TILES[id % TILES.length], small ? 'size-6 rounded-md' : 'size-8 rounded-lg')}>
      <LayoutTemplate className={small ? 'size-3.5' : 'size-4'} />
    </span>
  )
}
