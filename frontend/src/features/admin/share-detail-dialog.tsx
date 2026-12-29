// 공유 요청의 제출본 보기 (GET /api/share-requests/:id): 결정하기 전에 에이전트는 지시문·도구·지식 문서·서브에이전트를, 워크플로는 단계와 쓰는 에이전트를 확인한다.
// 도구 효과와 문서 등급은 '검토할 때 보는 것' 항목을 바로 볼 수 있게 옆에 적는다.
import { useQuery } from '@tanstack/react-query'
import { TriangleAlert } from 'lucide-react'
import type { ReactNode } from 'react'
import { api } from '@/api/client'
import { useCatalog } from '@/api/hooks'
import type { ShareRequest, WorkflowGraph } from '@/api/types'
import { QueryStatus } from '@/components/layout'
import { Badge } from '@/components/ui/badge'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { useWorkflowNames } from '@/features/workflow/names'
import type { FlowNode } from '@/features/workflow/nodes'
import { StepList } from '@/features/workflow/step-list'
import { useT } from '@/lib/i18n'
import { EFFECT, SCOPE } from '@/lib/utils'


function Row({ title, empty, children }: { title: string; empty?: string; children?: ReactNode }) {
  return (
    <section className="grid gap-1.5">
      <h3 className="text-xs text-muted-foreground">{title}</h3>
      {empty ? <p className="text-sm text-muted-foreground">{empty}</p> : children}
    </section>
  )
}

function WorkflowSteps({ graph }: { graph: WorkflowGraph }) {
  const { captionOf } = useWorkflowNames()
  const captions = Object.fromEntries(graph.nodes.map((n) => [n.id, captionOf(n as FlowNode)]))
  return <div className="rounded-lg bg-surface-2 p-3"><StepList graph={graph} captions={captions} selectedId={null} status={{}} onSelect={() => undefined} /></div>
}

export function ShareDetailDialog({ request, onClose }: { request: ShareRequest; onClose: () => void }) {
  const t = useT()
  const q = useQuery({ queryKey: ['share-requests', 'detail', request.id], queryFn: () => api.admin.shareRequest(request.id) })
  const catalog = useCatalog().data
  const d = q.data
  const spec = d?.submitted_spec
  const tools = spec?.tools ?? []
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{request.name}{d?.version_no != null && <span className="ml-2 text-sm font-normal text-muted-foreground">v{d.version_no}</span>}</DialogTitle>
          <DialogDescription>{d?.description || t('{scope} 공유로 제출한 내용이에요.', { scope: t(SCOPE[request.requested_scope]) })}</DialogDescription>
        </DialogHeader>
        <QueryStatus query={q} />
        {d && !spec && !d.submitted_graph && <p className="text-sm text-muted-foreground">{t('제출한 버전을 찾을 수 없어요.')}</p>}
        {d?.submitted_graph && (
          <div className="grid gap-5">
            <Row title={t('쓰는 에이전트')} empty={d.agents?.length ? undefined : t('쓰는 에이전트가 없어요.')}>
              <ul className="divide-y rounded-lg border text-sm">
                {d.agents?.map((a) => (
                  <li key={a.id} className="flex items-center gap-2 px-3 py-2">
                    <span className="min-w-0 flex-1 truncate">{a.name ?? t('에이전트 #{id}', { id: a.id })}</span>
                    {a[request.requested_scope] ? <Badge variant="outline">{t('{scope} 공유됨', { scope: t(SCOPE[a.company ? 'company' : 'dept']) })}</Badge>
                      : <Badge variant="destructive">{t('이 범위에 공유되지 않음')}</Badge>}
                  </li>
                ))}
              </ul>
            </Row>
            <Row title={t('단계')}><WorkflowSteps graph={d.submitted_graph} /></Row>
          </div>
        )}
        {d && spec && (
          <div className="grid gap-5">
            {!!d.safeguard?.flagged.length && (
              <p className="flex items-start gap-2 rounded-lg bg-warning/10 px-3 py-2 text-[13px] text-warning">
                <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />{t('지시문에 모델을 속이려는 것으로 의심되는 문장이 있어요. 아래 지시문을 꼭 읽어 보세요.')}
              </p>
            )}
            {(!d.safeguard || d.safeguard.unchecked > 0) && ( // 검사 모델이 꺼져 있거나 답하지 않았다. 게시는 막지 않으므로 결정하는 사람에게 알린다
              <p className="flex items-start gap-2 rounded-lg bg-warning/10 px-3 py-2 text-[13px] text-warning">
                <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />{t('이 버전은 지시문 자동 검사를 다 하지 못했어요. 아래 지시문을 직접 읽고 결정해 주세요.')}
              </p>
            )}
            <Row title={t('시스템 프롬프트')} empty={spec.system_prompt ? undefined : t('적은 내용이 없어요.')}>
              <pre className="max-h-72 overflow-y-auto rounded-lg bg-surface-2 p-3 font-sans text-[13px] leading-relaxed whitespace-pre-wrap">{spec.system_prompt}</pre>
            </Row>
            <Row title={t('모델')}><p className="text-sm">{catalog?.models.find((m) => m.id === (spec.model_id ?? catalog.default_model))?.label ?? spec.model_id ?? t('기본 모델')}</p></Row>
            <Row title={t('도구 {n}개', { n: tools.length })} empty={tools.length ? undefined : t('쓰는 도구가 없어요.')}>
              <ul className="divide-y rounded-lg border text-sm">
                {tools.map((id) => {
                  const tool = catalog?.tools.find((x) => x.id === id)
                  return (
                    <li key={id} className="flex items-center gap-2 px-3 py-2">
                      <span className="min-w-0 flex-1 truncate">{tool?.display_name ?? id}</span>
                      {tool ? <Badge variant={tool.effect === 'read' ? 'outline' : 'secondary'}>{t(EFFECT[tool.effect])}</Badge> : catalog && <Badge variant="destructive">{t('지금 없는 도구')}</Badge>}
                    </li>
                  )
                })}
              </ul>
            </Row>
            <Row title={t('지식 문서')} empty={d.knowledge?.length || d.missing_knowledge ? undefined : t('고른 문서가 없어요. 쓰는 사람이 볼 수 있는 전체 문서에서 찾아요.')}>
              <ul className="divide-y rounded-lg border text-sm">
                {d.knowledge?.map((doc) => (
                  <li key={doc.id} className="flex items-center gap-2 px-3 py-2">
                    <span className="min-w-0 flex-1 truncate">{doc.title}</span>
                    <Badge variant="outline">{t(SCOPE[doc.scope])}</Badge>{doc.scope !== 'personal' && <Badge variant="secondary">{t('{n}등급', { n: doc.security_grade })}</Badge>}
                  </li>
                ))}
                {!!d.missing_knowledge && <li className="px-3 py-2 text-warning">{t('지워진 문서 {n}개', { n: d.missing_knowledge })}</li>}
              </ul>
            </Row>
            <Row title={t('서브에이전트')} empty={spec.subagents?.length ? undefined : t('쓰는 서브에이전트가 없어요.')}>
              <ul className="divide-y rounded-lg border text-sm">
                {spec.subagents?.map((s, i) => {
                  const name = typeof s === 'string' ? s : s.name
                  return (
                    <li key={`${name}-${i}`} className="px-3 py-2">
                      <b className="font-semibold">{catalog?.subagents.find((x) => x.id === name)?.label ?? name ?? '—'}</b>
                      {typeof s !== 'string' && s.system_prompt && <details className="mt-1 text-xs"><summary className="cursor-pointer text-muted-foreground">{t('시스템 프롬프트')}</summary><pre className="mt-1 rounded-md bg-surface-2 p-2 font-sans whitespace-pre-wrap">{s.system_prompt}</pre></details>}
                    </li>
                  )
                })}
              </ul>
            </Row>
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}
