// 템플릿 카드 아이콘.
// 1) 템플릿을 저장할 때 모델이 아이콘 묶음(backend/config/template_icons.yaml)에서 고른 spec.icon
// 2) 없으면 템플릿에 든 도구로 고른다 — MCP 서버 브랜드 마크(gmail 등) → 도구 분류(tools 의 domain) 상징 → 기본 아이콘.
//    준비 중 템플릿은 핵심 도구가 서버에 없어 남은 보조 도구로 고르면 엉뚱해지므로 기본 아이콘을 쓴다.
// Gmail 을 쓰는 템플릿은 모델이 고른 것보다 Gmail 마크를 먼저 쓴다 (어떤 서비스와 이어지는지가 더 잘 보인다).
import {
  AlarmClock, Banknote, Bell, BookOpenText, Bot, Briefcase, Building, Calculator, CalendarDays, ChartColumn, ChartLine, ChartPie,
  ClipboardCheck, ClipboardList, Clock, Coins, CreditCard, Database, FileSearch, FileText, Files, Globe, GraduationCap,
  Handshake, HardDrive, Headset, HeartPulse, Image, Inbox, Landmark, Languages, LayoutTemplate, Mail, MapPin,
  MessageSquare, Newspaper, PenLine, Phone, PiggyBank, Plug, Presentation, Receipt, Scale, Search, Send, Sheet,
  ShieldCheck, Sparkles, Table, Target, TrendingUp, Truck, UserCheck, Users, Wallet, Workflow, Wrench, type LucideIcon,
} from 'lucide-react'
import { createElement } from 'react'
import type { AgentTemplate, Catalog, SubagentOption, ToolOption } from '@/api/types'
import { cn } from '@/lib/utils'

// 아이콘 묶음 키 → 그림. backend/config/template_icons.yaml 의 icons 와 같은 키 (한쪽에 더하면 다른 쪽에도)
export const TEMPLATE_ICONS: Record<string, LucideIcon> = {
  calculator: Calculator, 'calendar-days': CalendarDays, clock: Clock, 'alarm-clock': AlarmClock, mail: Mail, send: Send,
  inbox: Inbox, 'message-square': MessageSquare, headset: Headset, phone: Phone, 'book-open-text': BookOpenText,
  'file-text': FileText, 'file-search': FileSearch, files: Files, 'pen-line': PenLine, 'clipboard-check': ClipboardCheck,
  'clipboard-list': ClipboardList, scale: Scale, 'shield-check': ShieldCheck, landmark: Landmark, banknote: Banknote,
  wallet: Wallet, 'piggy-bank': PiggyBank, 'credit-card': CreditCard, receipt: Receipt, coins: Coins,
  'trending-up': TrendingUp, 'chart-line': ChartLine, 'chart-column': ChartColumn, 'chart-pie': ChartPie, table: Table,
  sheet: Sheet, presentation: Presentation, newspaper: Newspaper, globe: Globe, building: Building, users: Users,
  'user-check': UserCheck, briefcase: Briefcase, handshake: Handshake, target: Target, bell: Bell, search: Search,
  database: Database, workflow: Workflow, sparkles: Sparkles, languages: Languages, image: Image, 'map-pin': MapPin,
  'graduation-cap': GraduationCap, 'heart-pulse': HeartPulse, truck: Truck, 'hard-drive': HardDrive,
}

// 도구 분류(백엔드 ToolSpec.domain) → 상징 (모델이 고른 아이콘이 없을 때)
const DOMAIN_ICON: Record<string, LucideIcon> = {
  계산: Calculator, 날짜: CalendarDays, 문서: BookOpenText, 메일: Mail, 여신: Landmark, 심사: ClipboardCheck, 시장: TrendingUp, 드라이브: HardDrive, 예약: AlarmClock, '외부 MCP': Plug,
}

function GmailMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" className={className} aria-hidden>
      <path fill="#4285F4" d="M3.5 19H6.5V10.2L2 6.8V17.5A1.5 1.5 0 0 0 3.5 19z" />
      <path fill="#34A853" d="M17.5 19h3a1.5 1.5 0 0 0 1.5-1.5V6.8l-4.5 3.4z" />
      <path fill="#FBBC04" d="M17.5 5.2v5l4.5-3.4V5.6c0-1.6-1.8-2.5-3.1-1.5z" />
      <path fill="#EA4335" d="M6.5 10.2V5.2L12 9.3l5.5-4.1v5L12 14.3z" />
      <path fill="#C5221F" d="M2 5.6v1.2l4.5 3.4v-5L5.1 4.1C3.8 3.1 2 4 2 5.6z" />
    </svg>
  )
}

// 서브에이전트 카드 아이콘: subagents.yaml 의 icon → 없으면 든 도구의 분류 상징 → 기본(로봇)
export function SubagentIcon({ sub, catalog, className }: { sub: SubagentOption; catalog: Catalog; className?: string }) {
  const category = sub.tools.map((id) => catalog.tools.find((tool) => tool.id === id)?.category).find((c) => c && DOMAIN_ICON[c])
  return createElement((sub.icon && TEMPLATE_ICONS[sub.icon]) || (category && DOMAIN_ICON[category]) || Bot, { className, 'aria-hidden': true })
}

// 도구 카드 칸: MCP 서버 브랜드 마크(gmail 등) → 도구 분류 상징 → 외부 MCP 는 플러그, 그 밖은 렌치.
// 색은 묶음(MCP 서버, 없으면 분류)마다 하나: 카탈로그에 묶음이 처음 나오는 순서로 고른다 → 같은 분류 도구는 같은 색
const TOOL_TONES = ['text-tile-blue', 'text-tile-green', 'text-tile-orange', 'text-tile-violet', 'text-tile-pink', 'text-tile-cyan', 'text-tile-teal', 'text-tile-indigo']
type ToolLike = Pick<ToolOption, 'id'> & Partial<Pick<ToolOption, 'category' | 'mcp_server'>>
const toolGroup = (tool: ToolLike) => tool.mcp_server || tool.category || ''

export function ToolTile({ tool, catalog, className }: { tool: ToolLike; catalog: Catalog; className?: string }) {
  const groups = [...new Set(catalog.tools.map(toolGroup))]
  const tone = TOOL_TONES[Math.max(0, groups.indexOf(toolGroup(tool))) % TOOL_TONES.length]
  const brand = tool.mcp_server ? BRAND[tool.mcp_server] : undefined
  const icon = brand ?? ((tool.category && DOMAIN_ICON[tool.category]) || (tool.mcp_server ? Plug : Wrench))
  return (
    <span aria-hidden className={cn('grid size-8 shrink-0 place-items-center rounded-lg bg-current/10', tone, className)}>
      {createElement(icon, { className: 'size-4' })}
    </span>
  )
}

// MCP 서버 이름 → 브랜드 마크
const BRAND: Record<string, (p: { className?: string }) => React.ReactElement> = { gmail: GmailMark }

export function TemplateIcon({ template, catalog, className }: { template: AgentTemplate; catalog?: Catalog; className?: string }) {
  const tools = new Map((catalog?.tools ?? []).map((tool) => [tool.id, tool]))
  const brand = template.spec.tools.map((id) => tools.get(id)?.mcp_server).find((server) => server && BRAND[server])
  if (brand) { const Brand = BRAND[brand]; return <Brand className={className} /> }
  const Picked = template.spec.icon ? TEMPLATE_ICONS[template.spec.icon] : undefined
  if (Picked) return <Picked className={className} aria-hidden />
  for (const id of template.ready ? template.spec.tools : []) {
    const tool = tools.get(id)
    if (!tool) continue
    const Brand = tool.mcp_server ? BRAND[tool.mcp_server] : undefined
    if (Brand) return <Brand className={className} />
    const Icon = tool.category ? DOMAIN_ICON[tool.category] : undefined
    if (Icon) return <Icon className={className} aria-hidden />
  }
  return <LayoutTemplate className={className} aria-hidden />
}
