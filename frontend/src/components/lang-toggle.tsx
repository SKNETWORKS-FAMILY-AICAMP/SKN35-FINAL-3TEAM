// 한/영 전환 단추. 누르면 다른 언어로 바뀐다 (lib/i18n.ts). 왼쪽 메뉴 아래(테마 단추 옆)와 로그인 화면 오른쪽 위에 있다.
import { Languages } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { setLang, useChosenLang as useLang, useT } from '@/lib/i18n'
import { cn } from '@/lib/utils'

// 메뉴용: 아이콘 크기 단추에 바꿀 언어(EN / 한)를 적는다
export function LangButton() {
  const lang = useLang()
  const t = useT()
  const label = lang === 'ko' ? t('영어로 보기') : t('한국어로 보기')
  return (
    <Button variant="ghost" size="icon-sm" onClick={() => setLang(lang === 'ko' ? 'en' : 'ko')} title={label} aria-label={label} className="text-xs font-semibold">
      {lang === 'ko' ? 'EN' : '한'}
    </Button>
  )
}

// 로그인 화면용: 어두운 배경 위 '한국어 | English' 고르기
export function LangSwitch({ className }: { className?: string }) {
  const lang = useLang()
  const t = useT()
  return (
    <div role="group" aria-label={t('언어')} className={cn('flex items-center gap-1 rounded-full border border-white/15 bg-white/5 p-1 text-xs backdrop-blur', className)}>
      <Languages aria-hidden className="ml-1.5 size-3.5 text-white/55" />
      {(['ko', 'en'] as const).map((code) => (
        <button key={code} type="button" aria-pressed={lang === code} onClick={() => setLang(code)}
          className={cn('min-h-8 rounded-full px-3', lang === code ? 'bg-white/15 font-semibold text-white' : 'text-white/60 hover:text-white')}>
          {code === 'ko' ? '한국어' : 'English'}
        </button>
      ))}
    </div>
  )
}
