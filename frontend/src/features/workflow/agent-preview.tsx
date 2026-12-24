// 에이전트 칸 설정 안의 미리보기: 고정한 버전의 지시문 앞부분, 쓰는 도구, 서브에이전트 수. 전체 지시문은 창으로 편다.
import { useQuery } from '@tanstack/react-query'
import { ExternalLink } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import { api } from '@/api/client'
import { useCatalog } from '@/api/hooks'
import { QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { useT } from '@/lib/i18n'

export function AgentPreview({ agentId, versionNo, name, latestNo, onLatest }: {
  agentId: number; versionNo: number; name?: string
  latestNo?: number | null; onLatest: (versionNo: number) => void // 고정한 것보다 새 버전이 있으면 바꿀 수 있게
}) {
  const t = useT()
  const [open, setOpen] = useState(false)
  const catalog = useCatalog().data
  const q = useQuery({ queryKey: ['agent-version', agentId, versionNo], queryFn: () => api.agents.version(agentId, versionNo), retry: false })
  const d = q.data
  const chips = d && [
    ...d.tools.map((id) => catalog?.tools.find((x) => x.id === id)?.display_name ?? id),
    ...(d.subagents ? [t('서브에이전트 {n}', { n: d.subagents })] : []),
    ...(d.knowledge ? [t('지식 문서 {n}', { n: d.knowledge })] : []),
  ]
  return (
    <div className="space-y-2 rounded-lg border bg-background p-3">
      <div className="text-xs font-medium">{t('이 에이전트가 하는 일')}</div>
      <QueryStatus query={q} />
      {d && chips && (
        <>
          <p className="line-clamp-4 text-xs whitespace-pre-wrap text-muted-foreground">{d.system_prompt || d.description || t('적은 지시문이 없어요.')}</p>
          {chips.length > 0 && <div className="flex flex-wrap gap-1">{chips.map((c) => <span key={c} className="rounded-md bg-muted px-1.5 py-0.5 text-[11px]">{c}</span>)}</div>}
          <div className="flex flex-wrap gap-1.5">
            {d.system_prompt && <Button size="sm" variant="outline" onClick={() => setOpen(true)}>{t('전체 지시문')}</Button>}
            {d.can_edit && <Button size="sm" variant="outline" asChild><Link to={`/agents/${agentId}`} target="_blank"><ExternalLink /> {t('고치러 가기')}</Link></Button>}
          </div>
          {!!latestNo && latestNo > versionNo && (
            <p className="flex items-center gap-2 text-xs text-muted-foreground">
              <span className="flex-1">{t('지금은 v{v}로 고정돼 있어요. 새 버전 v{n}이 있어요.', { v: versionNo, n: latestNo })}</span>
              <Button size="sm" variant="ghost" onClick={() => onLatest(latestNo)}>{t('바꾸기')}</Button>
            </p>
          )}
          <Dialog open={open} onOpenChange={setOpen}>
            <DialogContent className="flex max-h-[80vh] flex-col sm:max-w-2xl">
              <DialogHeader>
                <DialogTitle>{t('{name} 지시문', { name: name ?? t('에이전트') })}</DialogTitle>
                <DialogDescription>v{versionNo}</DialogDescription>
              </DialogHeader>
              <pre className="min-h-0 overflow-y-auto rounded-lg bg-surface-2 p-3 font-sans text-[13px] leading-relaxed whitespace-pre-wrap">{d.system_prompt}</pre>
            </DialogContent>
          </Dialog>
        </>
      )}
    </div>
  )
}
