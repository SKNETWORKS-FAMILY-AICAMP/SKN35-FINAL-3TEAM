import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { api } from '@/api/client'
import { Panel } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { errorMessage } from '@/lib/utils'

export default function LoginPage() {
  const [loginId, setLoginId] = useState('')
  const [password, setPassword] = useState('')
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const login = useMutation({
    mutationFn: async () => {
      await api.login(loginId.trim(), password)
      return api.me()
    },
    onSuccess: (user) => {
      queryClient.setQueryData(['me'], user)
      navigate(user.is_admin ? '/admin/shares' : '/agents', { replace: true })
    },
  })

  return (
    <main className="grid min-h-screen place-items-center bg-muted/30 p-5">
      <Panel className="w-full max-w-sm space-y-5 p-7">
        <div><h1 className="text-xl font-extrabold">에이전트 빌더</h1><p className="mt-1 text-sm text-muted-foreground">사내 계정으로 로그인</p></div>
        <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); login.mutate() }}>
          <div className="space-y-1.5">
            <Label htmlFor="login-id">아이디</Label>
            <Input id="login-id" autoComplete="username" value={loginId}
              onChange={(event) => setLoginId(event.target.value)} required />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="login-password">비밀번호</Label>
            <Input id="login-password" type="password" autoComplete="current-password" value={password}
              onChange={(event) => setPassword(event.target.value)} required />
          </div>
          {login.isError && <p role="alert" className="text-sm text-destructive">{errorMessage(login.error)}</p>}
          <Button className="w-full" disabled={login.isPending || !loginId.trim() || !password}>
            {login.isPending ? '로그인 중…' : '로그인'}
          </Button>
        </form>
      </Panel>
    </main>
  )
}
