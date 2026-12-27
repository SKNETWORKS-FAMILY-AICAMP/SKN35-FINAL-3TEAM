import { Download, FileText } from 'lucide-react'
import { Link } from 'react-router'
import { documentsApi } from '@/api/documents'
import type { MadeDocument } from '@/api/types'
import { useT } from '@/lib/i18n'

// 도구가 만든 문서 카드 (채팅 답 아래, 워크플로 자동 실행 결과): 서버 내려받기(권한 검사·내려받기 기록)를 그대로 쓴다. 같은 문서는 문서함에도 있다
export function DocumentCard({ doc }: { doc: MadeDocument }) {
  const t = useT()
  const file = !!doc.file_name || doc.kind === 'file'
  const name = doc.file_name ?? doc.title
  const ext = name.includes('.') ? name.split('.').pop()?.toUpperCase() : undefined
  const link = 'inline-flex h-7 shrink-0 items-center gap-1 rounded-md border bg-background px-2 text-xs font-medium whitespace-nowrap hover:bg-surface-2'
  return (
    <div className="flex w-full max-w-md flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border bg-card px-3 py-2.5 shadow-xs">
      <FileText className="size-5 shrink-0 text-muted-foreground" />
      <div className="grid min-w-24 flex-1">
        <span className="truncate text-sm font-semibold" title={doc.title}>{doc.title}</span>
        <Link to="/documents" className="w-fit text-[11px] whitespace-nowrap text-muted-foreground hover:text-foreground">{t('문서함에 저장됨')}</Link>
      </div>
      <span className="ml-auto flex gap-2">
      {file ? (
        <a className={link} href={documentsApi.library.downloadUrl(doc.document_id, 'pdf')} download><Download className="size-3.5" /> {ext ?? t('받기')}</a>
      ) : (['pdf', 'docx'] as const).map((format) => (
        <a key={format} className={link} href={documentsApi.library.downloadUrl(doc.document_id, format)} download>
          <Download className="size-3.5" /> {format.toUpperCase()}
        </a>
      ))}
      </span>
    </div>
  )
}
