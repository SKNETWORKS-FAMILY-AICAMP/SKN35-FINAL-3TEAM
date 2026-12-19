// 홈 (피그마 U02): 인사 + 맡길 일 입력창 + 바로 가기 + 추천 템플릿 3개.
// 입력창에 적은 글은 기본 에이전트(GET /api/agents/default)와 새 대화를 열어 첫 질문으로 보낸다 (router state, 주소에 안 남김).
// 기본 에이전트가 없거나 채팅 권한이 없으면 예전처럼 새 에이전트 화면의 'AI로 생성' 칸으로 넘긴다. 입력칸 아래 링크로도 갈 수 있다.
// 맨 위 '사내 메일·드라이브 연결' 안내는 연결 안 된 계정이 있을 때만 보인다 (features/connections). 시안의 모델 고르기는 아직 안 그렸다.
import { useMutation, useQuery } from '@tanstack/react-query'
import { ArrowRight, ArrowUp, Bot, ChevronRight, FileText, LayoutTemplate, MessageSquare, Workflow } from 'lucide-react'
import { useState, type CSSProperties } from 'react'
import { Link, useNavigate } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/api/client'
import { useCan, useMe } from '@/api/hooks'
import { QueryStatus } from '@/components/layout'
import { Button } from '@/components/ui/button'
import { TemplateCard } from '@/features/templates/template-card'
import { useT } from '@/lib/i18n'
import { errorMessage } from '@/lib/utils'

export default function HomePage() {
  const me = useMe().data
  const { can } = useCan()
  const navigate = useNavigate()
  const t = useT()
  const [text, setText] = useState('')
  const canNew = can('new')
  const canAsk = can('chat') && can('chat.send')
  const helperQuery = useQuery({ queryKey: ['agents', 'default'], queryFn: api.agents.default, enabled: canAsk })
  const helper = helperQuery.data
  const loading = canAsk && helperQuery.isPending // 기본 에이전트를 읽기 전에 보내면 초안 만들기로 잘못 간다
  const ask = useMutation({
    mutationFn: (agentId: number) => api.chat.create({ agent_id: agentId }),
    onSuccess: (s) => navigate(`/chat/${s.id}`, { state: { firstMessage: text.trim() } }),
    onError: (e) => toast.error(errorMessage(e)),
  })
  const templates = useQuery({ queryKey: ['templates'], queryFn: api.templates.list, enabled: can('templates') })
  const picks = [...(templates.data ?? [])].filter((x) => x.ready).sort((a, b) => b.updated_at.localeCompare(a.updated_at)).slice(0, 3)

  const shortcuts = [
    { to: '/new?pick=text', label: t('에이전트 만들기'), icon: Bot, ok: canNew },
    { to: '/workflows', label: t('워크플로 만들기'), icon: Workflow, ok: can('workflows') },
    { to: '/chat', label: t('작업 채팅'), icon: MessageSquare, ok: can('chat') },
    { to: '/documents', label: t('내 문서함'), icon: FileText, ok: can('documents') },
    { to: '/templates', label: t('템플릿 보기'), icon: LayoutTemplate, ok: can('templates') },
  ].filter((s) => s.ok)

  function draft() {
    navigate('/new?pick=text', { state: { text: text.trim() } })
  }

  function submit() {
    if (!text.trim() || ask.isPending || loading) return
    if (helper) ask.mutate(helper.id)
    else if (canNew) draft()
  }

  return (
    <div className="mx-auto grid max-w-[780px] gap-8 px-8 pt-16 pb-14">
      <div className="grid gap-2 text-center">
        <h1 className="text-[28px] font-bold tracking-tight">{me?.name ? t('안녕하세요, {name}님', { name: me.name }) : t('안녕하세요')}</h1>
        <p className="text-sm text-strong">{t('오늘은 어떤 일을 에이전트에게 맡길까요?')}</p>
      </div>

      {(canNew || helper) && (
        <form className="overflow-hidden rounded-2xl border border-input bg-card focus-within:border-ring" onSubmit={(e) => { e.preventDefault(); submit() }}>
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit() } }}
            rows={3}
            aria-label={helper ? t('물어볼 내용') : t('만들고 싶은 에이전트나 맡기고 싶은 일')}
            placeholder={helper
              ? t('무엇이든 물어보세요. {name}가 바로 답해요.\n내규 찾기, 첨부 서류 읽기, 금액·날짜 계산을 도와드려요.', { name: helper.name })
              : t('만들고 싶은 에이전트나 맡기고 싶은 일을 적어 주세요.\n적은 내용으로 AI가 에이전트 초안을 만들어 드려요.')}
            className="block w-full resize-none bg-transparent px-5 pt-4 pb-2 text-sm outline-none placeholder:text-muted-foreground"
          />
          <div className="flex items-center gap-2 px-4 pb-3">
            {can('templates') && (
              <Link to="/templates" className="rounded-md bg-surface-2 px-2.5 py-1 text-xs text-strong hover:bg-surface-3">{t('템플릿에서 시작')}</Link>
            )}
            {helper && canNew && (
              <button type="button" onClick={draft} disabled={!text.trim()}
                className="rounded-md px-2.5 py-1 text-xs text-muted-foreground hover:bg-surface-2 hover:text-strong disabled:pointer-events-none disabled:opacity-50">
                {t('이 내용으로 에이전트 만들기')}
              </button>
            )}
            <span className="flex-1" />
            <Button type="submit" size="icon" className="rounded-full" disabled={!text.trim() || ask.isPending || loading}
              aria-label={helper ? t('물어보기') : t('초안 만들기')}><ArrowUp /></Button>
          </div>
        </form>
      )}

      {!!shortcuts.length && (
        <div className="flex flex-wrap justify-center gap-2">
          {shortcuts.map(({ to, label, icon: Icon }) => (
            <Link key={to} to={to} className="inline-flex h-9 items-center gap-2 rounded-full border bg-card px-4 text-[13px] text-strong hover:border-input hover:text-foreground">
              <Icon className="size-4" aria-hidden />{label}
            </Link>
          ))}
        </div>
      )}

      {can('templates') && (
        <section className="grid gap-3 pt-4">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-bold">{t('추천 템플릿')}</h2>
            <Link to="/templates" className="inline-flex items-center gap-1 text-[13px] text-strong hover:text-foreground">{t('전체 보기')} <ChevronRight className="size-4" /></Link>
          </div>
          <QueryStatus query={templates} kind="cards" />
          {templates.isSuccess && !picks.length && (
            <p className="rounded-xl border border-dashed bg-card px-5 py-8 text-center text-sm text-muted-foreground">
              {t('아직 추천 템플릿이 없어요.')}
              {canNew && <Link to="/new?pick=text" className="ml-1 inline-flex items-center gap-0.5 text-accent-foreground hover:underline">{t('직접 만들기')} <ArrowRight className="size-3.5" /></Link>}
            </p>
          )}
          {!!picks.length && (
            // 고른 카드 수만큼 칸을 나눠 줄을 꽉 채운다 (2개면 반반, 3개면 3등분) — 빈자리 없이 균형 있게
            <div className="grid gap-4 sm:grid-cols-[repeat(var(--n),minmax(0,1fr))]" style={{ '--n': picks.length } as CSSProperties}>
              {picks.map((item) => <TemplateCard key={item.id} t={item} canStart={canNew} />)}
            </div>
          )}
        </section>
      )}
    </div>
  )
}
