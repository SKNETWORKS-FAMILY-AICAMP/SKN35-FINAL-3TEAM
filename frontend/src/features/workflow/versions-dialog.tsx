// 버전 기록: 게시한 버전마다 메모·시각·사람을 보이고, 지난 버전을 초안으로 불러온다 (게시는 따로 한다).
import { RotateCcw } from 'lucide-react'
import type { WorkflowReleaseSummary } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { StatusPill } from '@/features/agents/agent-tile'
import { useT } from '@/lib/i18n'
import { formatTime } from '@/lib/utils'

export function VersionsDialog({ releases, editable, loading, onLoad, onClose }: {
  releases: WorkflowReleaseSummary[]; editable: boolean; loading: boolean; onLoad: (releaseNo: number) => void; onClose: () => void
}) {
  const t = useT()
  const latest = releases[0]?.release_no ?? 0
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="flex max-h-[80vh] flex-col sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{t('버전 기록')}</DialogTitle>
          <DialogDescription>{latest ? t('불러와도 바로 게시되지 않아요. 확인하고 직접 게시하면 v{n}이 돼요.', { n: latest + 1 }) : t('아직 게시한 버전이 없어요.')}</DialogDescription>
        </DialogHeader>
        <ul className="min-h-0 space-y-2 overflow-y-auto">
          {releases.map((r) => (
            <li key={r.release_no} className="flex items-center gap-3 rounded-xl border bg-background px-3 py-2.5">
              <b className="w-9 shrink-0 text-[15px]">v{r.release_no}</b>
              <span className="grid min-w-0 flex-1">
                <span className="truncate text-sm">{r.note || t('메모 없음')}</span>
                <span className="text-xs text-muted-foreground">{[formatTime(r.published_at), r.published_by?.name].filter(Boolean).join(' · ')}</span>
              </span>
              {r.release_no === latest && <StatusPill tone="success">{t('지금 게시본')}</StatusPill>}
              {editable && <Button size="sm" variant="outline" disabled={loading} onClick={() => onLoad(r.release_no)}><RotateCcw /> {t('초안으로 불러오기')}</Button>}
            </li>
          ))}
        </ul>
        {editable && latest > 0 && <p className="rounded-lg bg-warning/12 px-3 py-2 text-xs text-warning">{t('저장 안 한 변경이 있으면 먼저 물어봐요. 불러온 뒤에도 실행 취소로 되돌릴 수 있어요.')}</p>}
      </DialogContent>
    </Dialog>
  )
}
