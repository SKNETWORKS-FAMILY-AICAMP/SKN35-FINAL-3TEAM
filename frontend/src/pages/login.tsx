// 로그인 (피그마 시안 U01·A00 기준). 직원·관리자 모두 이 화면 하나로 들어오고, 관리자면 관리자 콘솔로 간다.
// 왼쪽 소개 칸은 라이트·다크 모드와 상관없이 늘 어두운 색(.dark 토큰)으로 그린다.
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Bot, Eye, EyeOff, KeyRound, ListChecks, ShieldCheck, UserRound } from 'lucide-react'
import { useState } from 'react'
import { useNavigate } from 'react-router'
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

export default function LoginPage() {
  const [loginId, setLoginId] = useState('')
  const [password, setPassword] = useState('')
  const [show, setShow] = useState(false)
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const login = useMutation({
    mutationFn: async () => {
      await api.login(loginId.trim(), password)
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
          <h2 className="text-xl font-bold">로그인</h2>
          <p className="mt-1 text-[13px] text-muted-foreground">사번과 비밀번호로 들어와 주세요</p>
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
              <Label htmlFor="login-password" className="text-xs">비밀번호</Label>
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
              {login.isPending ? '로그인 중…' : '로그인'}
            </Button>
          </form>
          <p className="mt-5 flex items-center gap-2 rounded-[10px] border bg-surface-2 px-3.5 py-3 text-xs text-muted-foreground">
            <ShieldCheck aria-hidden className="size-4 shrink-0" />계정 문제는 관리자에게 문의하세요.
          </p>
        </div>
      </section>
    </main>
  )
}
