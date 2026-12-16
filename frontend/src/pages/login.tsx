// 로그인 (피그마 시안 U01·A00 기준). 직원·관리자 모두 이 화면 하나로 들어오고, 관리자면 관리자 콘솔로 간다.
// '관리자' 탭은 POST /api/auth/admin/login (관리자·관리자 화면 권한이 있는 사람만 통과), '직원' 탭은 POST /api/auth/login.
// '비밀번호를 잊었나요?' 는 관리자에게 받은 재설정 코드로 새 비밀번호를 정한다 (POST /api/auth/password-reset).
// 왼쪽 소개 칸은 라이트·다크 모드와 상관없이 늘 어두운 색(.dark 토큰)으로 그린다.
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, Bot, Eye, EyeOff, KeyRound, ListChecks, ShieldCheck, Ticket, UserRound } from 'lucide-react'
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import { authExtra } from '@/api/admin-extra'
import { api } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { cn, errorMessage } from '@/lib/utils'

const FEATURES = [
  { icon: Bot, tile: 'bg-tile-violet', text: '도구·서브에이전트·미들웨어로 직접 조립' },
  { icon: ShieldCheck, tile: 'bg-tile-orange', text: '쓰기·발송 도구는 실행 전에 사람이 승인' },
  { icon: ListChecks, tile: 'bg-tile-green', text: '도구 호출은 감사 로그에 기록' },
]

const field = 'flex h-11 items-center gap-2.5 rounded-[10px] border bg-surface-2 px-3.5 focus-within:border-ring focus-within:ring-3 focus-within:ring-ring/20'
const MIN_PASSWORD = 12 // 서버 ResetIn.password min_length

// 관리자에게 받은 재설정 코드 + 새 비밀번호. 성공하면 그 사람의 로그인 세션은 모두 끊긴다.
function ResetForm({ onDone }: { onDone: () => void }) {
  const [token, setToken] = useState('')
  const [password, setPassword] = useState('')
  const [again, setAgain] = useState('')
  const [show, setShow] = useState(false)
  const mismatch = !!again && password !== again
  const reset = useMutation({
    mutationFn: () => authExtra.resetPassword(token.trim(), password),
    onSuccess: () => { toast.success('비밀번호를 바꿨어요. 새 비밀번호로 로그인해 주세요.'); onDone() },
  })
  const ready = token.trim().length >= 32 && password.length >= MIN_PASSWORD && password === again

  return (
    <>
      <button type="button" onClick={onDone} className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"><ArrowLeft className="size-3.5" />로그인으로</button>
      <h2 className="mt-3 text-xl font-bold">비밀번호 재설정</h2>
      <p className="mt-1 text-[13px] text-muted-foreground">관리자에게 받은 재설정 코드로 새 비밀번호를 정해요</p>
      <form className="mt-6 grid gap-4" onSubmit={(event) => { event.preventDefault(); if (ready) reset.mutate() }}>
        <div className="grid gap-1.5">
          <Label htmlFor="reset-token" className="text-xs">재설정 코드</Label>
          <label className={field}>
            <Ticket aria-hidden className="size-4 shrink-0 text-muted-foreground" />
            <input id="reset-token" autoComplete="one-time-code" spellCheck={false} value={token} required
              className="min-w-0 flex-1 bg-transparent font-mono text-sm outline-none" onChange={(event) => setToken(event.target.value)} />
          </label>
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="reset-password" className="text-xs">새 비밀번호 ({MIN_PASSWORD}자 이상)</Label>
          <label className={field}>
            <KeyRound aria-hidden className="size-4 shrink-0 text-muted-foreground" />
            <input id="reset-password" type={show ? 'text' : 'password'} autoComplete="new-password" value={password} required minLength={MIN_PASSWORD}
              className="min-w-0 flex-1 bg-transparent text-sm outline-none" onChange={(event) => setPassword(event.target.value)} />
            <button type="button" onClick={() => setShow(!show)} aria-label={show ? '비밀번호 숨기기' : '비밀번호 보기'}
              className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
              {show ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />}{show ? '숨기기' : '보기'}
            </button>
          </label>
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="reset-again" className="text-xs">새 비밀번호 확인</Label>
          <label className={cn(field, mismatch && 'border-destructive')}>
            <KeyRound aria-hidden className="size-4 shrink-0 text-muted-foreground" />
            <input id="reset-again" type={show ? 'text' : 'password'} autoComplete="new-password" value={again} required
              className="min-w-0 flex-1 bg-transparent text-sm outline-none" onChange={(event) => setAgain(event.target.value)} />
          </label>
          {mismatch && <p className="text-xs text-destructive">두 비밀번호가 달라요.</p>}
        </div>
        {reset.isError && <p role="alert" className="text-sm text-destructive">{errorMessage(reset.error)}</p>}
        <Button size="lg" className="mt-1 h-11 w-full" disabled={!ready || reset.isPending}>{reset.isPending ? '바꾸는 중…' : '비밀번호 바꾸기'}</Button>
      </form>
    </>
  )
}

export default function LoginPage() {
  const [loginId, setLoginId] = useState('')
  const [password, setPassword] = useState('')
  const [show, setShow] = useState(false)
  const [asAdmin, setAsAdmin] = useState(false)
  const [resetting, setResetting] = useState(false)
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
    <main className="grid min-h-screen bg-background lg:grid-cols-[minmax(0,620px)_1fr]">
      <section className="dark relative hidden flex-col overflow-hidden bg-background p-16 text-foreground lg:flex">
        <div aria-hidden className="absolute inset-0 bg-gradient-to-br from-primary/35 via-primary/10 to-transparent" />
        <div className="relative flex items-center gap-3">
          <span aria-hidden className="grid size-9 place-items-center rounded-[10px] bg-gradient-to-br from-primary to-tile-violet text-lg font-bold text-white">A</span>
          <strong className="text-xl font-bold tracking-tight">Agent Argus</strong>
        </div>
        <div className="relative mt-auto mb-auto">
          <h1 className="text-[34px] leading-snug font-bold tracking-tight">반복되는 일은<br />에이전트에게 맡기세요</h1>
          <p className="mt-4 text-sm leading-relaxed text-muted-foreground">사내 문서·메일·데이터를 연결해 나만의 에이전트를 만들고,<br />위험한 실행은 승인과 정책으로 지켜요.</p>
        </div>
        <ul className="relative grid gap-3 text-sm">
          {FEATURES.map(({ icon: Icon, tile, text }) => (
            <li key={text} className="flex items-center gap-3">
              <span aria-hidden className={cn('grid size-[30px] place-items-center rounded-lg text-white', tile)}><Icon className="size-4" /></span>{text}
            </li>
          ))}
        </ul>
      </section>

      <section className="grid place-items-center p-6">
        <div className="w-full max-w-[400px] rounded-2xl border bg-card p-8">
          <div className="mb-6 flex items-center gap-2.5 lg:hidden">
            <span aria-hidden className="grid size-8 place-items-center rounded-lg bg-gradient-to-br from-primary to-tile-violet font-bold text-white">A</span>
            <strong className="text-lg font-bold">Agent Argus</strong>
          </div>
          {resetting ? <ResetForm onDone={() => setResetting(false)} /> : (<>
          <h2 className="text-xl font-bold">로그인</h2>
          <p className="mt-1 text-[13px] text-muted-foreground">{asAdmin ? '관리자 콘솔에 들어갈 사번과 비밀번호를 넣어 주세요' : '사번과 비밀번호로 들어와 주세요'}</p>
          <div role="tablist" aria-label="로그인 종류" className="mt-5 grid grid-cols-2 gap-1 rounded-[10px] bg-surface-2 p-1">
            {([[false, '직원'], [true, '관리자']] as const).map(([admin, label]) => (
              <button key={label} type="button" role="tab" aria-selected={asAdmin === admin} onClick={() => { setAsAdmin(admin); login.reset() }}
                className={cn('h-8 rounded-lg text-sm', asAdmin === admin ? 'bg-card font-semibold text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground')}>
                {label}
              </button>
            ))}
          </div>
          <form className="mt-6 grid gap-4" onSubmit={(event) => { event.preventDefault(); login.mutate() }}>
            <div className="grid gap-1.5">
              <Label htmlFor="login-id" className="text-xs">사번</Label>
              <label className={field}>
                <UserRound aria-hidden className="size-4 shrink-0 text-muted-foreground" />
                <input id="login-id" autoComplete="username" value={loginId} required
                  className="min-w-0 flex-1 bg-transparent text-sm outline-none"
                  onChange={(event) => setLoginId(event.target.value)} />
              </label>
            </div>
            <div className="grid gap-1.5">
              <div className="flex items-center justify-between">
                <Label htmlFor="login-password" className="text-xs">비밀번호</Label>
                <button type="button" onClick={() => setResetting(true)} className="text-xs text-primary hover:underline">비밀번호를 잊었나요?</button>
              </div>
              <label className={field}>
                <KeyRound aria-hidden className="size-4 shrink-0 text-muted-foreground" />
                <input id="login-password" type={show ? 'text' : 'password'} autoComplete="current-password" value={password} required
                  className="min-w-0 flex-1 bg-transparent text-sm outline-none"
                  onChange={(event) => setPassword(event.target.value)} />
                <button type="button" onClick={() => setShow(!show)} aria-label={show ? '비밀번호 숨기기' : '비밀번호 보기'}
                  className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
                  {show ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />}{show ? '숨기기' : '보기'}
                </button>
              </label>
            </div>
            {login.isError && <p role="alert" className="text-sm text-destructive">{errorMessage(login.error)}</p>}
            <Button size="lg" className="mt-1 h-11 w-full" disabled={login.isPending || !loginId.trim() || !password}>
              {login.isPending ? '로그인 중…' : asAdmin ? '관리자로 로그인' : '로그인'}
            </Button>
          </form>
          </>)}
          <p className="mt-5 flex items-center gap-2 rounded-[10px] border bg-surface-2 px-3.5 py-3 text-xs text-muted-foreground">
            <ShieldCheck aria-hidden className="size-4 shrink-0" />계정이 잠겼거나 비밀번호를 잊었으면 관리자에게 재설정 코드를 받으세요.
          </p>
        </div>
      </section>
    </main>
  )
}
