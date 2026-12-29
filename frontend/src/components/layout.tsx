// 화면 공통 조각: 페이지 머리말, 카드(Panel), 불러오는 중·실패 표시. 앱 틀(메뉴·경로 줄)은 shell.tsx.
import type { ComponentProps, ReactNode } from 'react'
import { Link } from 'react-router'
import { Button } from '@/components/ui/button'
import { useT } from '@/lib/i18n'
import { cn, errorMessage } from '@/lib/utils'

export function PageHeader({ title, description, children }: { title: ReactNode; description?: ReactNode; children?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-4 px-8 pt-7 pb-5">
      <div className="min-w-0 flex-1 basis-64">
        <h1 className="truncate text-[22px] leading-tight font-bold tracking-tight">{title}</h1>
        {description && <div className="mt-1.5 max-w-3xl text-[13px] text-muted-foreground">{description}</div>}
      </div>
      {children && <div className="flex flex-wrap items-center gap-2">{children}</div>}
    </div>
  )
}

export function Panel({ className, ...props }: ComponentProps<'section'>) {
  return <section className={cn('rounded-xl border bg-card p-5', className)} {...props} />
}

// 상세 화면 불러오기 실패 (없는 주소·권한 없음·서버 오류): 서버가 준 이유, 다시 시도, 돌아갈 곳
export function LoadError({ message, back, onRetry }: { message: string; back: string; onRetry?: () => unknown }) {
  const t = useT()
  return (
    <div className="p-8">
      <div className="flex flex-wrap items-center gap-3 rounded-lg bg-destructive/10 px-4 py-3 text-sm text-destructive">
        <span className="flex-1">{message}</span>
        {onRetry && <Button size="sm" variant="outline" onClick={() => onRetry()}>{t('다시 시도')}</Button>}
        <Button size="sm" variant="outline" asChild><Link to={back}>{t('목록으로')}</Link></Button>
      </div>
    </div>
  )
}

const Bar = ({ className }: { className?: string }) => <span className={cn('block h-3.5 animate-pulse rounded-md bg-muted', className)} />

// 불러오는 동안 뼈대(카드·표 줄·화면), 실패하면 이유와 다시 시도. 둘 다 아니면 아무것도 안 그린다.
type QueryLike = { isPending: boolean; isError: boolean; error: unknown; refetch: () => unknown }

export function QueryStatus({ query, kind = 'rows', className }: { query: QueryLike; kind?: 'cards' | 'rows' | 'page'; className?: string }) {
  const t = useT()
  if (query.isError) {
    return (
      <div className={cn('flex flex-wrap items-center gap-3 rounded-lg bg-destructive/10 px-4 py-3 text-sm text-destructive', className)}>
        <span className="flex-1">{t('불러오지 못했어요.')} {errorMessage(query.error)}</span>
        <Button size="sm" variant="outline" onClick={() => query.refetch()}>{t('다시 시도')}</Button>
      </div>
    )
  }
  if (!query.isPending) return null
  if (kind === 'cards') {
    return (
      <div aria-busy className={cn('grid grid-cols-[repeat(auto-fill,minmax(280px,1fr))] gap-3', className)}>
        {[0, 1, 2].map((i) => (
          <div key={i} className="grid gap-3 rounded-xl border bg-card p-4"><Bar className="w-1/2" /><Bar /><Bar className="w-3/4" /><Bar className="mt-3 h-9" /></div>
        ))}
      </div>
    )
  }
  if (kind === 'page') {
    return (
      <div aria-busy className={cn('grid gap-4 p-8', className)}>
        <Bar className="h-8 w-64" /><Bar className="h-12" /><Bar className="h-64" />
      </div>
    )
  }
  return (
    <div aria-busy className={cn('grid gap-3 rounded-xl border bg-card p-4', className)}>
      {[0, 1, 2, 3, 4].map((i) => <Bar key={i} className={i % 2 ? 'w-5/6' : undefined} />)}
    </div>
  )
}
