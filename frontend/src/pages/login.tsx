// 로그인 화면 (디자인 캔버스 '시안 7 · 분할 로그인' 기준): 왼쪽 흰 폼, 오른쪽 Argus 그림(features/login/argus-art.tsx).
// 소개 페이지(pages/landing.tsx)에서 '로그인'을 누르면 화면 전체에 뜬다. 직원·관리자 모두 여기로 들어오고, 관리자면 관리자 콘솔로 간다.
// '관리자' 탭은 POST /api/auth/admin/login (관리자·관리자 화면 권한이 있는 사람만 통과), '직원' 탭은 POST /api/auth/login.
// '비밀번호를 잊었나요?' 는 관리자에게 받은 재설정 코드로 새 비밀번호를 정한다 (POST /api/auth/password-reset).
// 화면은 라이트·다크 모드와 상관없이 늘 같은 색이다. 그림은 넓은 화면(lg 이상)에서만 보인다.
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, Eye, EyeOff, KeyRound, ShieldCheck, Ticket, UserRound, X } from 'lucide-react'
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import { authExtra } from '@/api/admin-extra'
import { api } from '@/api/client'
import { LangSwitch } from '@/components/lang-toggle'
import { ArgusArt } from '@/features/login/argus-art'
import { useT } from '@/lib/i18n'
import { cn, errorMessage } from '@/lib/utils'

const field = 'flex h-[54px] items-center gap-2.5 rounded-full border border-[#dfe2ec] bg-white px-5 text-[#14162b] transition-[border-color,box-shadow] focus-within:border-[#8f7dff] focus-within:ring-4 focus-within:ring-[#8f7dff]/16'
const input = 'min-w-0 flex-1 bg-transparent text-[15px] outline-none placeholder:text-[#9a9db0]'
const icon = 'size-[19px] shrink-0 text-[#9a9db0]'
const peek = '-mr-3 grid size-11 shrink-0 place-items-center text-[#9a9db0] hover:text-[#14162b]'
const label = 'mb-1.5 ml-1 block text-[13px] font-medium text-[#3a4060]'
const textLink = 'py-1.5 text-[13px] text-[#5b5fa8] hover:text-[#2a1a9a]'
const darkButton = 'mt-1.5 h-14 w-full rounded-full bg-gradient-to-b from-[#2a2c3d] to-[#101120] text-base font-semibold text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.18),0_14px_30px_rgba(16,17,32,0.28)] hover:brightness-125 disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:brightness-100'
const MIN_PASSWORD = 12 // 서버 ResetIn.password min_length

function PeekButton({ show, onToggle }: { show: boolean; onToggle: () => void }) {
  const t = useT()
  return (
    <button type="button" onClick={onToggle} aria-label={show ? t('비밀번호 숨기기') : t('비밀번호 보기')} className={peek}>
      {show ? <EyeOff className="size-[19px]" /> : <Eye className="size-[19px]" />}
    </button>
  )
}

// 관리자에게 받은 재설정 코드 + 새 비밀번호. 성공하면 그 사람의 로그인 세션은 모두 끊긴다.
function ResetForm({ onDone }: { onDone: () => void }) {
  const [token, setToken] = useState('')
  const [password, setPassword] = useState('')
  const [again, setAgain] = useState('')
  const [show, setShow] = useState(false)
  const t = useT()
  const mismatch = !!again && password !== again
  const reset = useMutation({
    mutationFn: () => authExtra.resetPassword(token.trim(), password),
    onSuccess: () => { toast.success(t('비밀번호를 바꿨어요. 새 비밀번호로 로그인해 주세요.')); onDone() },
  })
  const ready = token.trim().length >= 32 && password.length >= MIN_PASSWORD && password === again

  return (
    <>
      <button type="button" onClick={onDone} className={cn('flex items-center gap-1', textLink)}><ArrowLeft className="size-4" />{t('로그인으로')}</button>
      <h1 className="mt-3 text-[32px] font-extrabold tracking-[-0.03em]">{t('비밀번호 재설정')}</h1>
      <p className="mt-2 text-[15px] text-[#33374d]">{t('관리자에게 받은 재설정 코드로 새 비밀번호를 정해요')}</p>
      <form className="mt-7 grid gap-3.5" onSubmit={(event) => { event.preventDefault(); if (ready) reset.mutate() }}>
        <div>
          <label htmlFor="reset-token" className={label}>{t('재설정 코드')}</label>
          <label className={field}>
            <input id="reset-token" autoComplete="one-time-code" spellCheck={false} value={token} required
              className={cn(input, 'font-mono')} onChange={(event) => setToken(event.target.value)} />
            <Ticket aria-hidden className={icon} />
          </label>
        </div>
        <div>
          <label htmlFor="reset-password" className={label}>{t('새 비밀번호 ({n}자 이상)', { n: MIN_PASSWORD })}</label>
          <label className={field}>
            <input id="reset-password" type={show ? 'text' : 'password'} autoComplete="new-password" value={password} required minLength={MIN_PASSWORD}
              className={input} onChange={(event) => setPassword(event.target.value)} />
            <PeekButton show={show} onToggle={() => setShow(!show)} />
          </label>
        </div>
        <div>
          <label htmlFor="reset-again" className={label}>{t('새 비밀번호 확인')}</label>
          <label className={cn(field, mismatch && 'border-destructive')}>
            <input id="reset-again" type={show ? 'text' : 'password'} autoComplete="new-password" value={again} required
              className={input} onChange={(event) => setAgain(event.target.value)} />
            <KeyRound aria-hidden className={icon} />
          </label>
          {mismatch && <p className="mt-1.5 ml-1 text-[13px] text-destructive">{t('두 비밀번호가 달라요.')}</p>}
        </div>
        {reset.isError && <p role="alert" className="text-sm text-destructive">{errorMessage(reset.error)}</p>}
        <button type="submit" className={darkButton} disabled={!ready || reset.isPending}>{reset.isPending ? t('바꾸는 중…') : t('비밀번호 바꾸기')}</button>
      </form>
    </>
  )
}

function LoginForm({ onForgot }: { onForgot: () => void }) {
  const [loginId, setLoginId] = useState('')
  const [password, setPassword] = useState('')
  const [show, setShow] = useState(false)
  const [asAdmin, setAsAdmin] = useState(false)
  const t = useT()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const login = useMutation({
    mutationFn: async () => {
      await (asAdmin ? authExtra.adminLogin(loginId.trim(), password) : api.login(loginId.trim(), password))
      return api.me()
    },
    onSuccess: (user) => {
      queryClient.setQueryData(['me'], user)
      navigate(user.is_admin ? '/admin' : '/', { replace: true }) // 각 첫 화면은 app.tsx 가 정한다
    },
  })

  return (
    <>
      <h1 className="text-center text-[40px] font-extrabold tracking-[-0.03em]">{t('다시 오셨네요')} <span aria-hidden className="font-normal">👋</span></h1>
      <p className="mt-11 text-center text-[15px] text-[#33374d]">{asAdmin ? t('관리자 콘솔에 들어갈 사번과 비밀번호를 넣어 주세요') : t('사번과 비밀번호를 입력해 주세요')}</p>
      <div role="tablist" aria-label={t('로그인 종류')}
        className="mt-[18px] flex h-[54px] gap-1 rounded-full border-[1.5px] border-transparent p-[5px] shadow-[0_10px_24px_rgba(60,40,160,0.1)]"
        style={{ background: 'linear-gradient(#f6f7fb,#f6f7fb) padding-box, linear-gradient(90deg,#d9c9ff,#c4e6ff,#ffd9ec) border-box' }}>
        {([[false, '직원', UserRound], [true, '관리자', ShieldCheck]] as const).map(([admin, text, Icon]) => (
          <button key={text} type="button" role="tab" aria-selected={asAdmin === admin} onClick={() => { setAsAdmin(admin); login.reset() }}
            className={cn('flex flex-1 items-center justify-center gap-2 rounded-full text-[15px] font-semibold transition-[background-color,color,box-shadow]',
              asAdmin === admin ? 'bg-white text-[#14162b] shadow-[0_4px_14px_rgba(40,30,120,0.14)]' : 'text-[#7d8096] hover:text-[#14162b]')}>
            <Icon aria-hidden className="size-[17px]" />{t(text)}
          </button>
        ))}
      </div>
      <div className="my-[26px] flex items-center gap-3.5 text-[13px] text-[#9a9db0]">
        <span className="h-px flex-1 bg-[#e4e6ee]" />{t('사번으로 로그인')}<span className="h-px flex-1 bg-[#e4e6ee]" />
      </div>
      <form className="grid gap-3.5" onSubmit={(event) => { event.preventDefault(); login.mutate() }}>
        <label className={field}>
          <span className="sr-only">{t('사번')}</span>
          <input id="login-id" autoComplete="username" placeholder={t('사번 (예: E1001)')} value={loginId} required
            className={input} onChange={(event) => setLoginId(event.target.value)} />
          <UserRound aria-hidden className={icon} />
        </label>
        <label className={field}>
          <span className="sr-only">{t('비밀번호')}</span>
          <input id="login-password" type={show ? 'text' : 'password'} autoComplete="current-password" placeholder={t('비밀번호')} value={password} required
            className={input} onChange={(event) => setPassword(event.target.value)} />
          <PeekButton show={show} onToggle={() => setShow(!show)} />
        </label>
        <div className="-mt-1 flex justify-end">
          <button type="button" onClick={onForgot} className={textLink}>{t('비밀번호를 잊었나요?')}</button>
        </div>
        {login.isError && <p role="alert" className="text-sm text-destructive">{errorMessage(login.error)}</p>}
        <button type="submit" className={darkButton} disabled={login.isPending || !loginId.trim() || !password}>
          {login.isPending ? t('로그인 중…') : asAdmin ? t('관리자로 로그인') : t('로그인')}
        </button>
      </form>
    </>
  )
}

export function LoginScreen({ onClose }: { onClose?: () => void }) {
  const [resetting, setResetting] = useState(false)
  const t = useT()
  return (
    <div className="flex min-h-full items-center justify-center p-4 sm:p-8"
      style={{ background: 'radial-gradient(90% 70% at 70% 10%, #2b1f8a 0%, #120b4a 45%, #07051a 100%)' }}>
      <div className="relative flex min-h-[min(836px,calc(100dvh-64px))] w-full max-w-[1376px] rounded-[36px] bg-white text-[#14162b] shadow-[0_40px_120px_rgba(5,3,30,0.6)]">
        <div className="relative flex min-w-0 flex-1 flex-col items-center justify-center px-6 py-24 sm:px-10">
          <div className="absolute top-10 left-8 text-sm tracking-[0.42em] sm:left-11" style={{ fontFamily: "'Michroma', sans-serif" }}>ARGUS</div>
          {onClose && (
            <button type="button" onClick={onClose} aria-label={t('닫기')}
              className="absolute top-6 right-6 grid size-11 place-items-center rounded-full text-[#7d8096] hover:bg-[#f2f3f8] hover:text-[#14162b]">
              <X className="size-5" />
            </button>
          )}
          <div className="w-full max-w-[380px]">
            {resetting ? <ResetForm onDone={() => setResetting(false)} /> : <LoginForm onForgot={() => setResetting(true)} />}
            <p className="mt-[22px] text-center text-[13.5px] text-[#7d8096]">{t('비밀번호 분실·잠김 시 관리자에게 재설정 코드를 받으세요.')}</p>
          </div>
        </div>
        <div className="relative my-3.5 mr-3.5 hidden w-[min(760px,55%)] shrink-0 lg:block">
          <ArgusArt />
          <LangSwitch className="absolute top-5 right-5" />
        </div>
      </div>
    </div>
  )
}
