// 템플릿 미리 써 보기: 내 에이전트로 복사하기 전에 그 템플릿 그대로 한 번 물어본다.
// POST /api/templates/:id/preview { message } → { thread_id }, 진행은 빌더 시험 대화처럼 /threads/:id/events 로 받는다.
// 서버는 보낼 때마다 새 스레드로 돌리므로 앞 질문을 기억하지 않는다. 쓴 기록은 대화 목록에 남지 않는다.
import { ArrowRight } from 'lucide-react'
import { Link } from 'react-router'
import type { AgentTemplate } from '@/api/types'
import { userApi } from '@/api/user-extra'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { ChatPanel } from '@/features/chat/chat-panel'
import { startHref } from '@/features/templates/template'
import { KoreanOnly, useT } from '@/lib/i18n'

export function TemplatePreviewDialog({ template, canStart, onClose }: { template: AgentTemplate | null; canStart: boolean; onClose: () => void }) {
  const t = useT()
  return (
    <Dialog open={!!template} onOpenChange={(open) => { if (!open) onClose() }}>
      <DialogContent className="flex h-[min(720px,90vh)] flex-col gap-0 p-0 sm:max-w-3xl">
        {template && <>
          <DialogHeader className="border-b px-6 pt-5 pb-4">
            <DialogTitle>{t('{name} 미리 써 보기', { name: template.name })}</DialogTitle>
            <DialogDescription>{t('보낼 때마다 새로 시작해서 앞 질문은 기억하지 않아요. 여기서 쓴 내용은 대화 목록에 남지 않아요.')}</DialogDescription>
          </DialogHeader>
          <div className="min-h-0 flex-1">
            <KoreanOnly>
              <ChatPanel key={template.id} agentName={template.name} placeholder={template.example || undefined}
                send={(text) => userApi.templates.preview(template.id, text)} />
            </KoreanOnly>
          </div>
          {canStart && (
            <div className="flex justify-end border-t px-6 py-3">
              <Button asChild><Link to={startHref(template.id)}>{t('이 템플릿으로 시작')} <ArrowRight /></Link></Button>
            </div>
          )}
        </>}
      </DialogContent>
    </Dialog>
  )
}
