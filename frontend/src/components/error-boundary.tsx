// 화면을 그리다 난 오류를 받는다. 받지 않으면 메뉴까지 사라진 빈 화면이 된다 (React 는 받는 곳이 없으면 전체를 지운다).
// 오류 내용은 React 가 브라우저 콘솔에도 남긴다.
import { Component, type ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { useT } from '@/lib/i18n'
import { errorMessage } from '@/lib/utils'

export class ErrorBoundary extends Component<{ children: ReactNode }, { error: unknown }> {
  state = { error: null }
  static getDerivedStateFromError = (error: unknown) => ({ error })
  render = () => (this.state.error ? <Broken error={this.state.error} /> : this.props.children)
}

function Broken({ error }: { error: unknown }) {
  const t = useT()
  return (
    <div role="alert" className="grid max-w-xl justify-items-start gap-3 p-8">
      <h1 className="text-lg font-bold">{t('이 화면을 여는 중에 문제가 생겼어요.')}</h1>
      <p className="text-sm text-muted-foreground">{t('다시 열어도 같으면 아래 내용을 관리자에게 알려 주세요.')}</p>
      <pre className="max-w-full rounded-lg bg-surface-2 px-3 py-2 text-xs whitespace-pre-wrap [overflow-wrap:anywhere]">{errorMessage(error)}</pre>
      <Button onClick={() => window.location.reload()}>{t('다시 열기')}</Button>
    </div>
  )
}
